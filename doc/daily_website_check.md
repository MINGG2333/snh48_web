# 每日网站检查清单

本文件记录每天需要做的基础网站检查项。检查时按当前任务目标选择执行，不把某一次专项排查扩展成所有部署的固定验收。

HTTPS 证书不是每日必查项；阿里云已建立月度提醒机制，详见 `doc/ops/https_certificate_reminder.md`。处理 HTTPS、Nginx、证书或阿里云部署问题时，应额外检查 `certbot.timer`、月度提醒 cron 和 `/var/log/snh48/https-cert-reminder.log`。

## 1. 腾讯云与阿里云双向数据同步

目的：确认阿里云正在主动从腾讯云拉取采集与网站数据、腾讯云正在主动从阿里云拉取派生数据，并确认旧的腾讯云主动推送任务没有恢复。

当前方案（2026-10-16 迁移后）：

- 正向自动任务运行在阿里云香港服务器 `/home/snh48_web`：root cron 每分钟执行 `deploy/sync-from-tencent-if-changed.sh`，通过 SSH 分别检查腾讯云 `core`、`dynamic`、`hub` 三组源数据指纹；只有某组指纹变化时才调用 `deploy/sync-from-tencent.sh` 拉取对应分组。
- 反向自动任务运行在腾讯云 `/home/snh48_web`：root cron 每分钟执行 `deploy/sync-from-aliyun-if-changed.sh`，同样按指纹触发 `deploy/sync-from-aliyun.sh` 拉取 `derived`、`notify` 组。反向所有目录不用 `--delete` 且统一加 `--update` 防回滚，源缺失只跳过不删本地文件。
- 派生数据（行程 CSV、礼物回复、语音转录、计分礼物、pk_scores、翻牌产物、行程组稿件）2026-10-16 起在阿里云产出，经反向组回流腾讯云；`private_handover/移交包/行程组/` 为阿里云权威，腾讯云不再写。
- `notifications/notification_events.jsonl` 两端各自产生、各自直推飞书（2026-10-20 飞书本地化起）；此前阿里云侧只中继到腾讯云 `notifications/aliyun_relay/` 的机制已停用，反向 notify 组不再回流该文件与 `xlsx_push_request.json`。
- 四个可写业务状态不进入这些组；计分目录指纹和 rsync 都排除 `live_business_fulfillments.json`、`.*.lock`。
- 粉丝数记录页数据 `social_record/fan_counts/` 属公开只读小数据，在正向 `dynamic` 组同步；口袋48榜单快照整个 `pocket48_ranks/`（含陈嘉仪快照、`members/` 成员房间周榜和 `mvp_monthly/` 公演MVP月榜）同属公开只读小数据，在 `dynamic` 组同步（排除采集锁）；`room_record/all_members/` 同步包含 `chicken_board.json` 全员鸡腿周/月榜（排除 `cache/`）；应援会业务管理页数据 `private_handover/web_state/` 含暗账名单，不进入任何同步分组。
- 陈嘉仪直播录制之外的房间原始数据按 `core` 白名单同步；`live_record/` 下的直播录制和下载回放视频不进阿里云，历史视频只在腾讯云 COS manifest 校验后清理本地。
- 上麦回放目录先同步 session、消息和音频，再原子提交 `manifest.json`，最后清理旧文件；同步中途旧 manifest 仍保持可播放。
- 翻牌多账号先同步脱敏账号 JSON 和账号级媒体，再原子提交 `flip_data/web/accounts.json`（正反向一致）；手机号、Token、登录会话、完整 metadata 和转录中间产物不进入网站消费数据。hub 组两个 `config/` 账号文件仅作 fan-hub 自动化输入，保持 root-only。
- 腾讯云侧 `sync-to-aliyun.sh`、`sync-to-aliyun-if-changed.sh`、`sync-to-aliyun-loop.sh` 只作为手动兜底，不应放回生产 cron。

### 阿里云检查命令

执行环境：阿里云香港服务器 `/home/snh48_web`，通常使用 `root` 用户。

```bash
cd /home/snh48_web

# 1. 确认当前服务器时间，便于判断最近一次同步是否足够新
date '+%Y-%m-%d %H:%M:%S %Z %z'

# 2. 确认阿里云 cron 正在每分钟运行主动拉取检查
crontab -l | grep 'sync-from-tencent-if-changed'

# 3. 查看最近同步日志
tail -n 80 /var/log/snh48/sync-from-tencent.log

# 4. 确认没有卡住的同步进程；同步执行瞬间可能短暂出现 bash、ssh、rsync
pgrep -af 'sync-from-tencent|sync-to-aliyun|rsync|124.222.72.203' || true

# 5. 比对稳定小文件。2026-10-16 起行程 CSV 以阿里云为产地、腾讯云为回流副本，
#    腾讯云侧允许 1 到 2 分钟延迟；不适合做严格瞬时 hash 判断
sha256sum /home/snh48-fan-hub/schedule_record/chenjiayi_events.csv
ssh -o BatchMode=yes -o ConnectTimeout=8 root@124.222.72.203 \
  "sha256sum /home/snh48-fan-hub/schedule_record/chenjiayi_events.csv"

# 里程碑文件源端可能尚未创建，两端都不存在也是一致状态
sha256sum /home/snh48-fan-hub/schedule_record/chenjiayi_milestones.csv
ssh -o BatchMode=yes -o ConnectTimeout=8 root@124.222.72.203 \
  "sha256sum /home/snh48-fan-hub/schedule_record/chenjiayi_milestones.csv"

sha256sum /home/snh48-fan-hub/schedule_record/schedule.csv
ssh -o BatchMode=yes -o ConnectTimeout=8 root@124.222.72.203 \
  "sha256sum /home/snh48-fan-hub/schedule_record/schedule.csv"

# 6. 可选：确认阿里云网站接口能读取统一事件/行程数据
curl -sS --connect-timeout 8 -D - -o /tmp/aliyun_schedule.json https://cjy.xn--6qq986b3xl/api/timeline/schedule
wc -c /tmp/aliyun_schedule.json
```

### 腾讯云反向检查命令

执行环境：腾讯云服务器 `/home/snh48_web`。

```bash
cd /home/snh48_web

# 1. 确认腾讯云 cron 正在每分钟运行反向拉取检查（2026-10-16 新增）
crontab -l | grep 'sync-from-aliyun-if-changed'

# 2. 查看最近反向同步日志
tail -n 80 /var/log/snh48/sync-from-aliyun.log

# 3. 腾讯云生产 cron 不应恢复主动推送任务；注释行可以存在
crontab -l | grep -E 'sync-to-aliyun' || true

# 4. 旧推送日志不应持续更新
stat -c '%y %s %n' /var/log/snh48/sync-to-aliyun.log 2>/dev/null || true
tail -n 20 /var/log/snh48/sync-to-aliyun.log 2>/dev/null || true

# 5. 确认没有卡住的同步进程；sync-from-aliyun 拉取进程属正常运行，
#    不应出现 sync-to-aliyun* 推送进程
pgrep -af 'sync-from-aliyun|sync-to-aliyun|rsync|8.210.188.184' || true
```

### 合格标准

- 阿里云 `crontab -l` 中存在这一行或等价配置：

```cron
* * * * * bash /home/snh48_web/deploy/sync-from-tencent-if-changed.sh >> /var/log/snh48/sync-from-tencent.log 2>&1
```

- 腾讯云 `crontab -l` 中存在这一行或等价配置（2026-10-16 新增反向）：

```cron
* * * * * bash /home/snh48_web/deploy/sync-from-aliyun-if-changed.sh >> /var/log/snh48/sync-from-aliyun.log 2>&1
```

- `/var/log/snh48/sync-from-tencent.log`（阿里云）与 `/var/log/snh48/sync-from-aliyun.log`（腾讯云）最近 2 到 3 分钟内各出现一次检查记录。
- 无变化时允许出现：

```text
[sync-from-tencent-if-changed][YYYY-MM-DD HH:MM:SS] no source changes, skipped
[sync-from-aliyun-if-changed][YYYY-MM-DD HH:MM:SS] no source changes, skipped
```

- 有变化时应出现一次完整成功记录。正向示例（分组按实际触发子集出现）：

```text
[sync-from-tencent-if-changed][YYYY-MM-DD HH:MM:SS] source changed groups=core,dynamic,hub, pulling...
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] Starting sync groups=core,dynamic,hub...
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] social timeline done
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] live_index.csv done
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] live_record done
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] performance interaction text done
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] live_covers done
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] chenjiayi room raw non-video data done
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] room_voice_replays payload done
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] room_voice_replays manifest committed
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] room_voice_replays obsolete payload cleaned
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] room_voice_replays done
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] fan_counts done
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] pocket48_ranks done
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] hub weibo jsonl done
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] hub bilibili csv done
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] hub admin_feedback_center done
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] hub codex_social_event_queue done
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] hub pocket48 config done
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] hub 行程组 done
[sync-from-tencent][YYYY-MM-DD HH:MM:SS] All sync completed
[sync-from-tencent-if-changed][YYYY-MM-DD HH:MM:SS] state updated
```

- 反向示例（分组按实际触发子集出现；阿里云侧暂缺的路径只出现 `skipped`，不删除腾讯云本地文件）：

```text
[sync-from-aliyun-if-changed][YYYY-MM-DD HH:MM:SS] source changed groups=derived,notify, pulling...
[sync-from-aliyun][YYYY-MM-DD HH:MM:SS] Starting sync groups=derived,notify...
[sync-from-aliyun][YYYY-MM-DD HH:MM:SS] schedule CSVs done
[sync-from-aliyun][YYYY-MM-DD HH:MM:SS] schedule_record/backups done
[sync-from-aliyun][YYYY-MM-DD HH:MM:SS] gift_replies done
[sync-from-aliyun][YYYY-MM-DD HH:MM:SS] audio_transcripts done
[sync-from-aliyun][YYYY-MM-DD HH:MM:SS] score_gifts done
[sync-from-aliyun][YYYY-MM-DD HH:MM:SS] pk_scores done
[sync-from-aliyun][YYYY-MM-DD HH:MM:SS] flip_data/audio done
[sync-from-aliyun][YYYY-MM-DD HH:MM:SS] flip_data/video done
[sync-from-aliyun][YYYY-MM-DD HH:MM:SS] flip_data/web done
[sync-from-aliyun][YYYY-MM-DD HH:MM:SS] assistant_schedule_draft_state done
[sync-from-aliyun][YYYY-MM-DD HH:MM:SS] 行程组 done
[sync-from-aliyun][YYYY-MM-DD HH:MM:SS] codex_runs done
[sync-from-aliyun][YYYY-MM-DD HH:MM:SS] notification_events relay / xlsx_push_request skipped (localized 2026-10-20)
[sync-from-aliyun][YYYY-MM-DD HH:MM:SS] All sync completed
[sync-from-aliyun-if-changed][YYYY-MM-DD HH:MM:SS] state updated
```

- 腾讯云生产 cron 没有启用 `sync-to-aliyun-loop.sh`、`sync-to-aliyun-if-changed.sh` 或 `sync-to-aliyun.sh`；旧任务注释行可以保留。
- 腾讯云 `/var/log/snh48/sync-to-aliyun.log` 不再持续产生新记录。
- `chenjiayi_events.csv`、`chenjiayi_milestones.csv`、`schedule.csv`、`social_record/timeline/chenjiayi_social_timeline.json` 两端 hash 一致（里程碑文件两端均不存在也算一致）；四个可写状态按下一节核对 revision，不用普通 rsync 日志作为一致性依据。社交时间轴只同步轻量 JSON，不同步原始社交 CSV、Cookie 或采集器。
- 动态目录如 `gift_replies/`、`audio_transcripts/`、`room_voice_replays/`、`score_gifts/`、`flip_data/web/`、`flip_data/audio/`、`flip_data/video/`、`social_record/fan_counts/`、`pocket48_ranks/`（含 `members/`、`mvp_monthly/`）、`room_record/all_members/` 以及陈嘉仪房间白名单数据如果腾讯云正在生成新数据，阿里云允许有 1 到 2 分钟同步延迟；`live_record/` 大视频不在同步范围内。
- 翻牌同步后，`web/accounts.json` 必须只包含口袋号、昵称、生成时间和摘要；其 mtime 应晚于或等于本轮账号 JSON。阿里云不得出现 `flip_data/metadata/`、`flip_data/transcripts/` 或 `notifications/flip_web_admin/` 的同步副本。
- `room_voice_replays manifest committed` 只能出现在 `payload done` 之后；如果同步在提交 manifest 前失败，网站继续读取旧回放是预期的安全降级，下一分钟应重试。
- 只有动态小数据变化时，日志应优先显示 `groups=dynamic`；不应每次都同步 `live_covers` 和 `live_push_replays`。

### 异常判断

- 如果日志每分钟都是 `source changed groups=dynamic, pulling...`：先检查腾讯云动态导出目录最近 mtime。礼物回复、计分礼物、房间消息分片、语音转录持续更新，上麦录音会话正在发布/核对同期消息，或翻牌 HTML/音视频刚更新时，这是正常现象，不代表指纹判断失效。
- 如果动态数据变化却总是 `groups=core,dynamic`：检查 `core` 目录是否真的持续变化；如果没有，检查状态文件 `/tmp/snh48_sync_from_tencent.state.core` 是否被删除或无法写入。
- 如果反复出现 `previous check still running, skipped` 或 `previous sync still running, skipped`：检查 SSH 是否卡住、网络是否异常，以及 `/tmp/snh48_sync_from_tencent*.lock` 是否被长期持有。
- 如果阿里云日志出现 `Permission denied` 或 `Host key verification failed`：检查阿里云到腾讯云的 SSH 免密登录、known_hosts 和腾讯云登录白名单。
- 如果腾讯云旧推送日志继续更新：说明旧 cron、screen、systemd 或手动循环被恢复，应先停用旧任务，再保留阿里云主动拉取。
- 如果源文件已更新但阿里云文件长期落后：先保留阿里云现有数据，排查同步脚本和日志；不要删除或覆盖 `/home/snh48-fan-hub` 运行数据。
- 如果日志停在 `room_voice_replays payload done` 而没有 `manifest committed`：不要手工复制 manifest；先修复 SSH/rsync 后重跑 `bash deploy/sync-from-tencent.sh dynamic`，让脚本完成原子提交。
- 如果 `curl` 偶发 DNS 失败，但 SSH 文件比对和同步日志正常：重试 API 检查，优先以同步日志和两端文件时间戳判断同步链路。

### 手动恢复

优先在阿里云手动拉取：

```bash
cd /home/snh48_web
bash deploy/sync-from-tencent.sh
tail -n 40 /var/log/snh48/sync-from-tencent.log
```

也可以只拉取指定分组：

```bash
bash deploy/sync-from-tencent.sh core
bash deploy/sync-from-tencent.sh dynamic
```

只有确认阿里云主动拉取链路不可用，且用户明确同意临时兜底时，才在腾讯云手动执行：

```bash
cd /home/snh48_web
bash deploy/sync-to-aliyun.sh
```

不要把腾讯云手动兜底脚本重新加入生产 cron 或 15 秒常驻循环。

## 2. 双服务器版本化状态与可靠待处理箱

目的：确认两个域名的可写业务状态由腾讯云统一提交、复制积压可恢复，并且管理员能看到每条待办的来源服务器。

### 两端检查命令

```bash
cd /home/snh48_web

# 只显示本机角色和开关，不输出密码或请求正文
/home/snh48_web/venv/bin/python -c 'from website import config as c; print(c.SHARED_STATE_NODE_ID, c.SHARED_STATE_IS_PRIMARY, c.SHARED_STATE_SYNC_ENABLED, bool(c.SHARED_STATE_PEER))'

# 正常应为空；对端故障时允许暂时积压，但不能长期增长
find website/data/shared_state_outbox -type f -name '*.json' -printf '%p\n' 2>/dev/null

# 历史命令只输出元数据
/home/snh48_web/venv/bin/python script/shared_state_history.py list scroller --limit 1
/home/snh48_web/venv/bin/python script/shared_state_history.py list room_ignore --limit 1
/home/snh48_web/venv/bin/python script/shared_state_history.py list score_business --limit 1
/home/snh48_web/venv/bin/python script/shared_state_history.py list memories --limit 1

du -sh website/data/shared_state_history website/data/action_inbox website/data/shared_state_outbox 2>/dev/null
```

在浏览器登录 `/ob`，确认可靠待处理箱中的请求分别显示“来源：腾讯云 cjy.plus”或“来源：阿里云 cjy.我爱你”，并抽查一次状态更新后另一端能看到相同结果。不要在截图或聊天中暴露邮箱和投诉正文。

### 日志归档告警与 Bot

```bash
# 两端都应能看到可读服务别名和历史兼容 unit 指向同一服务
systemctl is-active snh48-web-tencent-private.service snh48-web.service 2>/dev/null || true
ssh root@8.210.188.184 'systemctl is-active snh48-web-aliyun-public.service snh48-aliyun.service 2>/dev/null || true'

# 归档最近一次结果；失败时应保持日志文件，不得出现已备份凭据或明文密钥
journalctl -u snh48-website-log-archive.service -n 40 --no-pager

# 腾讯云 Bot 转发器状态（包含 observability_alert 的投递计数）
cd /home/snh48-fan-hub
venv/bin/python3 scripts/feishu/feedback_chat_forwarder.py status
```

当归档任务处于 fail-closed 状态时，`/ob` 处理箱应出现“系统告警”，并显示“来源：腾讯云 cjy.plus”或“来源：阿里云 cjy.我爱你”；腾讯云的 `feishu-feedback-chat-forwarder.service` 应在下一轮扫描后出现一次待投递/已投递记录。故障持续期间不重复发送，恢复后出现一条“系统告警已恢复”。服务别名分别保留“非公开站”和“公开站”角色含义，但事件显示名以域名区分节点。

### 合格标准与恢复

- 腾讯云输出 `tencent True True True`；阿里云输出 `aliyun False True True`。
- 四类资源至少有一个当前 revision，当前 JSON 的 `_state.revision` 能在对应历史列表中找到。
- 正常网络下 outbox 为空；对端不可用期间产生的文件在恢复后逐步清空。
- 延迟到达旧版本不会改变当前 revision；不得手工用阿里云文件覆盖腾讯云。
- outbox 长期不清空时先验证双方 SSH 和 `script/shared_state_peer.py`，再查看网站启动日志；保留积压文件。需要补发当前权威版本时，在腾讯云运行：

```bash
/home/snh48_web/venv/bin/python script/shared_state_history.py replicate memories
```

- 历史恢复只在腾讯云运行 `script/shared_state_history.py restore ...`；恢复也会生成新 revision。完整说明见 `doc/shared_runtime_state.md`。

## 3. 访问统计、资源快照与日志留存

两个节点分别运行观测任务；不要把两个节点的请求量或资源曲线合并后判断规格：

| 节点 | 专用访问日志 | 统计目录 | 日志归档 COS 配置 |
|------|--------------|----------|-------------------|
| 腾讯云非公开站 `cjy.plus` | `/var/log/nginx/snh48_access.log*` | `/var/lib/snh48-web/metrics/tencent/` | 使用腾讯云 fan-hub 私有配置 |
| 阿里云公开站 `cjy.我爱你` | `/var/log/nginx/snh48_aliyun_access.log*` | `/var/lib/snh48-web/metrics/aliyun/` | 当前不放置 fan-hub 凭据，超过阈值时 fail-closed |

每日检查命令（两台机器分别执行）：

```bash
systemctl is-enabled snh48-website-metrics.timer snh48-website-log-archive.timer
systemctl is-active snh48-website-metrics.timer snh48-website-log-archive.timer
systemctl show snh48-website-metrics.service snh48-website-log-archive.service \
  -p Result -p ExecMainStatus -p ActiveEnterTimestamp
systemctl start snh48-website-metrics.service
systemctl start snh48-website-log-archive.service
cat /var/lib/snh48-web/metrics/<node_id>/latest.json
cat /var/lib/snh48-web/metrics/<node_id>/daily.json
du -sh /var/log/nginx /var/lib/snh48-web/metrics/<node_id> /var/lib/snh48-web/log-archives/<node_id>
```

合格标准：metrics timer 和 archive timer 均为 `enabled` / `active`；metrics service 最近一次 `Result=success` 且 `latest.json` 更新时间在 5--10 分钟内；`daily.json` 中应持续出现按小时的 `hourly` 聚合，供峰值容量分析；`latest.json` 的 `resources.website_process` 应包含对应网站服务的 RSS/HWM 字段，便于识别 QA 冷启动峰值；日志总量未超过 1 GiB 时 archive service 成功退出且不删除文件。超过阈值时，只有 COS 上传、远端对象大小校验以及本地 inode/大小/mtime 复核全部成功才允许删除最旧轮转日志；任何失败都必须保留文件并在 journal 中留下失败原因。阿里云当前没有归档凭据，因此即使未来超过阈值也只会报警并保留日志。

```bash
journalctl -u snh48-website-metrics.service -u snh48-website-log-archive.service \
  --since 'today' --no-pager
```

该任务只管理 Nginx 网站日志，不 vacuum systemd journal。journal 的容量要单独查看：

```bash
journalctl --disk-usage
```

## 公演互动文本副本（2026-10-08）

用户已确认腾讯云长期保留、阿里云同步及COS备份的实施范围。阿里云原有每分钟主动拉取的core组新增 `/home/snh48-fan-hub/performance_record/陈嘉仪_161808449/`，仅同步 `.json/.jsonl/.csv/.lrc`。数据是该成员参演公演的整场公开互动，包含送给其他参演成员的礼物；公演视频不采集，Token、配置、collector状态、验收诊断和COS暂存不复制。

本次没有网站页面/API变化、不新增公开访问入口、不改变同步方向或cron频率；同步脚本通过GitHub更新，服务器运行数据不进Git。验收检查源/目标成员索引及稳定文本SHA-256，查看 `/var/log/snh48/sync-from-tencent.log`。生产契约位于 fan-hub 的 `doc/pocket48_performance_capture.md`。
