# 共享状态桥 SSH key

本文说明腾讯云与阿里云之间 `shared_runtime_state` 的跨节点 SSH 桥。它不是 GitHub
凭据，也不是云 root 的日常登录 key；只允许固定命令。

## 用途

`website/shared_runtime_state.py` 的 `peer_command` 通过 SSH 调用对端的
`script/shared_state_peer.py`，用于：

- `mutate`：把非权威节点的操作转发到权威节点；
- `install-replica`：权威节点把已提交版本复制到副本节点；
- `inbox-put`：可靠待处理箱事件复制；
- `weidian-admin`：仅腾讯云桥支持，供微店后台/红蓝台账操作。

## Key 位置

| 节点 | 私钥 | 对端授权 |
|---|---|---|
| 腾讯云 | `/var/lib/snh48-web/.ssh/id_ed25519`（`snh48-web` 用户，`0600`） | 阿里云 root `authorized_keys` 中 `snh48-web@cjy-tencent` |
| 阿里云 | `/var/lib/snh48-web/.ssh/id_ed25519`（`snh48-web` 用户，`0600`） | 腾讯云 root `authorized_keys` 中 `snh48-web@cjy-aliyun` |

两把 key 不是同一把；公钥注释分别为 `snh48-web@cjy-tencent` 和
`snh48-web@cjy-aliyun`。

## 强制命令

腾讯云 root `authorized_keys`：

```text
restrict,command="/usr/local/sbin/snh48-shared-state-peer-bridge mutate inbox-put weidian-admin" ssh-ed25519 ... snh48-web@cjy-aliyun
```

阿里云 root `authorized_keys`（2026-11-29 收紧）：

```text
restrict,command="/usr/local/sbin/snh48-shared-state-peer-bridge mutate install-replica inbox-put" ssh-ed25519 ... snh48-web@cjy-tencent
```

`/usr/local/sbin/snh48-shared-state-peer-bridge` 只接受白名单中的
`SSH_ORIGINAL_COMMAND`，并且只把匹配的命令传给 `script/shared_state_peer.py`。
它不是 root shell；任意其他命令都会被拒绝。

## 修改与验证

修改 `authorized_keys` 的 `command=`、bridge 脚本或 `shared_state_peer.py` 时：

1. 同时检查腾讯云和阿里云的 bridge 允许命令；
2. 实测允许命令能执行（空 payload 返回 JSON 错误也算通过）；
3. 实测任意命令（例如 `echo SHOULD_NOT_RUN`）被拒绝；
4. 检查 `website/shared_runtime_state.py` 的 `peer_command` 仍使用默认
   `/var/lib/snh48-web/.ssh/id_ed25519`，不要改成 root key 或 GitHub key；
5. 更新本文件、fan-hub 的凭据索引和设备 Profile。

## 相关文档

- `doc/shared_runtime_state.md`：共享状态一致性模型；
- `doc/security/security_baseline.md`：SSH 强认证和运行隔离；
- fan-hub `doc/codex/credentials_index.md`：项目凭据入口；
- `host-operations-standards/docs/credential-management.md`：凭据分层方法。
