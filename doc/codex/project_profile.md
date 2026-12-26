# 项目 Profile：SNH48 Web

本文件放本项目特有信息。可复用流程不要直接写死服务器细节，应从这里读取。

## 基本信息

| 项目 | 值 |
|------|----|
| 项目根目录 | `/mnt/zhitainew/snh48_web` |
| 主应用 | FastAPI，入口 `python -m website.main` |
| 前端资源 | `website/static/js/`、`website/static/css/` |
| 生产前端产物 | `website/static/js-dist/`、`website/static/css-dist/` |
| 知识库子项目 | `transcript_analyze/` |
| 数据生成工程 | `/mnt/zhitainew/snh48/snh48-fan-hub`（本地），`/home/snh48-fan-hub`（服务器） |
| 数据对接文档 | `snh48-fan-hub/schedule_record/网站开发对接说明.md` |
| 页面清单 | `doc/website_pages.md` |
| 安全文档 | `doc/security/security_baseline.md` |
| 部署手册 | `deploy/TODO.md` |

## 环境

| 环境 | 域名 | IP | 服务管理 | Nginx 配置 |
|------|------|----|----------|------------|
| 腾讯云 | `cjy.plus` | `124.222.72.203` | `snh48-web.service`（可读别名 `snh48-web-tencent-private.service`） | `/etc/nginx/conf.d/snh48.conf`，来源 `deploy/nginx.conf` |
| 阿里云香港 | `cjy.我爱你` / `cjy.xn--6qq986b3xl` | `8.210.188.184` | `snh48-aliyun.service`（可读别名 `snh48-web-aliyun-public.service`） | `/etc/nginx/conf.d/cjy.xn--6qq986b3xl.conf`，来源 `deploy/nginx-aliyun.conf` |

### 阿里云运行与 SSH 边界

- `snh48-aliyun.service` 使用不可登录的 `snh48-web` 账号、`UMask=0077`、`NoNewPrivileges=yes` 和 systemd 文件系统/设备沙箱；版本化 unit 为 `deploy/systemd/snh48-aliyun.service`，可读别名为 `snh48-web-aliyun-public.service`，权限入口为 `deploy/harden_aliyun_runtime_permissions.sh`。
- FastAPI 只监听 `127.0.0.1:8000`。网站运行数据由 `snh48-web` 以目录 `0700` / 文件 `0600` 管理；`.env` 和 `/var/log/snh48` 仍由 root 以 `0600` 文件权限管理。
- 阿里云 `snh48-weibo-img-proxy.service` 使用 systemd `DynamicUser`，只监听 `127.0.0.1:8899`；unit 源在 fan-hub 的 `deploy/systemd/snh48-weibo-img-proxy-aliyun.service`，公网只能经 Nginx `/image-proxy/` 访问。
- 阿里云 sshd 只允许公钥认证；root 只能用公钥登录，密码、keyboard-interactive、GSSAPI 和 X11 转发均关闭。网站跨云共享状态使用 `/var/lib/snh48-web/.ssh/` 下的专用密钥，远端 `authorized_keys` 只允许 `mutate` / `inbox-put` peer 子命令，不是交互式 root 通道。root cron 的必要数据拉取使用独立运维密钥，不与网站进程共享。

### QA 节点边界

- `QA_ENABLED` 控制当前节点是否注册 QA API、执行知识库归档维护和启动模型预热；默认值为 `true`。
- 腾讯云设置 `QA_ENABLED=false`，`/qa` 只返回本机 503 未启用页面，`/api/qa/*` 不注册，不保留知识库索引和嵌入模型缓存。
- 腾讯云约 1.9 GiB 物理内存，保留系统级 4 GiB `/swapfile-4g`（由 `/etc/fstab` 开机启用，优先级 10）供采集和维护峰值缓冲；QA 停用并不意味着整机不再需要 swap。容量变更记录见 fan-hub `doc/running_status.md`。
- 阿里云保持 `QA_ENABLED=true` 并独立提供 QA。两个站点之间不设置 QA 跳转或互链。
- `website/requirements.txt` 只包含所有节点共用的基础网站依赖；只有 QA 节点另外安装 `transcript_analyze/requirements_kb_qa.txt`。部署目标的 `qa_enabled` 决定全新引导时是否克隆知识库子项目并安装其依赖。
- QA 知识库默认在应用启动阶段加载，避免嵌入模型在已运行服务的后台线程中初始化时阻塞或死锁；启动加载失败会返回可重试状态，前端可以稍后触发懒加载。懒加载最长等待时间由 `QA_ENGINE_LOAD_TIMEOUT_SECONDS` 控制（默认 300 秒），旧加载线程结束后不会覆盖新的构建结果。
- QA 关闭不影响 `website/data/action_inbox/` 中已有邮箱请求事件，也不授权删除历史问答归档或原始转录文件。

### 阿里云 HTTPS 证书与月度提醒

- 阿里云公开站 HTTPS 使用 Let's Encrypt / Certbot，证书路径为 `/etc/letsencrypt/live/cjy.xn--6qq986b3xl/fullchain.pem`，私钥路径为 `/etc/letsencrypt/live/cjy.xn--6qq986b3xl/privkey.pem`。
- Nginx 仓库配置来源为 `deploy/nginx-aliyun.conf`，线上路径为 `/etc/nginx/conf.d/cjy.xn--6qq986b3xl.conf`。
- Certbot 自动续期由阿里云 `certbot.timer` 负责；不要在证书仍有效、自动续期存在时手动替换。
- 月度提醒机制见 `doc/ops/https_certificate_reminder.md`。阿里云 root cron 每月运行 `script/check_https_certificate.py`，日志写入 `/var/log/snh48/https-cert-reminder.log`，最新报告写入 `/home/snh48_web/website/data/ops_reminders/https_certificate.md`。
- 2026-07-05 检查结论：线上 HTTPS 可用，证书到期时间为 `2026-09-02 00:09:46+00:00`，阿里云存在 `certbot.timer`。

### 云安全与登录白名单

- 2026-07-03：因阿里云主动拉取腾讯云运行数据会每分钟从 `8.210.188.184` 登录腾讯云 `124.222.72.203`，用户已在腾讯云主机安全/登录风险白名单中加入阿里云 IP `8.210.188.184`。
- 如果未来停用阿里云 `8.210.188.184`、迁移到新的云服务器，或新增运行数据同步目标，必须提醒用户在腾讯云控制台删除旧白名单 IP 或新增新服务器 IP。
- 不要把白名单当作通用放行策略；它只对应当前阿里云主动拉取腾讯云运行数据的 SSH 登录告警降噪。

### 网站观测与日志保留

- 两个网站节点各自运行 `snh48-website-metrics.timer`（每 5 分钟）和 `snh48-website-log-archive.timer`（每天 03:20）。对应 unit 源文件为 `deploy/systemd/snh48-website-{metrics,log-archive}.{service,timer}`，安装入口为 `deploy/install_observability.sh`。
- 统计只按节点保存：腾讯云读取 `/var/log/nginx/snh48_access.log*`，输出到 `/var/lib/snh48-web/metrics/tencent/`；阿里云读取 `/var/log/nginx/snh48_aliyun_access.log*`，输出到 `/var/lib/snh48-web/metrics/aliyun/`。目录和 JSON 为 root-only，不进入业务双向同步，也不提交 Git。
- `daily.json` 保存请求数、页面请求数、状态码、响应字节、匿名访客和按小时峰值聚合；`snapshots.jsonl` 保存 CPU、负载、内存/Swap、根盘、磁盘 I/O 以及网站服务进程 RSS、`VmHWM`、进程 swap 和线程数的周期快照。两台机器必须分别分析，不能把公开站流量与非公开数据生成主机混成一个规格结论。
- 仓库 `/etc/logrotate.d/nginx` 规则继续每日压缩，但 `rotate=1000000000`，普通轮转不会在实际运行周期内因份数删除日志。归档服务只有在 `/var/log/nginx/*.log*` 总量超过 1 GiB 时才选择最旧的非活动轮转文件；它会先生成带逐文件 SHA-256 的 tar.gz、上传 COS、校验远端大小并复核 inode/大小/mtime，全部通过后才删除。
- 腾讯云归档服务可读取 fan-hub 的私有 COS 配置 `/home/snh48-fan-hub/config/rclone_cos_archive.conf` 和 `cos_archive_credentials.json`；阿里云严禁复制这些 fan-hub 凭据，当前无 COS 时归档任务 fail-closed（只报警、不删除），需另行配置受限跨云归档通道后才可清理。systemd journal 不由该任务 vacuum。
- fail-closed 事件会写入网站 `action_inbox` 的 `observability_alert` / `observability_recovery` 不可变事件，按节点和故障类型去重；OB 处理箱显示来源和最新状态，腾讯云 `feishu-feedback-chat-forwarder.service` 通过现有陈嘉仪网站 Bot 投递红色告警/绿色恢复卡片。阿里云不保存飞书凭据。
- 观测服务的私有环境文件为 `/etc/snh48-web/observability.env`（权限 `0600`）；修改节点路径、阈值、COS 前缀或定时周期时，必须同步更新 `doc/runtime_migration.md`、`doc/daily_website_check.md` 和 `doc/running_status.md`，并在两台机器分别查看 timer、最近一次 service 结果和 metrics 输出。

## 数据生成工程依赖

本网站运行时读取 `snh48-fan-hub` 生成的数据。修改 `/timeline`、直播回放、图片代理、`EVENTS_CSV_PATH`、`MILESTONES_CSV_PATH`、`SCHEDULE_CSV_PATH`、`LIVE_PUSH_REPLAY_ROOT` 或相关展示逻辑前，先确认这份数据契约。

| 环境 | `snh48-fan-hub` 角色 | 同步策略 |
|------|----------------------|----------|
| 本地 | 功能验证副本，路径 `/mnt/zhitainew/snh48/snh48-fan-hub` | 与腾讯云全量工程通过 GitHub 同步，主要用于验证脚本和对接逻辑 |
| 腾讯云 | 全量代码和数据生成服务器，路径 `/home/snh48-fan-hub` | 常驻采集、监控、生成网站数据，供内地版暨测试版网站使用 |
| 阿里云香港 | 网站必要数据副本，路径 `/home/snh48-fan-hub` | 由阿里云 cron 主动从腾讯云拉取最小数据集，供香港版暨对外公开版网站使用 |

网站必要数据集：

- `schedule_record/chenjiayi_events.csv`（事件/行程主文件，网站优先读取）
- `schedule_record/chenjiayi_milestones.csv`（里程碑独立文件，列结构同主文件，网站全部归入 event 分类；不存在时跳过）
- `schedule_record/schedule.csv`（事件/行程兼容副本，旧配置和回退读取）
- `social_record/timeline/chenjiayi_social_timeline.json`（微博/抖音已过滤的轻量时光轴数据；网站消费副本，阿里云不运行采集器）
- `/home/snh48_web/website/data/scroller_texts.json`（首页背景词非 Git 运行状态）
- `/home/snh48_web/website/data/memories/memories.json`（记忆页运行数据；格式示例见 `website/data/memories/memories.example.json`）
- `live_record/live_index.csv`（统一直播索引；网站按 `push_bj`、`live_ctime_bj`、`start_bj` 依次回退取开播时间）
- `live_record/陈嘉仪_161808449/`（场次目录，含官方回放和弹幕）
- `room_record/陈嘉仪_161808449/live_covers/`（本地封面兜底归档；页面优先使用 `live_index.csv` 中的官方 `live_cover_url`，本地文件继续由采集器下载保留）
- `room_record/陈嘉仪_161808449/gift_replies/`
- `room_record/陈嘉仪_161808449/metadata/messages.jsonl` 与 `metadata/messages_YYYY-MM.jsonl` 月封存文件（房间消息 jsonl 事实表，按 `room_type` / `room_label` 标识来源；2026-10-16 起替代已退役的 `messages_shards/` 分片）
- `room_record/陈嘉仪_161808449/audio_transcripts/`
- `room_record/陈嘉仪_161808449/room_voice_replays/`（同步默认 AAC-LC 单声道兼容版、源 AAC 原始音质版 M4A、会话元数据和同期消息；不含原始 FLV）
- `room_record/陈嘉仪_161808449/score_gifts/`
- `room_record/all_members/`（`score_board.json`、`chicken_board.json` 全员鸡腿周/月榜、成员/队伍元数据等，排除 `cache/`）
- `pocket48_ranks/`（口袋48榜单公开只读小数据：`陈嘉仪_161808449/`、`members/current.json` 与 `members/weekly/` 成员房间粉丝周榜（含 `legacy_import` 陈嘉仪旧快照）、`official_weekly/board.json` 官方成员周榜历史 Top7、`mvp_monthly/board.json` 公演MVP月榜；排除采集锁；`/pocket48-ranks` 页面数据源）
- `room_record/pk_scores/current.json`（房间计分 PK 派生小数据；首轮只供腾讯云 `/score-pk`，阿里云同步待用户验收后另行确认）
- `flip_data/web/`（密码保护的脱敏账号清单、schema v4 账号数据和默认兼容副本）
- `flip_data/audio/{account_id}/`、`flip_data/video/{account_id}/`（账号级本地播放兜底；页面优先播放记录中的 48 官方 `official_url`，本地文件继续下载保留；不含 `metadata/`、Token 或登录状态）
- 图片通过网站 `/image-proxy/` 访问，不把 `schedule_record/images/` 作为阿里云常规同步项。

数据同步脚本：

```bash
python3 deploy/deploy.py sync-data tencent aliyun
bash deploy/sync-from-tencent.sh
bash deploy/sync-from-tencent-if-changed.sh
bash deploy/sync-from-aliyun.sh
bash deploy/sync-from-aliyun-if-changed.sh
bash deploy/sync-to-aliyun.sh
bash deploy/sync-to-aliyun-if-changed.sh
```

线上自动同步为双向（2026-10-16 迁移后）：正向由阿里云 cron 每分钟运行 `deploy/sync-from-tencent-if-changed.sh`，通过 SSH 分组检查腾讯云源数据指纹，只有变化时调用 `deploy/sync-from-tencent.sh` 拉取 `core`/`dynamic`/`hub` 分组；反向由腾讯云 cron 每分钟运行 `deploy/sync-from-aliyun-if-changed.sh`，变化时调用 `deploy/sync-from-aliyun.sh` 把阿里云产出的派生数据拉回 `derived`/`notify` 分组。`deploy/sync-to-aliyun.sh`、`deploy/sync-to-aliyun-if-changed.sh` 和 `deploy/sync-to-aliyun-loop.sh` 只作为腾讯云临时手动推送兜底，不应放回腾讯云生产 cron 或常驻进程。`deploy.py sync-data` 是本地手动触发入口。正向网站消费数据和手动推送 shell 脚本在每次 rsync 接收时强制 `root:snh48-web`、目录 `0750`、文件 `0640`，因此原子替换文件后网站进程仍保持只读访问；不能改回继承腾讯云 `root:root 0640` 的接收方式。正向 `hub` 组是例外：它投递 fan-hub 自动化输入（含 `config/accounts.json`、`config/koudai_token.json` 等 Token 配置），保持源端 root 权限，不套用网站组参数。正向单文件（社交时间轴、直播汇总及 hub 组单文件）采用显式存在性检查：源文件确认不存在时删除阿里云对应文件，SSH 检查失败则不删除；这样源端删除不会留下陈旧副本。`room_voice_replays/` 在正向入口中都采用 payload 先同步、`manifest.json` 临时文件原子改名、旧 payload 最后清理的发布顺序，避免大音频传输期间网站提前看到半个新会话；反向 `flip_data/web` 同样先 payload 后原子提交 `accounts.json`。管理员新增的事件和行程自 2026-10-16 起在阿里云写入 fan-hub 事件/行程 CSV，经反向 `derived` 组回流腾讯云。四个可写业务状态不进入普通分组同步，也不走 Git；即时一致性由 `doc/shared_runtime_state.md` 的腾讯云权威提交、阿里云操作转发、版本复制和持久 outbox 保证。计分礼物目录的只读派生文件走反向 `derived`，正反向所有 rsync 入口都排除可写的 `live_business_fulfillments.json` 和 `.*.lock`。反向同步所有目录不用 `--delete`、统一加 `--update` 防回滚、源缺失只跳过不删腾讯云本地文件；`notifications/notification_events.jsonl` 只落地腾讯云 `notifications/aliyun_relay/`，不覆盖本地同名文件；`private_handover/移交包/行程组/` 为阿里云权威、腾讯云不再写，正向 hub 对该目录用 `--update` 防旧副本回滚。已退役的 `website/data/manual_events.csv` 不加入任何同步源，正向两个同步入口会主动清理阿里云旧副本。

自动同步运行状态口径：

- 阿里云 cron：`* * * * * bash /home/snh48_web/deploy/sync-from-tencent-if-changed.sh >> /var/log/snh48/sync-from-tencent.log 2>&1`
- 阿里云日志：`/var/log/snh48/sync-from-tencent.log`
- 阿里云状态文件：`/tmp/snh48_sync_from_tencent.state.core`、`/tmp/snh48_sync_from_tencent.state.dynamic`、`/tmp/snh48_sync_from_tencent.state.hub`
- 阿里云锁文件：`/tmp/snh48_sync_from_tencent_change.lock`、`/tmp/snh48_sync_from_tencent.lock`
- 腾讯云 cron（2026-10-16 新增反向）：`* * * * * bash /home/snh48_web/deploy/sync-from-aliyun-if-changed.sh >> /var/log/snh48/sync-from-aliyun.log 2>&1`
- 腾讯云反向日志：`/var/log/snh48/sync-from-aliyun.log`
- 腾讯云反向状态文件：`/tmp/snh48_sync_from_aliyun.state.derived`、`/tmp/snh48_sync_from_aliyun.state.notify`
- 腾讯云反向锁文件：`/tmp/snh48_sync_from_aliyun_change.lock`、`/tmp/snh48_sync_from_aliyun.lock`
- 腾讯云旧推送日志：`/var/log/snh48/sync-to-aliyun.log`，新方案接管后不应持续更新。

同步分组（2026-10-16 迁移后）：正向 `core` 包含社交时间轴、直播回放汇总与录像索引、公演互动文本、直播封面和房间原始数据白名单；`dynamic` 包含成员房间上麦回放发布包、粉丝数记录和口袋48榜单快照；`hub` 包含微博/B站监控清单、管理员反馈中心、社交事件队列、口袋48账号配置和行程组初始投递（`--update` 防回滚）。反向 `derived` 包含事件/行程 CSV 与 `schedule_record/backups/`、礼物回复、语音转录、计分礼物只读派生文件、`room_record/pk_scores/`、脱敏 `flip_data/web/` 和账号级翻牌音视频、小助理草稿状态、行程组回流；`notify` 包含 `codex_runs/` 和 `notification_events.jsonl` 中继（落地 `aliyun_relay/`）。翻牌数据先同步账号 JSON，再原子提交 `web/accounts.json`（两个方向一致）。手动运行 `bash deploy/sync-from-tencent.sh` 或 `bash deploy/sync-from-aliyun.sh` 不带参数时拉取该方向全部分组，也可以显式传分组名。

排查时不要把每分钟 `source changed groups=dynamic, pulling...`（或反向 `groups=derived`）直接判定为异常。`room_voice_replays/`、`fan_counts/`、`pocket48_ranks/` 与阿里云侧礼物回复、语音转录、计分礼物、翻牌产物等派生数据在后台更新时，对应组指纹会变化，每分钟拉取是预期行为。判断是否异常时，应结合产地最近 mtime、两端同步日志和 1 到 2 分钟延迟。如果长期出现多组同时每分钟触发，需要确认是否真的有持续变化，或检查状态文件是否被清理。

修改同步方向、频率、源路径、目标路径或服务器 IP 时，必须同时更新 `doc/daily_website_check.md`、`doc/running_status.md`、`doc/security/security_baseline.md` 和 `AGENTS.md`；并验证阿里云 cron 已启用、腾讯云旧推送 cron/进程已停用、稳定小文件两端 hash 一致。

数据同步后如需预热图片代理缓存：

```bash
python3 deploy/deploy.py sync-data tencent aliyun --prewarm
python3 deploy/deploy.py prewarm-image-cache aliyun
```

## 本地验证命令

```bash
python3 -m compileall -q website
for f in website/static/js/*.js website/static/js-dist/*.js; do node --check "$f" || exit 1; done
python3 -m py_compile deploy/deploy.py
for f in deploy/deploy.sh deploy/sync-to-aliyun.sh deploy/sync-to-aliyun-if-changed.sh deploy/sync-from-tencent.sh deploy/sync-from-tencent-if-changed.sh; do bash -n "$f" || exit 1; done
git diff --check
```

修改源 JS/CSS 后还必须运行：

```bash
node script/obfuscate_js.cjs
```

## 功能维护备注

新增 `/pocket48-ranks` 页面（2026-12-15）：密码 `POCKET48_RANKS_PASSWORD` 留空复用 `SCORE_GIFTS_PASSWORD`，60 分钟路径限定 HttpOnly Cookie（`/api/pocket48-ranks`），数据来自 fan-hub `pocket48_ranks/members/`、`pocket48_ranks/mvp_monthly/board.json` 和 `room_record/all_members/chicken_board.json`；页面详情见 `doc/website_pages.md`。

新增 `/annual-report` 年度关系报告查询页（2026-12-23，短入口 `/report`）：密码 `ANNUAL_REPORT_PASSWORD` 留空复用 `ROOM_MESSAGES_PASSWORD`（room 页面密码，room 为空再回退 `GIFT_REPLIES_PASSWORD`），60 分钟路径限定 HttpOnly Cookie（`/api/annual-report`），数据经腾讯云 root 特权桥或共享状态桥调用口袋48公开 `view_report`/`star_list`，Token 只在腾讯云 `account_pool`；用户输入支持 `/api/annual-report/users` 从动态维护的口袋48用户库（`fan_identity_web.json`，经 `identity_index.py`）按口袋号/昵称任意位置关键字（开头/中间/结尾）推荐，并合并 `annual_report_shares.json` 标记/优先已分享用户、展示可查询小偶像，空输入展示最近分享用户并自动切换已记录的小偶像；`/view` 每 IP 每 60 秒最多 20 次、`/users` 每 IP 每 60 秒最多 120 次，成功/未分享/星列表缓存 300/30/3600 秒；页面详情和数据契约见 `doc/website_pages.md`，用户库登记见 fan-hub `doc/codex/fan_identity_library.md`，分享索引见 fan-hub `doc/codex/annual_report_share_index.md`。

密码保护页的登录反馈分为“正在验证密码”和“密码正确，正在加载数据”两阶段。礼物、房间消息、计分礼物、观察页和记忆页通过轻量 `/verify` 接口先确认密码；翻牌、上麦回放和隐藏社交凭据页使用 `/login` 写入路径限定 Cookie。密码已确认后若完整数据读取失败，前端保留登录状态并提供免重输密码的重试按钮。

### 社交 Cookie 隐藏管理页

- 页面 `/social-credentials-admin` 不进入任何公开导航并设置 `noindex,nofollow`；API 前缀 `/api/social-credentials`。
- 只在腾讯云主节点启用更新；`SHARED_STATE_IS_PRIMARY=false` 时无论环境开关如何均返回 403。阿里云不保存 Cookie，也不需要 fan-hub 采集脚本或桥。
- 新 Cookie 只经 HTTPS 请求体和本机 Unix Socket 请求体传给独立的 `snh48-privileged-bridge-social.service`，再通过 stdin 交给 fan-hub 的 `scripts/web/social_credentials_admin.py`；固定命令桥先实时验证，成功后原子替换微博/抖音对应主备槽位或 B站主槽位，响应、进程参数和日志不含 Cookie。网站服务本身没有 sudo 或 fan-hub 写权限。
- 2026-12-25 起口袋48登录拆为两个独立入口：`/api/social-credentials/pocket48/*`（自动任务账号池登录，沿用入池/翻牌刷新）与 `/api/social-credentials/pocket48-schedule/*`（行程发布台小助理 `174063630` 专用，会话 `purpose=schedule_publish`，校验 `userId`、仅标记个人号、不入池不建翻牌任务）；两入口会话不可交叉使用。
- 生产应设置独立 `SOCIAL_CREDENTIALS_ADMIN_PASSWORD`；迁移期留空复用现有 `OB_PASSWORD`。相关边界见 fan-hub `doc/social_credentials_admin.md`。

### 礼物回复管理页

入口和文档：

- 页面入口：逐条明细 `/room/gifts`；综合回礼 `/room/gift-senders`，并从 `/room` 顶部进入；旧 `/gift-replies`、`/gift-replies/senders` 和 `/gr` 不保留兼容路由
- API：`/api/gift-replies/verify`、`/api/gift-replies/data`、`/api/gift-replies/summary`、`/api/gift-replies/senders`、`/api/gift-replies/sender-history`
- 数据源：`GIFT_REPLIES_DIR`，默认 `/home/snh48-fan-hub/room_record/陈嘉仪_161808449/gift_replies/`
- 鉴权：独立环境变量 `GIFT_REPLIES_PASSWORD`，请求头 `X-Gift-Replies-Password`
- 数据契约：`/home/snh48-fan-hub/doc/gift_reply_data_contract.md`

维护边界：

- 页面不进入公开导航，仅 URL 访问并要求密码。
- 逐条明细默认每页 `100` 条，页面默认不自动刷新；顶部提供“刷新”按钮，用户点击后才重新拉取数据。综合回礼页同样不轮询，点击“刷新”后重新读取轻量 summary 和送礼人列表，不自动打断当前阅读。`refresh_interval_seconds` 仅保留在派生数据中供其他消费方参考。
- 综合回礼页以稳定 `sender_id`（缺失时回退昵称）聚合同一送礼人的日期范围内历史，送礼人和组内礼物都按最新送礼时间倒序；默认起始日期为 `2026-05-30`，默认显示全部送礼人，可筛选“有未回复”或“已全部回复”，每个送礼人栏始终显示对应状态标签。
- 送礼人摘要一次返回全部匹配结果并默认折叠；展开时再按需请求该人的历史，避免首屏下载所有礼物明细。统计与个人计数默认隐藏，由页面上的低显眼度“统计”按钮切换；标题及返回 Room、逐条明细入口随页面滚动自然离开视野，不固定占据顶部空间。
- 综合回礼页只整理和展示真实逐条回礼状态，不自行推断一次综合感谢覆盖了哪些旧礼物，也不写入额外回礼状态。
- 后端只读取 `gifts.csv` 和 `summary.json` 派生小数据，不读取或同步完整 `messages.csv`、语音原文件、图片归档或敏感配置。

### 房间消息管理页

入口和文档：

- 页面入口：`/room-messages`，短入口：`/room`。
- API：`/api/room-messages/verify`、`/api/room-messages/data`、`/api/room-messages/summary`、`/api/room-messages/ignore-latest-batch`、`/api/room-messages/undo-ignore`
- 数据源：优先读取 `ROOM_MESSAGES_METADATA_DIR` 的 jsonl 事实表（`messages.jsonl` 主文件 + `messages_YYYY-MM.jsonl` 月封存），默认 `/home/snh48-fan-hub/room_record/陈嘉仪_161808449/metadata/`；回退顺序为历史分片目录、已退役的 `ROOM_MESSAGES_CSV_PATH`；消息字段中的 `room_type=main/small` 和 `room_label=公开房间/小房间` 用于页面标识公开房间或小房间
- 语音转录参考：`ROOM_AUDIO_TRANSCRIPTS_PATH`，默认 `/home/snh48-fan-hub/room_record/陈嘉仪_161808449/audio_transcripts/room_audio_transcripts.jsonl`
- 忽略状态：`ROOM_MESSAGES_IGNORE_PATH`，默认 `/home/snh48_web/website/data/room_messages_ignored_batches.json`
- 鉴权：默认复用 `GIFT_REPLIES_PASSWORD`；如需单独密码可设置 `ROOM_MESSAGES_PASSWORD`；请求头 `X-Room-Messages-Password`

维护边界：

- 页面不进入公开导航，仅 URL 访问并要求密码。
- 交互是聊天记录式加载：首次读取最新一批，向上滚动加载更早消息，不使用页码切换。
- 语音转录参考是按 `message_id` 关联的派生小文本数据；缺失时页面隐藏转录块，不影响音频消息展示。
- 为支持阿里云房间消息页，数据同步清单通过房间原始数据组同步 `metadata/` 下的 jsonl 事实表（主文件 + 月封存文件 + 封存清单）；`messages_shards/` 分片目录与完整 `messages.csv` 均已退役（2026-10-16，最终快照归档 COS `raw/backups/critical/2026-10-16/`）。忽略状态文件位于 `website/data/room_messages_ignored_batches.json`，不由 Git 跟踪；两端按钮都发送操作到腾讯云权威节点串行提交并保存历史，再复制 revision 到阿里云。不要恢复 GitHub 同步或整文件双向覆盖。

### 成员房间上麦回放页

入口和文档：

- 页面入口：`/room-voice-replays`，短入口：`/radio`
- API：`/api/room-voice-replays/login`、`/sessions`、`/sessions/{session_id}`、`/sessions/{session_id}/segments/{filename}`
- 数据源：`ROOM_VOICE_REPLAYS_DIR`，默认 `/home/snh48-fan-hub/room_record/陈嘉仪_161808449/room_voice_replays/`
- 鉴权：`ROOM_VOICE_REPLAYS_PASSWORD`，默认复用 `ROOM_MESSAGES_PASSWORD`；登录成功后使用仅限 API 路径的 HttpOnly Cookie，也可用 `X-Room-Voice-Replays-Password`。跨云完整性检查使用独立 `ROOM_VOICE_REPLAYS_MONITOR_TOKEN` 和 `X-Room-Voice-Replays-Monitor-Token`，只允许 GET 元数据和音频 Range，不能调用 `/login` 或签发 Cookie
- 数据契约：`/home/snh48-fan-hub/doc/room_voice_replay_data_contract.md`

维护边界：

- 页面不进入公开导航并设置 `noindex,nofollow`；会话元数据、同期消息和 M4A 都必须先鉴权。
- 音频只通过校验后的固定文件名和支持 HTTP Range 的 API 提供，不把回放目录挂到 `/static`。
- 页面按整场墙钟时间同步消息，并根据 `wall_start_offset_seconds` 切换多个音频段；断流缺口应如实显示。
- schema v2 默认播放 AAC-LC 单声道兼容版；用户可切换到源 AAC 无二次编码的原始音质版，切换时保持当前分段、秒数和播放状态。schema v1 单文件会话继续降级为兼容播放。
- 点击或拖动原生音频进度条、点击同期消息、切换音频分段或播放模式时，播放器会显示“正在跳转/正在加载”状态；媒体恢复可播放后自动隐藏，长时间缓冲和加载失败会继续给出明确反馈。
- 有录音覆盖且能关联到音频分段的消息整行都可点击，并支持键盘回车或空格跳转到消息对应的墙钟时间；选择消息文字时不会误触跳转，录音缺口内的消息保持不可跳转。
- API 只接受 `segment_000001.m4a` 和 `segment_000001_original.m4a` 两类固定文件名；两种文件都沿用同一密码鉴权和 Range 边界。
- 数据同步只包含 `room_voice_replays/` 发布包中的两种派生 M4A、元数据和同期消息；腾讯云 `live_record/room_voice/` 的原始 FLV、日志和短时流 URL不得同步。
- `manifest.json` 是跨云可见性提交点：同步日志必须先出现 `room_voice_replays payload done`，再出现 `manifest committed` 和 `obsolete payload cleaned`；不得改回对整个目录一次普通 `rsync --delete`。

### 翻牌记录页

入口和文档：

- 页面入口：`/flip-cards`，短入口：`/flip`
- API：`/api/flip-cards/login`、`/status`、`/accounts`、`/data?account_id=...`、`/accounts/{account_id}/flip_data/{kind}/{filename}`、`/account-management/*`（含 `status`、`send-sms`、`security-answer`、`verify-code`、`probe`、`switch`、`personal-accounts`、`start-job`、`latest-job`、`jobs/{id}`）、`/send/account`、`/send/members`、`/send/quote`、`/send`、`/send/history`
- 数据源：`FLIP_CARDS_ACCOUNTS_PATH` 默认 `/home/snh48-fan-hub/flip_data/web/accounts.json`；账号 JSON 位于 `web/accounts/`；`FLIP_CARDS_DATASET_PATH` 保留旧默认账号兼容；`FLIP_CARDS_DATA_DIR` 为媒体根目录。每条媒体的 `official_url`（仅允许 HTTPS 的 `*.48.cn`）优先生效，本地 `audio|video` 文件作为 `fallback_url` 兜底；官方源不可用时前端自动切回本地签名 URL。成员搜索默认读取 fan-hub `room_record/陈嘉仪_161808449/cross_room/metadata/member_catalog.json`、`room_record/all_members/official_member_teams.json` 和 `scripts/live_monitor/members_id.csv`（可分别用 `FLIP_CARDS_MEMBER_CATALOG_PATH`、`FLIP_CARDS_MEMBER_TEAMS_PATH`、`FLIP_CARDS_MEMBERS_CSV_PATH` 覆盖）。
- 账号管理（2026-12-19 调整，与房间信使个人号模式一致）：`flip_data/web/accounts.json` 只由 fan-hub `render_flip_chat.py` 收录 `personal: true` 且不在 `account_pool` 的个人号，池账号条目会被剔除；`/account-management/verify-code` 走桥 `verify-code` 的 `personal_only` 分支（登录成功即标记个人号、不自动加入账号池，池账号登录返回 400），然后自动探测同手机号大小号并优先用 `messenger-switch` 切到小号，再用 `flip-start-job` 启动翻牌刷新任务；`/account-management/probe` 返回当前账号 Token 状态、大号/小号角色和同手机号账号列表，`/account-management/switch` 校验个人号后在大小号间切换并启动刷新任务；`/account-management/personal-accounts` 复用桥 `messenger-account-overview` 按手机号分组列出全部个人号（含尚无翻牌数据的账号，标注是否已进入翻牌清单、大号/小号与登录状态；不返回完整手机号或凭据），`/account-management/start-job` 对未加载的个人号调用 `flip-start-job` 启动刷新，完成后前端自动切到新账号。登录短信由 fan-hub 改走口袋48 `/user/api/v2/sms/send_sms`（整数 `businessCode=1`、`deviceToken=""`，旧 `send2` 已停用并返回“请升级到最新版本”），验证码登录保持 `/user/api/v1/login/app/mobile/code` + `{mobile, code}`（请求头 7.1.48/26102601），发码/验码写入脱敏 `login_audit.jsonl`。翻牌桥命令新增 `flip-start-job`，仍复用同一个 `snh48-privileged-bridge-flip.service`。
- 账号分组展示（2026-12-21）：Flip 与 Messenger 账号弹窗均通过 `messenger-account-overview` 按脱敏手机号分组显示个人号，标明大号/小号与登录正常/已失效；同手机号有有效账号时，失效账号提供“切换并刷新登录”（调用官方切换接口并保存新登录态）；页面只使用“登录状态/已失效/重新登录”等面向用户的文案，不展示 Token 或账号池等内部术语。Flip 表头已去掉旧的原生账号下拉框和独立“账号管理”按钮，统一为一个当前账号卡片按钮（显示头像、昵称、脱敏手机号、角色与登录状态），点击打开“账号切换与登录”面板完成切换/登录；只读节点也保留已有账号切换。
- 发送翻牌（2026-12-19 新增，仅腾讯云）：`/send/account`、`/send/members`、`/send/quote`、`/send/history`（GET）和 `/send`（POST）全部要求现有 `X-Flip-Cards-Password`，POST 另要求同源且 `FLIP_CARDS_ACCOUNT_ADMIN_ENABLED=true`；账号必须是 `flip_data/web/accounts.json` 当前查看个人号清单内的账号（池账号/非个人号被清单与桥双重拒绝），并由本机 `snh48-privileged-bridge-flip.service` 的 `flip-send-account/quote/send/history` 命令处理。Token 只在腾讯云 root 账号库；发送前需输入确认词“确认发送”，桥再次校验底价/余额并写完整审计到 `notifications/flip_web_admin/send_audit/`（root 0700/0600，不同步阿里云）；`operation_id`+桥锁防重复，失败/超时不自动重试，结果未知时提示核对；成功后自动创建现有账号级刷新任务。页面使用 `flip_send` tracker 事件，网页写操作中间件继续记录 `/send` 请求；真实发送由 owner 手动测试，自动测试只使用 mock。
- 鉴权：`FLIP_CARDS_PASSWORD`，默认复用 `OB_PASSWORD`；登录成功后使用仅限 API 路径的 HttpOnly Cookie，也可用 `X-Flip-Cards-Password`
- 产物说明：`/home/snh48-fan-hub/doc/flip_artifacts.md`

维护边界：

- 页面不进入公开导航并设置 `noindex,nofollow`；登录页、应用数据和本地 MP3/MP4 都必须先鉴权。
- 后端只按脱敏清单允许的稳定口袋号读取账号 JSON 和账号子目录媒体；不得把 `flip_data/` 挂到 `/static`。schema v4 逐条包含回复成员身份，语音记录可带转录参考，缺失时隐藏。
- 腾讯云、阿里云使用同一页面和代码。`FLIP_CARDS_ACCOUNT_ADMIN_ENABLED` 默认跟随 `SHARED_STATE_IS_PRIMARY`：腾讯云可在同一弹窗发送短信、验证码登录并启动后台刷新；阿里云弹窗只显示当前节点不开放账号操作，不提供腾讯云跳转。
- 网页账号管理继续受翻牌密码 Cookie 保护，POST 还要求同源；手机号和验证码只经本机 Unix Socket 请求体进入独立的 `snh48-privileged-bridge-flip.service`，手机号只进入 fan-hub 本机短期 `0600` 会话，验证码不落盘，Token 只进入 `config/accounts.json`；登录成功的非个人号由 fan-hub 侧自动幂等追加进 `account_pool` 并写通知中心（2026-10-20 起），入池失败不影响登录。网站服务本身没有 sudo 或 fan-hub 写权限。翻牌桥通过 `/tmp/snh48-fan-hub-flip-web-rate.lock`、`/tmp/snh48-fan-hub-flip-update.lock`、`/tmp/snh48-fan-hub-transcription.lock` 和 `/tmp/snh48-fan-hub-flip-accounts-manifest.lock` 分别共享短信限速、翻牌更新、本地模型转录及账号清单提交互斥；四个文件必须预创建为 `root:root 0600`，服务单元只放行这些文件而不是整个 `/tmp`。PyTorch 的 `TMPDIR` 固定为 `/home/snh48-fan-hub/notifications/flip_web_admin/tmp` 私有目录。翻牌和房间语音转录共用 fan-hub 专用 `/home/snh48-fan-hub/venv-transcription`，不得重新依赖网站虚拟环境。阿里云只同步脱敏 `web/`、账号级音频和视频，不同步 `metadata/`、`transcripts/`、登录会话或任务日志。
- 翻牌应用数据由 fan-hub 的 `scripts/tools/render_flip_chat.py` 生成；本地 Whisper 转录仍在 fan-hub 数据生成阶段完成，网站不对转录正文调用 Codex 或其他外部润色模型。页面采用浅色聊天消息流，引用提问使用灰色摘要，转录参考使用语音条下方的分隔文本区。顶部筛选默认收起且默认选择陈嘉仪，其他回复成员可单独筛选；陈嘉仪头像显示“嘉仪”，其他成员显示完整姓名。账号登录和更新状态入口分离，状态弹窗可收起并恢复；首次只渲染筛选结果中最新 50 条翻牌，向上滚动每次补入 50 条并保持阅读位置，音频使用 `preload=none`，避免 iPhone Safari 登录后同时初始化全部媒体。底部“跳到最新”只滚动当前数据，检测到新版本后显示“有新记录，点击查看最新”，此时才重新加载并跳到底部。问题状态 Tag、双向跳转和 4 秒高对比高亮保持不变。

### 房间信使（个人号发送）

入口和文档：

- 页面入口：`/room/messenger`，短入口：`/room-messenger`
- 专用说明：`doc/codex/room_messenger.md`
- API：`/api/room-messenger/login`、`/logout`、`/verify`、`/account*`、`/catalog`、`/recent`、`/messages`、`/send`、`/jobs*`
- 数据源：fan-hub `room_record/陈嘉仪_161808449/cross_room/metadata/member_catalog.json`（成员/频道目录）；个人号 Token 在 `config/accounts.json`
- 运行状态：`/var/lib/snh48-web/room_messenger/`（绑定、最近频道、每日计数、任务、审计日志；0600/0700）

维护边界：

- 仅腾讯云 `cjy.plus` 启用；`ROOM_MESSENGER_ENABLED` 留空时跟随 `SHARED_STATE_IS_PRIMARY`，阿里云页面壳存在但 API 返回 403。
- 登录个人号必须立即 `personal` 标记、不得入池；如果账号已在池中，登录失败并提示先移出，不静默改池。
- Token 只在 root 账号库；网页进程通过既有 `snh48-privileged-bridge-flip.service` 的 `messenger-status/probe/history/send` 固定命令访问，不新增服务、socket 或可写目录。
- 即时发送要求输入确认词“确认发送”；任务创建要求勾选确认；每日上限、最小间隔和单批上限见环境变量。
- 发送任务由网站进程内守护线程执行并持久化；网站重启时遗留 `sending` 标记为 `unknown` 并暂停，不自动重发。
- 自动测试和 agent 不得向真实频道发送消息；真实发送验收由 owner 手动完成。

### 应援会行程发布台（固定账号/房间）

入口和文档：

- 页面入口：`/yyh/schedule-publish`，短入口：`/yyh/schedule`
- API：`/api/yyh/schedule-publish/login`、`/logout`、`/verify`、`/draft`、`/status`、`/probe`、`/history`、`/own-messages`、`/audit`、`/feedback`、`/send`、`/delete`、`/jobs`、`/jobs/{id}/cancel`、`/media`
- 密码：`SCHEDULE_PUBLISH_PASSWORD`，留空复用 `SCORE_GIFTS_PASSWORD`
- 数据源：`schedule_record/chenjiayi_events.csv`；`assistant_schedule_draft.py` 生成的 `private_handover/移交包/行程组/小助理行程发布稿.json`；房间消息 `room_record/陈嘉仪_161808449/metadata/messages*.jsonl`
- 运行状态：`/var/lib/snh48-web/schedule_publish/`（last_sent、jobs、audit、sent、review、feedback；0600/0700）

维护边界：

- 发送账号固定 `174063630 嘉仪行程小助理`，目标固定陈嘉仪公开房间 `36376935` / server `29298737`；页面和 API 都不接受其他账号或频道。
- 腾讯云走既有 `snh48-privileged-bridge-flip.service` 的 `messenger-status/probe/history/send`；阿里云因 Pocket48 对阿里云出口返回 403，`peer_command("schedule-publish")` 经共享状态 SSH 桥转发腾讯云。
- 阿里云转发要求腾讯云 `/usr/local/sbin/snh48-shared-state-peer-bridge` 和 `authorized_keys` 允许 `schedule-publish`；relay 接受 `status/probe/history/send/delete/feedback`，发送目标仍固定；`feedback` 只追加最多 600 字的 `[SCHEDULE_FEEDBACK]` 行到腾讯云管理员反馈中心。
- 消息框按平台硬上限 1000 字、300 字软提示；草稿徽标只比较最后一次成功发送时间 `last_sent.at` 与 `chenjiayi_events.csv` 最新 `updated_at`（仅文案/排版更新不触发），显示“上次发送后有行程更新/上次发送后暂无行程更新/尚未发送”；发送桥超时/未知结果提示先核对“我发送的消息”，不自动重发。证据区“行程反馈”由 fan-hub 无工具抽取器处理，取消/删除/新增/冲突转人工。审核 prompt 白名单允许行程公告同时宣传应援会官方群号/固定尾注“神秘代码：488132320（招新扩员中）”；其他非官方群号/二维码/广告不豁免。
- 立即发送和定时发送都先弹窗二次确认，服务端仍校验确认词“确认发送”；删除自己消息使用独立确认弹窗。
- 行程发布台小助理账号登录使用 `/social-credentials-admin` 的独立入口（见 `doc/codex/project_profile.md` 的腾讯云社交及口袋凭据网页管理行），不走账号池入口。
- 定时任务由当前节点网站进程守护线程执行，网站重启把遗留 `sending` 标记为 `unknown`，不自动重发；超过 1 小时的错过任务直接失败。定时任务列表按节点本地保存；`last_sent` 由腾讯云 relay 共享，跨节点发送后两端都能看到“已发送当前文案”。
- 页面不提供 Messenger 跳转、账号切换、房间选择或批量发送。
- 2026-12-25 起：`/status` 以只读探测结果 `token_valid`（5 分钟缓存；发送成功/鉴权错误即时刷新）决定“可发送/登录已过期/状态待确认”，失效时禁止发送并提示维护组到社交凭据管理页的“行程发布台小助理账号登录”专用入口重登；鉴权过期返回明确业务错误（400/409）并记录 `account_probe.json`，不再误报 504 结果未知；定时任务遇失效进入 `paused_auth`（确定未发送），重新登录后 24 小时内自动续发。
- 2026-12-25 起：发送前审核只做恶意/不当内容安全审核，输入仅消息文本，不传 `current_draft`/`future_entries`，不判断行程事实、是否与 CSV 一致或是否误导；保留本地重复/刷屏防护和官方群号尾注白名单。

### 计分礼物管理页

入口和文档：

- 页面入口：`/score-gifts`，兼容入口：`/score`
- API：`/api/score-gifts/verify`、`/api/score-gifts/data`、`/api/score-gifts/summary`、`/api/score-gifts/export.xlsx`、`/api/score-gifts/sender-export.xlsx`、`/api/score-gifts/business-review`
- 数据源：`SCORE_GIFTS_DATA_PATH`，默认 `/home/snh48-fan-hub/room_record/陈嘉仪_161808449/score_gifts/score_gifts.json`
- 鉴权：默认复用 `GIFT_REPLIES_PASSWORD`；如需单独密码可设置 `SCORE_GIFTS_PASSWORD`；请求头 `X-Score-Gifts-Password`
- 数据契约：`/home/snh48-fan-hub/doc/score_gift_data_contract.md`

维护边界：

- 页面不进入公开导航，仅 URL 访问并要求密码。
- 后端只读取 `score_gifts.json` 派生小数据，不读取或同步完整 `messages.csv`、语音原文件、图片归档或敏感配置。
- `/api/score-gifts/business-review` 把核实操作交给腾讯云权威节点，在同一文件锁下更新 `score_gifts/` 下的 `live_business_fulfillments.json`，用于人工确认或修正直播计分礼物的业务兑换结果；与 fan-hub 分析器写入共用锁和版本历史。
- 页面默认不自动刷新，顶部提供“刷新”按钮；用户点击后才重新拉取数据。`refresh_interval_seconds` 仅保留在派生数据中供其他消费方参考，不再驱动页面轮询。
- 详情区可导出当前筛选条件下的逐笔明细；“送礼用户分布”可导出包含“送礼用户汇总”和“投分明细”两个工作表的 Excel，逐笔记录按用户汇总顺序分组，并保留送礼时间、房间/直播来源、计分礼物、数量、单个分值和对应分数。
- 阿里云同步脚本按用户要求接收陈嘉仪直播录制之外的房间原始数据和派生数据白名单；`live_record/` 下直播录制和下载回放视频不进入阿里云，`room_record/` 的同步仍排除锁文件、临时文件、敏感派生状态和其他成员目录。

### 房间计分 PK 页

入口和文档：

- 页面入口：`/score-pk`，仅 URL 访问；计分礼物页不再显示 PK 入口
- API：`/api/pk-score/verify`、`/api/pk-score/data`
- 数据源：`/home/snh48-fan-hub/room_record/pk_scores/current.json`
- 鉴权：复用 `SCORE_GIFTS_PASSWORD`，请求头 `X-PK-Score-Password`
- 数据契约：`/home/snh48-fan-hub/doc/pk_score_data_contract.md`

维护边界：

- 页面不进入公开导航并设置 `noindex,nofollow`；显示双方基础分、统计起点后新增分、累计分、当前差值和计分礼物明细。
- 后端只读取 fan-hub 派生的小 JSON，不读取两位成员完整 `messages.csv`，明细不含 sender ID、完整房间正文或本地媒体路径。
- 页面默认不自动刷新，只保留“立即刷新”；勾选“实时更新（5 秒）”后才按 5 秒拉取，默认关闭。密码验证复用计分礼物页的限速和凭据，`refresh_interval_seconds` 不再驱动页面自动刷新。
- PK 事件当前在 `config/pk_score_events.json` 中暂停（`enabled: false`），页面显示最后一次快照；阿里云只有陈嘉仪房间数据，曾雪婷侧为 `source_status=missing`，跨成员 PK 的完整结果需要两位成员数据在同一节点生成。只允许同步 `room_record/pk_scores/` 派生小目录，不得同步曾雪婷完整房间数据。

### 记忆页

入口和文档：

- 页面入口：`/memories`，短入口：`/memory`
- API：`/api/memories/verify`、`/api/memories/data`、`/api/memories/submit`、`/api/memories/manage`、`/api/memories/review`
- 数据源：`MEMORIES_DATA_PATH`，默认 `/home/snh48_web/website/data/memories/memories.json`
- 鉴权：进入公开浏览和提交均使用 `MEMORIES_VIEW_PASSWORD` / `X-Memories-Password`，提交另受 `MEMORIES_SUBMIT_ENABLED`、基础审核和 IP 限速约束；应援会模式使用 `MEMORIES_FANCLUB_PASSWORD` 和 `X-Memories-Fanclub-Password`；本人模式使用 `MEMORIES_IDOL_PASSWORD` 和 `X-Memories-Idol-Password`；`/api/memories/verify` 是公开浏览和提交前的轻量密码验证入口
- 产品说明：`doc/memories.md`

维护边界：

- 页面记录“记忆”，不做粉丝贡献榜或排名。
- 普通 API 不返回平台 ID；后台数据保留平台 ID 用于去重和核对。
- `memories.json` 是运行数据，不由 Git 跟踪；仓库只保留 `website/data/memories/memories.example.json`。
- 初始数据可由 `python3 script/build_memories_seed.py` 从 fan-hub 的礼物回复、直播计分礼物和时光轴行程生成。
- 两个域名都开放通过访问密码的提交；提交只进入基础审核通过或待人工审核状态，确认和隐藏仍由应援会/本人管理模式完成。阿里云把写操作转发给腾讯云统一串行提交，随后接收相同 revision；普通 `core` 拉取明确不包含此文件。种子脚本也通过同一锁内合并入口写入，不能直接覆盖文件。

### 双服务器版本化状态与可靠待处理箱

- 详细契约、环境变量、迁移、历史恢复和巡检命令见 `doc/shared_runtime_state.md`。
- 腾讯云为唯一权威提交节点；阿里云是可接受操作的副本节点。首页背景词、房间忽略状态、计分礼物业务核实和记忆页都采用操作转发，不做对等整文件合并。
- 每次提交产生 gzip 不可变历史快照；复制失败进入 `website/data/shared_state_outbox/`，网站进程内线程自动重试，不新增常驻服务。
- 投诉、QA 邮箱请求和客服聊天消息写入 `website/data/action_inbox/events/` 的不可变事件。客服识别码计算 SHA-256 内部会话编号，并在 `0600` 事件中保存用户自定义识别码供密码保护的 `/ob` 和飞书通知展示；事件通过现有双服务器待处理箱复制。

### 时光轴与分类筛选

直播汇总按 `live_type` 区分视频直播（1）与无画面电台（2）。两者仍在“直播”筛选下；电台显示“收听回放”，回放页以封面展示并同步弹幕。详见 `doc/timeline_badges.md`。

入口和文档：

- 页面入口：`/timeline`
- 源文件：`website/static/js/timeline.js`
- 生产产物：`website/static/js-dist/timeline.js`
- 详细行为文档：`doc/timeline_badges.md`、`doc/admin_guide.md`、`doc/ai_agent_instructions.md`

时光轴将传统的行程与事件拆成独立的“行程”和“事件”筛选；`schedule.csv` 中 `event_type=行程` 归入行程，`里程碑` 和手工历史节点归入事件，`日常` 不再输出到时间轴。所有里程碑统一只显示“里程碑”主标签；“首演”“巡演”“助演”关键词子标签只用于非里程碑条目。微博、抖音、抖音共创和直播仍分别按来源筛选。抖音“相关视频”使用稳定的作品页面 URL，不展示会过期的签名 MP4 URL；社交卡片标题使用来源加正文摘要，过长时截断并追加省略号。

维护边界：

- 地址文本负责展开或隐藏地图选择；点击高德/百度按钮后不要自动隐藏。
- App 调起逻辑已验证可用，不要为了网页兜底问题顺手改动 App scheme。
- 百度 App 和百度网页兜底已验证可用，除非用户明确指出百度回归，否则不要改动。
- 高德桌面网页兜底已验证可用；当前只对手机浏览器网页兜底做终端区分。
- 高德手机网页兜底使用 `https://uri.amap.com/search`，并使用 `src=xinshangzhenzangji`；不要使用工程名、目录名或内部部署名作为公开地图来源参数。
- 高德手机 H5 在香港流量等境外网络下可能受高德侧网络、CDN、定位或地区策略影响，排查时先区分网络问题和代码回归。
- 当前不强制传城市参数；App 搜索城市/排序由地图 App 根据关键词、定位、历史城市和网络环境决定。

## GitHub 同步部署命令

### 多服务器发布顺序

涉及网站页面、API、运行行为或用户可见功能时，默认按下面顺序，不要直接 `deploy all`：

1. 先部署腾讯云，让 `https://cjy.plus` 生效。
2. 在腾讯云执行本次任务相关烟测，并把验证结果和用户需要手动检查的 URL 发给用户。
3. 明确说明“阿里云尚未同步”，等待用户手动验证腾讯云并确认可以继续。
4. 用户确认后，再部署阿里云，并执行阿里云对应烟测。
5. 如果本次还涉及运行数据同步，也在用户确认腾讯云验证通过后再执行或等待阿里云从腾讯云拉取数据。

`deploy all` 只在用户明确要求一次性同步两台服务器，或本次变更确认没有用户可见影响时使用。文档、Codex 规则和部署说明更新通常不需要重启，但仍应按用户要求决定是否同步到远端。

推荐使用多服务器部署工具：

```bash
python3 deploy/deploy.py deploy tencent
python3 deploy/deploy.py deploy aliyun
python3 deploy/deploy.py deploy all
```

仅文档、Codex 规则、部署说明、已构建静态资源等不需要 Python 服务重启的更新：

```bash
python3 deploy/deploy.py deploy tencent --no-restart
python3 deploy/deploy.py deploy aliyun --no-restart
python3 deploy/deploy.py deploy all --no-restart
```

是否重启按本次变更范围判断：

| 变更范围 | 推荐命令 |
|---|---|
| Python 代码、依赖、`.env`、服务入口 | 先 `python3 deploy/deploy.py deploy tencent`，用户确认后 `python3 deploy/deploy.py deploy aliyun` |
| 仅文档、Codex 文件、部署说明 | 通常可用 `--no-restart`；是否同步两台按用户目标决定 |
| 仅静态 JS/CSS 产物、图片、模板 HTML | 先腾讯云 `--no-restart` 并验证目标页面，用户确认后阿里云 `--no-restart` |
| Nginx 配置、证书、CSP | 先腾讯云 `--nginx --no-restart` 且 `nginx -t` 通过，用户确认后阿里云；只 reload Nginx |

腾讯云：

```bash
python3 deploy/deploy.py deploy tencent
```

腾讯云 Nginx 变更：

```bash
python3 deploy/deploy.py deploy tencent --nginx --no-restart
```

阿里云：

```bash
python3 deploy/deploy.py deploy aliyun
```

阿里云 Nginx 变更：

```bash
python3 deploy/deploy.py deploy aliyun --nginx --no-restart
```

## 生产 `.env` 安全基线

真实密码只在服务器 `.env` 中维护，不提交到 Git。

```ini
HOST=127.0.0.1
SECURE_COOKIES=true
USE_OBFUSCATED_JS=true
TRUSTED_PROXY_PEERS=127.0.0.1,::1
OB_PASSWORD=观察页密码；翻牌页未单独设置时复用
OB_GEOIP_DATABASE_PATH=/home/snh48_web/website/data/geoip/dbip-city-lite.mmdb
SHARED_STATE_SYNC_ENABLED=true
SHARED_STATE_NODE_ID=tencent 或 aliyun
SHARED_STATE_IS_PRIMARY=腾讯云 true、阿里云 false
SHARED_STATE_PEER=另一台服务器 SSH 目标
SHARED_STATE_HISTORY_ROOT=/home/snh48_web/website/data/shared_state_history
SHARED_STATE_OUTBOX_ROOT=/home/snh48_web/website/data/shared_state_outbox
ACTION_INBOX_ROOT=/home/snh48_web/website/data/action_inbox
SITE_MAINTENANCE_MODE=false（迁移窗口设为 true 时仅阻断共享状态/可靠待办写入）
SITE_MAINTENANCE_MESSAGE=迁移维护提示语（可选）
SITE_MAINTENANCE_RETRY_AFTER_SECONDS=300
SHARED_STATE_NODE_LABEL=当前节点在 /ob 中的显示名（可选）
SHARED_STATE_NODE_LABELS_JSON=多节点显示名 JSON 覆盖（可选）
FLIP_CARDS_PASSWORD=独立翻牌页密码；留空复用 OB_PASSWORD
FLIP_CARDS_DATASET_PATH=/home/snh48-fan-hub/flip_data/web/flip_cards.json
FLIP_CARDS_ACCOUNTS_PATH=/home/snh48-fan-hub/flip_data/web/accounts.json
FLIP_CARDS_DATA_DIR=/home/snh48-fan-hub/flip_data
ROOM_MESSENGER_PASSWORD=留空复用 ROOM_MESSAGES_PASSWORD（再回退 GIFT_REPLIES_PASSWORD）
ROOM_MESSENGER_ENABLED=腾讯云 true；阿里云 false（留空跟随主节点）
ROOM_MESSENGER_STATE_DIR=/var/lib/snh48-web/room_messenger
ROOM_MESSENGER_CATALOG_PATH=/home/snh48-fan-hub/room_record/陈嘉仪_161808449/cross_room/metadata/member_catalog.json
ROOM_MESSENGER_ROOM_CONFIG_PATH=/home/snh48-fan-hub/config/room_monitor.json
ROOM_MESSENGER_COMMAND=留空回退 FLIP_CARDS_ACCOUNT_ADMIN_COMMAND
ROOM_MESSENGER_DAILY_SEND_CAP=0（0 为不限）
FLIP_CARDS_ACCOUNT_ADMIN_ENABLED=腾讯云 true；阿里云 false（默认跟随 SHARED_STATE_IS_PRIMARY）
GIFT_REPLIES_PASSWORD=独立礼物回复页密码
ROOM_VOICE_REPLAYS_PASSWORD=独立上麦回放密码或留空复用房间消息密码
ROOM_VOICE_REPLAYS_MONITOR_TOKEN=仅被检查目标设置的高熵只读监控 Token
MEMORIES_VIEW_PASSWORD=记忆页访问密码
MEMORIES_FANCLUB_PASSWORD=记忆页应援会模式密码
MEMORIES_IDOL_PASSWORD=记忆页本人模式密码
```

如需新增或修改 `.env` 项，先更新根目录 `.env.example`，再提醒用户同步服务器真实 `.env`。

OB 地区筛选使用每台服务器本地的 DB-IP City Lite MMDB，不属于腾讯云到阿里云的运行数据同步内容。安装、月度更新、文件权限与验收命令见 `doc/ops/geoip_database.md`；数据库缺失时地区筛选会禁用，其他 OB 功能保持可用。

部署前可只检查远端 `.env` 键名，不输出真实值：

```bash
python3 deploy/deploy.py check-env all
python3 deploy/deploy.py deploy all --check-env
```

## 线上烟测命令

腾讯云：

```bash
curl -sS -D - -o /dev/null https://cjy.plus/
curl -sS -D - -o /dev/null https://cjy.plus/timeline
curl -sS -D - -o /dev/null https://cjy.plus/room/gifts
curl -sS -D - -o /dev/null https://cjy.plus/room/gift-senders
curl -sS -D - -o /dev/null https://cjy.plus/score-gifts
curl -sS -D - -o /dev/null https://cjy.plus/score
curl -sS -D - -o /dev/null https://cjy.plus/room-voice-replays
curl -sS -D - -o /dev/null https://cjy.plus/radio
curl -sS -D - -o /dev/null https://cjy.plus/memories
curl -sS -D - -o /dev/null https://cjy.plus/memory
test "$(curl -sS -o /dev/null -w '%{http_code}' https://cjy.plus/qa)" = 503
test "$(curl -sS -o /dev/null -w '%{http_code}' https://cjy.plus/api/qa/status)" = 404
curl -sS -D - -o /dev/null https://cjy.plus/api/timeline/schedule
curl -sS -D - -o /dev/null https://cjy.plus/static/js/main.js
curl -sS -D - -o /dev/null https://cjy.plus/static/js/timeline.js
curl -sS -D - -o /dev/null https://cjy.plus/image-proxy/health
```

阿里云：

```bash
curl -sS -D - -o /dev/null https://cjy.xn--6qq986b3xl/
curl -sS -D - -o /dev/null https://cjy.xn--6qq986b3xl/timeline
curl -sS -D - -o /dev/null https://cjy.xn--6qq986b3xl/room/gifts
curl -sS -D - -o /dev/null https://cjy.xn--6qq986b3xl/room/gift-senders
curl -sS -D - -o /dev/null https://cjy.xn--6qq986b3xl/score-gifts
curl -sS -D - -o /dev/null https://cjy.xn--6qq986b3xl/score
curl -sS -D - -o /dev/null https://cjy.xn--6qq986b3xl/room-voice-replays
curl -sS -D - -o /dev/null https://cjy.xn--6qq986b3xl/radio
curl -sS -D - -o /dev/null https://cjy.xn--6qq986b3xl/memories
curl -sS -D - -o /dev/null https://cjy.xn--6qq986b3xl/memory
curl -sS -D - -o /dev/null https://cjy.xn--6qq986b3xl/api/qa/status
curl -sS -D - -o /dev/null https://cjy.xn--6qq986b3xl/api/timeline/schedule
curl -sS -D - -o /dev/null https://cjy.xn--6qq986b3xl/static/js/main.js
curl -sS -D - -o /dev/null https://cjy.xn--6qq986b3xl/static/js/timeline.js
curl -sS -D - -o /dev/null https://cjy.xn--6qq986b3xl/image-proxy/health
```

安全、Nginx、环境变量或网络边界相关任务按 `doc/security/security_baseline.md` 选择额外验证命令，例如外网端口、代理健康和安全头：

```bash
curl -I --connect-timeout 5 http://124.222.72.203:8000
curl -I --connect-timeout 5 http://8.210.188.184:8000
```

## 远端运行时文件

完整迁移清单见 `doc/runtime_migration.md`；从空白主机开始的安全实施顺序、回滚和验收见 `doc/security/server_hardening_migration_runbook.md`。主机内部可运行只读的 `deploy/verify_server_security_baseline.sh`，云安全组仍需从独立网络验证。

这些文件可能出现在服务器 `git status --short` 中，通常是运行期数据，不要作为代码冲突处理：

- `nohup.out`
- `website/data/room_messages_ignored_batches.json`
- `website/data/scroller_texts.json`
- `website/data/memories/memories.json`
- `website/data/shared_state_history/`
- `website/data/shared_state_outbox/`
- `website/data/action_inbox/`
- `website/data/balance_log.csv`
- `website/data/ip_clients.json`
- `website/data/ip_daily_quota.json`
- `website/data/read_notifications.json`
- `website/static/js/timeline.js.bak`

## 公演互动文本副本（2026-10-08）

用户已确认腾讯云长期保留、阿里云同步及COS备份的实施范围。阿里云原有每分钟主动拉取的core组新增 `/home/snh48-fan-hub/performance_record/陈嘉仪_161808449/`，仅同步 `.json/.jsonl/.csv/.lrc`。数据是该成员参演公演的整场公开互动，包含送给其他参演成员的礼物；公演视频不采集，Token、配置、collector状态、验收诊断和COS暂存不复制。

本次没有网站页面/API变化、不新增公开访问入口、不改变同步方向或cron频率；同步脚本通过GitHub更新，服务器运行数据不进Git。验收检查源/目标成员索引及稳定文本SHA-256，查看 `/var/log/snh48/sync-from-tencent.log`。生产契约位于 fan-hub 的 `doc/pocket48_performance_capture.md`。
