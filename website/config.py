"""
Website configuration.
Reads from environment variables with sensible defaults for local development.
"""
from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path

# ── Project Paths ──────────────────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent.parent  # snh48_web/
WEBSITE_DIR = PROJECT_ROOT / "website"
STATIC_DIR = WEBSITE_DIR / "static"
TEMPLATES_DIR = WEBSITE_DIR / "templates"

# ── Load .env file if present (must be before any os.getenv call) ──────────
# .env 已被 .gitignore 排除，密码写在里面不会进 Git 历史
_env_file = PROJECT_ROOT / ".env"
if _env_file.exists():
    try:
        with open(_env_file) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key = key.strip()
                val = val.strip().strip("\"'")
                # 去掉行内 # 注释（避免 "10           # 注释" 导致 int() 解析失败）
                if "#" in val:
                    val = val.partition("#")[0].strip()
                # 环境变量优先，.env 里的值仅当未设置环境变量时生效
                if key not in os.environ:
                    os.environ[key] = val
    except PermissionError:
        # Production systemd injects the protected .env via EnvironmentFile;
        # the unprivileged worker must not read the file directly.
        pass

# ── Transcript Knowledge Base ──────────────────────────────────────────────
# Disabled nodes do not import the QA engine, inspect the knowledge-base
# directory, expose QA APIs, or start warmup work.
QA_ENABLED = os.getenv("QA_ENABLED", "true").lower() in ("1", "true", "yes")
# 数据文件/目录默认放在 transcript_analyze/ 下（与 run_kb_qa.py 同目录）
RECORDS_PATH = os.getenv("RECORDS_PATH", str(PROJECT_ROOT / "transcript_analyze" / "download_records.json"))
SUBTITLE_ROOT = os.getenv("SUBTITLE_ROOT", str(PROJECT_ROOT / "transcript_analyze" / "firered_output_batch"))
# 知识库目录：优先取环境变量，否则自动检测（兼容 transcript_analyze 下或项目根目录）
_default_kb_dir = str(PROJECT_ROOT / "transcript_analyze" / "video_knowledge_db")
_fallback_kb_dir = str(PROJECT_ROOT / "video_knowledge_db")
if not Path(_default_kb_dir).exists() and Path(_fallback_kb_dir).exists():
    _default_kb_dir = _fallback_kb_dir
KB_DIR = os.getenv("KB_DIR", _default_kb_dir)

# ── LLM / AI ───────────────────────────────────────────────────────────────
LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-v4-flash")
LLM_API_BASE = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
LLM_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
# OpenCode Go primary for website LLM calls; official DeepSeek remains fallback.
OPENCODE_GO_API_KEY = os.getenv("OPENCODE_GO_API_KEY", "")
OPENCODE_GO_BASE_URL = os.getenv(
    "OPENCODE_GO_BASE_URL", "https://opencode.ai/inference/go/openai/v1"
)
OPENCODE_GO_MODEL = os.getenv("OPENCODE_GO_MODEL", "deepseek-v4.1-flash")
OPENCODE_GO_SESSION = os.getenv(
    "OPENCODE_GO_SESSION", "ses_snh48_website"
)
OPENCODE_GO_USER_AGENT = os.getenv(
    "OPENCODE_GO_USER_AGENT", "snh48-website/1.0"
)
WEBSITE_LLM_USAGE_DIR = os.getenv(
    "WEBSITE_LLM_USAGE_DIR", str(WEBSITE_DIR / "data" / "llm_usage")
)
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "shibing624/text2vec-base-chinese")

# ── Security ────────────────────────────────────────────────────────────────
# AI 问答功能必须设置密码才能使用（环境变量 SITE_PASSWORD）
# 留空则 AI 问答功能将被禁用
#
# 推荐做法：在项目根目录创建 .env 文件（会被 .gitignore 排除，不会进 Git）：
#   SITE_PASSWORD=xxxxxxxxx
#   同时可在 .env 中设置 DEEPSEEK_API_KEY 等其他敏感变量
SITE_PASSWORD = os.getenv("SITE_PASSWORD", "")

# 背景词管理密码（独立于 AI 问答密码，环境变量 SCROLLER_PASSWORD）
# 留空则背景词管理功能将被禁用
SCROLLER_PASSWORD = os.getenv("SCROLLER_PASSWORD", "")
SCROLLER_TEXTS_PATH = os.getenv(
    "SCROLLER_TEXTS_PATH",
    str(PROJECT_ROOT / "website" / "data" / "scroller_texts.json"),
)

# Node-local drain switch used during a public-site migration. Read-only
# pages and queries remain available; business writes are rejected explicitly
# by the affected endpoints.
SITE_MAINTENANCE_MODE = os.getenv("SITE_MAINTENANCE_MODE", "false").lower() in (
    "1",
    "true",
    "yes",
)
SITE_MAINTENANCE_MESSAGE = os.getenv(
    "SITE_MAINTENANCE_MESSAGE",
    "本站正在进行迁移维护，暂时不接受提交或管理操作，请稍后再试。",
).strip() or "本站正在进行迁移维护，暂时不接受提交或管理操作，请稍后再试。"
SITE_MAINTENANCE_RETRY_AFTER_SECONDS = max(
    1, int(os.getenv("SITE_MAINTENANCE_RETRY_AFTER_SECONDS", "300"))
)

# 观察页管理密码（独立密码，环境变量 OB_PASSWORD）
# 观察页用于管理员查看估算访客、设备与访问时 IP（按浏览器档案分组）
# 留空则观察页功能将被禁用
OB_PASSWORD = os.getenv("OB_PASSWORD", "")
OB_GEOIP_DATABASE_PATH = os.getenv(
    "OB_GEOIP_DATABASE_PATH",
    str(PROJECT_ROOT / "website" / "data" / "geoip" / "dbip-city-lite.mmdb"),
)

# 翻牌记录页密码。默认复用 OB_PASSWORD；如需单独管理可设置 FLIP_CARDS_PASSWORD。
# 翻牌记录和媒体都只能通过鉴权 API 读取，不做静态目录挂载。
FLIP_CARDS_PASSWORD = os.getenv("FLIP_CARDS_PASSWORD") or OB_PASSWORD

# 隐藏社交凭据管理页密码。迁移期留空时复用 OB_PASSWORD；生产可设置独立密码。
SOCIAL_CREDENTIALS_ADMIN_PASSWORD = os.getenv("SOCIAL_CREDENTIALS_ADMIN_PASSWORD") or OB_PASSWORD

# 礼物回复页管理密码（独立密码，环境变量 GIFT_REPLIES_PASSWORD）
# 留空则礼物回复页 API 将被禁用
GIFT_REPLIES_PASSWORD = os.getenv("GIFT_REPLIES_PASSWORD", "")

# ── Rate Limiting (防滥用配置) ──────────────────────────────────────────────
# 所有值均可通过 .env 文件或环境变量覆盖

# 每个 IP 在时间窗口内最多允许多少次 QA 提问（默认：每 60 秒最多 5 次）
QA_RATE_LIMIT_PER_WINDOW = int(os.getenv("QA_RATE_LIMIT_PER_WINDOW", "5"))
QA_RATE_LIMIT_WINDOW_SECONDS = int(os.getenv("QA_RATE_LIMIT_WINDOW_SECONDS", "60"))

# 每个用户在两次提问之间必须等待的最小间隔（秒）（默认：30 秒）
QA_USER_COOLDOWN_SECONDS = int(os.getenv("QA_USER_COOLDOWN_SECONDS", "30"))

# 每个用户每日最大提问次数（默认：50 次/天）
QA_DAILY_QUOTA_PER_USER = int(os.getenv("QA_DAILY_QUOTA_PER_USER", "50"))

# CHANGED: 每个 IP 每天最多提问次数（持久化，重启不丢失）
QA_DAILY_IP_QUOTA = int(os.getenv("QA_DAILY_IP_QUOTA", "5"))

# 每个用户最多同时处理的任务数（默认：2 个）
QA_MAX_CONCURRENT_PER_USER = int(os.getenv("QA_MAX_CONCURRENT_PER_USER", "2"))

# 密码验证限制：每个 IP 在时间窗口内最多尝试次数（防暴力破解）（默认：每 300 秒最多 10 次）
PASSWORD_RATE_LIMIT_PER_WINDOW = int(os.getenv("PASSWORD_RATE_LIMIT_PER_WINDOW", "10"))
PASSWORD_RATE_LIMIT_WINDOW_SECONDS = int(os.getenv("PASSWORD_RATE_LIMIT_WINDOW_SECONDS", "300"))

# ── QA 前端配置（通过 /api/qa/config 暴露给前端，不硬编码在 JS 中）─────────
# Nginx proxy 超时时间（秒），前端轮询超过此时间后显示超时提示
QA_TIMEOUT_SECONDS = int(os.getenv("QA_TIMEOUT_SECONDS", "300"))
# 前端轮询间隔（毫秒）
QA_POLL_INTERVAL_MS = int(os.getenv("QA_POLL_INTERVAL_MS", "3000"))
# 超时预警时间（秒），超过此时间前端显示警告
QA_WARN_SECONDS = int(os.getenv("QA_WARN_SECONDS", "240"))
# 是否在启用 QA 的节点启动时后台预热知识库。
QA_WARMUP_ON_STARTUP = os.getenv("QA_WARMUP_ON_STARTUP", "true").lower() in ("1", "true", "yes")
# 知识库后台加载最长等待时间；超时后对外报告可重试的失败状态，避免永久 loading。
QA_ENGINE_LOAD_TIMEOUT_SECONDS = int(os.getenv("QA_ENGINE_LOAD_TIMEOUT_SECONDS", "300"))

# ── 通用公开端点限速（防滥用）────────────────────────────────────────────────
# Scroller 登录限速（防暴力破解）
SCROLLER_LOGIN_MAX_PER_WINDOW = int(os.getenv("SCROLLER_LOGIN_MAX_PER_WINDOW", "10"))
SCROLLER_LOGIN_WINDOW_SECONDS = int(os.getenv("SCROLLER_LOGIN_WINDOW_SECONDS", "300"))

# 邮箱提交限速（防垃圾邮箱提交）
EMAIL_SUBMIT_MAX_PER_WINDOW = int(os.getenv("EMAIL_SUBMIT_MAX_PER_WINDOW", "5"))
EMAIL_SUBMIT_WINDOW_SECONDS = int(os.getenv("EMAIL_SUBMIT_WINDOW_SECONDS", "300"))

# 行为追踪事件限速（防伪造事件洪水）
TRACK_EVENT_MAX_PER_WINDOW = int(os.getenv("TRACK_EVENT_MAX_PER_WINDOW", "30"))
TRACK_EVENT_WINDOW_SECONDS = int(os.getenv("TRACK_EVENT_WINDOW_SECONDS", "60"))

# 投诉提交限速（防恶意刷投诉）
COMPLAINT_MAX_PER_WINDOW = int(os.getenv("COMPLAINT_MAX_PER_WINDOW", "3"))
COMPLAINT_WINDOW_SECONDS = int(os.getenv("COMPLAINT_WINDOW_SECONDS", "600"))
COMPLAINT_CAPTCHA_TTL_SECONDS = int(os.getenv("COMPLAINT_CAPTCHA_TTL_SECONDS", "600"))

# 客服聊天限速（按 IP，避免公开聊天接口被刷屏）
FEEDBACK_CHAT_MAX_PER_WINDOW = int(os.getenv("FEEDBACK_CHAT_MAX_PER_WINDOW", "30"))
FEEDBACK_CHAT_WINDOW_SECONDS = int(os.getenv("FEEDBACK_CHAT_WINDOW_SECONDS", "600"))
# 客服历史轮询单独限速；只读历史允许页面保持短轮询，发送接口仍使用上面的严格限额。
FEEDBACK_CHAT_HISTORY_MAX_PER_WINDOW = int(os.getenv("FEEDBACK_CHAT_HISTORY_MAX_PER_WINDOW", "600"))
FEEDBACK_CHAT_HISTORY_WINDOW_SECONDS = int(os.getenv("FEEDBACK_CHAT_HISTORY_WINDOW_SECONDS", "600"))

# 余额状态接口缓存和限速（避免公开状态页触发外部 API 请求洪水）
BALANCE_CACHE_SECONDS = int(os.getenv("BALANCE_CACHE_SECONDS", "300"))
BALANCE_MAX_PER_WINDOW = int(os.getenv("BALANCE_MAX_PER_WINDOW", "10"))
BALANCE_WINDOW_SECONDS = int(os.getenv("BALANCE_WINDOW_SECONDS", "60"))

# OB 观察页密码错误尝试限速
OB_LOGIN_MAX_PER_WINDOW = int(os.getenv("OB_LOGIN_MAX_PER_WINDOW", "10"))
OB_LOGIN_WINDOW_SECONDS = int(os.getenv("OB_LOGIN_WINDOW_SECONDS", "300"))

# 翻牌记录页密码错误尝试限速（与观察页分开，互不挤占）
FLIP_LOGIN_MAX_PER_WINDOW = int(os.getenv("FLIP_LOGIN_MAX_PER_WINDOW", "10"))
FLIP_LOGIN_WINDOW_SECONDS = int(os.getenv("FLIP_LOGIN_WINDOW_SECONDS", "300"))

# 翻牌发送 API 限速（每个 IP；金额与重复保护在特权桥与确认流程中）
FLIP_SEND_MAX_PER_WINDOW = int(os.getenv("FLIP_SEND_MAX_PER_WINDOW", "20"))
FLIP_SEND_WINDOW_SECONDS = int(os.getenv("FLIP_SEND_WINDOW_SECONDS", "300"))

# 密码页 Cookie 统一有效期（默认 60 分钟）。签名密钥只在进程内存中，重启即失效。
PASSWORD_SESSION_MAX_AGE_SECONDS = int(os.getenv("PASSWORD_SESSION_MAX_AGE_SECONDS", "3600"))

# 各密码组独立的失败尝试限速默认值（每个页面/密码组各用一份预算）
PASSWORD_LOGIN_MAX_PER_WINDOW = int(os.getenv("PASSWORD_LOGIN_MAX_PER_WINDOW", "10"))
PASSWORD_LOGIN_WINDOW_SECONDS = int(os.getenv("PASSWORD_LOGIN_WINDOW_SECONDS", "300"))

# 生产环境默认只通过 HTTPS 发送管理 Cookie；本地 HTTP 调试可设为 false
SECURE_COOKIES = os.getenv("SECURE_COOKIES", "true").lower() not in ("0", "false", "no")

# 可信反向代理来源。默认只信任本机 Nginx；Docker/多层反代需显式添加真实代理 IP/CIDR。
TRUSTED_PROXY_PEERS = tuple(
    item.strip()
    for item in os.getenv("TRUSTED_PROXY_PEERS", "127.0.0.1,::1").split(",")
    if item.strip()
)

TRUSTED_HOSTS = tuple(
    item.strip()
    for item in os.getenv(
        "TRUSTED_HOSTS",
        "cjy.plus,www.cjy.plus,cjy.xn--6qq986b3xl,www.cjy.xn--6qq986b3xl,"
        "localhost,127.0.0.1,[::1]",
    ).split(",")
    if item.strip()
)

ENABLE_API_DOCS = os.getenv("ENABLE_API_DOCS", "false").lower() in ("1", "true", "yes")

# ── Live Record (统一直播索引与录制目录) ────────────────────────────────
LIVE_RECORD_ROOT = os.getenv(
    "LIVE_RECORD_ROOT",
    str(PROJECT_ROOT.parent / "snh48-fan-hub" / "live_record"),
)
# Deprecated compatibility setting for deployment overrides and older tests.
# Production reads the unified live_record tree by default.
LIVE_PUSH_REPLAY_ROOT = os.getenv("LIVE_PUSH_REPLAY_ROOT", LIVE_RECORD_ROOT)

# ── Gift Replies (口袋房间礼物回复状态) ─────────────────────────────────────
# 由 snh48-fan-hub/scripts/live_monitor/gift_reply_exporter.py 生成
GIFT_REPLIES_DIR = os.getenv(
    "GIFT_REPLIES_DIR",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "陈嘉仪_161808449"
        / "gift_replies"
    ),
)

# ── Room Messages (口袋房间完整消息记录) ────────────────────────────────────
# 默认复用礼物回复页密码；如需单独管理可设置 ROOM_MESSAGES_PASSWORD。
ROOM_MESSAGES_PASSWORD = os.getenv("ROOM_MESSAGES_PASSWORD", GIFT_REPLIES_PASSWORD)
ROOM_MESSAGES_CSV_PATH = os.getenv(
    "ROOM_MESSAGES_CSV_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "陈嘉仪_161808449"
        / "messages.csv"
    ),
)
ROOM_MESSAGES_SHARDS_DIR = os.getenv(
    "ROOM_MESSAGES_SHARDS_DIR",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "陈嘉仪_161808449"
        / "messages_shards"
    ),
)
# 房间消息 jsonl 事实表目录（主文件 messages.jsonl + 月封存文件 messages_YYYY-MM.jsonl）。
# 2026-10 起为首选数据源；分片/CSV 仅为过渡回退。
ROOM_MESSAGES_METADATA_DIR = os.getenv(
    "ROOM_MESSAGES_METADATA_DIR",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "陈嘉仪_161808449"
        / "metadata"
    ),
)
# jsonl 事实表随实时推送逐条变化，全量重建约数秒；两次重建的最小间隔。
ROOM_MESSAGES_REBUILD_MIN_INTERVAL_SECONDS = int(
    os.getenv("ROOM_MESSAGES_REBUILD_MIN_INTERVAL_SECONDS", "20")
)
ROOM_AUDIO_TRANSCRIPTS_PATH = os.getenv(
    "ROOM_AUDIO_TRANSCRIPTS_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "陈嘉仪_161808449"
        / "audio_transcripts"
        / "room_audio_transcripts.jsonl"
    ),
)
ROOM_MESSAGES_IGNORE_PATH = os.getenv(
    "ROOM_MESSAGES_IGNORE_PATH",
    str(PROJECT_ROOT / "website" / "data" / "room_messages_ignored_batches.json"),
)
# Legacy direct-sync values are read only as rollout defaults for the shared
# runtime-state transport. The room endpoint no longer contains Git sync or
# whole-file peer overwrite code.
ROOM_MESSAGES_IGNORE_DIRECT_SYNC = os.getenv("ROOM_MESSAGES_IGNORE_DIRECT_SYNC", "false").lower() not in (
    "0",
    "false",
    "no",
)
ROOM_MESSAGES_IGNORE_DIRECT_PEER = os.getenv("ROOM_MESSAGES_IGNORE_DIRECT_PEER", "")
ROOM_MESSAGES_IGNORE_DIRECT_CONNECT_TIMEOUT_SECONDS = int(
    os.getenv("ROOM_MESSAGES_IGNORE_DIRECT_CONNECT_TIMEOUT_SECONDS", "3")
)
ROOM_MESSAGES_IGNORE_DIRECT_TIMEOUT_SECONDS = int(os.getenv("ROOM_MESSAGES_IGNORE_DIRECT_TIMEOUT_SECONDS", "10"))
ROOM_MESSAGES_REFRESH_INTERVAL_SECONDS = int(os.getenv("ROOM_MESSAGES_REFRESH_INTERVAL_SECONDS", "60"))

# ── Room Voice Replays (成员房间上麦录音与同期消息) ───────────────────────
# 默认复用房间消息页密码；音频只能通过鉴权 API 读取，不做静态目录挂载。
ROOM_VOICE_REPLAYS_PASSWORD = os.getenv("ROOM_VOICE_REPLAYS_PASSWORD") or ROOM_MESSAGES_PASSWORD
# 跨云健康检查使用独立只读 Token，不复用或改变浏览器登录密码。
ROOM_VOICE_REPLAYS_MONITOR_TOKEN = os.getenv("ROOM_VOICE_REPLAYS_MONITOR_TOKEN", "")
ROOM_VOICE_REPLAYS_DIR = os.getenv("ROOM_VOICE_REPLAYS_DIR") or str(
    PROJECT_ROOT.parent
    / "snh48-fan-hub"
    / "room_record"
    / "陈嘉仪_161808449"
    / "room_voice_replays"
)

# ── Room Messenger (个人号房间消息发送页) ────────────────────────────────
# 仅腾讯云私密站启用；个人号 Token 只保存在 fan-hub 账号库并标记 personal，
# 网页进程通过本机特权桥读写，不直接接触 Token。
# 房间信使复用房间消息页密码；不要为该页单独发明密码。
# 环境变量留空时跟随 ROOM_MESSAGES_PASSWORD（再回退 GIFT_REPLIES_PASSWORD）。
ROOM_MESSENGER_STATE_DIR = os.getenv(
    "ROOM_MESSENGER_STATE_DIR", "/var/lib/snh48-web/room_messenger"
)
ROOM_MESSENGER_CATALOG_PATH = os.getenv(
    "ROOM_MESSENGER_CATALOG_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "陈嘉仪_161808449"
        / "cross_room"
        / "metadata"
        / "member_catalog.json"
    ),
)
ROOM_MESSENGER_ROOM_CONFIG_PATH = os.getenv(
    "ROOM_MESSENGER_ROOM_CONFIG_PATH",
    str(PROJECT_ROOT.parent / "snh48-fan-hub" / "config" / "room_monitor.json"),
)
ROOM_MESSENGER_BRIDGE_PYTHON = os.getenv("ROOM_MESSENGER_BRIDGE_PYTHON") or str(
    PROJECT_ROOT.parent / "snh48-fan-hub" / "venv" / "bin" / "python3"
)
ROOM_MESSENGER_BRIDGE_SCRIPT = os.getenv("ROOM_MESSENGER_BRIDGE_SCRIPT") or str(
    PROJECT_ROOT.parent / "snh48-fan-hub" / "scripts" / "web" / "flip_account_admin.py"
)
ROOM_MESSENGER_MIN_INTERVAL_SECONDS = int(
    os.getenv("ROOM_MESSENGER_MIN_INTERVAL_SECONDS", "1")
)
ROOM_MESSENGER_DEFAULT_INTERVAL_SECONDS = int(
    os.getenv("ROOM_MESSENGER_DEFAULT_INTERVAL_SECONDS", "60")
)
# 0 表示不额外限制浮动；实际浮动仍由“间隔 - 最小间隔”约束。
ROOM_MESSENGER_MAX_JITTER_SECONDS = int(
    os.getenv("ROOM_MESSENGER_MAX_JITTER_SECONDS", "0")
)
# 0 表示不设业务批量上限（代码保留技术请求上限）。
ROOM_MESSENGER_MAX_BATCH_MESSAGES = int(
    os.getenv("ROOM_MESSENGER_MAX_BATCH_MESSAGES", "0")
)
# 0 表示不设每日发送上限。
ROOM_MESSENGER_DAILY_SEND_CAP = int(
    os.getenv("ROOM_MESSENGER_DAILY_SEND_CAP", "0")
)
ROOM_MESSENGER_CHUNK_SECONDS = int(
    os.getenv("ROOM_MESSENGER_CHUNK_SECONDS", "300")
)
ROOM_MESSENGER_HISTORY_POLL_SECONDS = int(
    os.getenv("ROOM_MESSENGER_HISTORY_POLL_SECONDS", "20")
)

# ── Flip Cards (口袋48翻牌记录应用数据与本地媒体) ───────────────────────
FLIP_CARDS_DATA_DIR = os.getenv("FLIP_CARDS_DATA_DIR") or str(
    PROJECT_ROOT.parent / "snh48-fan-hub" / "flip_data"
)
FLIP_CARDS_DATASET_PATH = os.getenv("FLIP_CARDS_DATASET_PATH") or str(
    PROJECT_ROOT.parent / "snh48-fan-hub" / "flip_data" / "web" / "flip_cards.json"
)
FLIP_CARDS_ACCOUNTS_PATH = os.getenv("FLIP_CARDS_ACCOUNTS_PATH") or str(
    PROJECT_ROOT.parent / "snh48-fan-hub" / "flip_data" / "web" / "accounts.json"
)
FLIP_CARDS_ACCOUNT_ADMIN_PYTHON = os.getenv("FLIP_CARDS_ACCOUNT_ADMIN_PYTHON") or str(
    PROJECT_ROOT.parent / "snh48-fan-hub" / "venv" / "bin" / "python3"
)
FLIP_CARDS_ACCOUNT_ADMIN_SCRIPT = os.getenv("FLIP_CARDS_ACCOUNT_ADMIN_SCRIPT") or str(
    PROJECT_ROOT.parent / "snh48-fan-hub" / "scripts" / "web" / "flip_account_admin.py"
)
FLIP_CARDS_MEMBER_CATALOG_PATH = os.getenv("FLIP_CARDS_MEMBER_CATALOG_PATH") or str(
    PROJECT_ROOT.parent
    / "snh48-fan-hub"
    / "room_record"
    / "陈嘉仪_161808449"
    / "cross_room"
    / "metadata"
    / "member_catalog.json"
)
FLIP_CARDS_MEMBER_TEAMS_PATH = os.getenv("FLIP_CARDS_MEMBER_TEAMS_PATH") or str(
    PROJECT_ROOT.parent
    / "snh48-fan-hub"
    / "room_record"
    / "all_members"
    / "official_member_teams.json"
)
FLIP_CARDS_MEMBERS_CSV_PATH = os.getenv("FLIP_CARDS_MEMBERS_CSV_PATH") or str(
    PROJECT_ROOT.parent
    / "snh48-fan-hub"
    / "scripts"
    / "live_monitor"
    / "members_id.csv"
)
SOCIAL_CREDENTIALS_ADMIN_PYTHON = os.getenv("SOCIAL_CREDENTIALS_ADMIN_PYTHON") or str(
    PROJECT_ROOT.parent / "snh48-fan-hub" / "venv" / "bin" / "python3"
)
SOCIAL_CREDENTIALS_ADMIN_SCRIPT = os.getenv("SOCIAL_CREDENTIALS_ADMIN_SCRIPT") or str(
    PROJECT_ROOT.parent / "snh48-fan-hub" / "scripts" / "web" / "social_credentials_admin.py"
)
SOCIAL_CREDENTIALS_ADMIN_COMMAND = tuple(
    shlex.split(os.getenv("SOCIAL_CREDENTIALS_ADMIN_COMMAND", ""))
)
FLIP_CARDS_ACCOUNT_ADMIN_COMMAND = tuple(
    shlex.split(os.getenv("FLIP_CARDS_ACCOUNT_ADMIN_COMMAND", ""))
)
ROOM_MESSENGER_COMMAND = tuple(
    shlex.split(
        os.getenv("ROOM_MESSENGER_COMMAND")
        or os.getenv("FLIP_CARDS_ACCOUNT_ADMIN_COMMAND", "")
    )
)

# ── Score Gifts (计分礼物统计页) ─────────────────────────────────────
# 默认复用礼物回复页密码；如需单独管理可设置 SCORE_GIFTS_PASSWORD。
SCORE_GIFTS_PASSWORD = os.getenv("SCORE_GIFTS_PASSWORD", GIFT_REPLIES_PASSWORD)
# 口袋48榜单页（/pocket48-ranks）：默认复用 score 页密码。
POCKET48_RANKS_PASSWORD = (
    os.getenv("POCKET48_RANKS_PASSWORD") or SCORE_GIFTS_PASSWORD
)
POCKET48_RANKS_DIR = Path(
    os.getenv(
        "POCKET48_RANKS_DIR",
        str(PROJECT_ROOT.parent / "snh48-fan-hub" / "pocket48_ranks"),
    )
)
POCKET48_RANKS_MEMBERS_PATH = os.getenv(
    "POCKET48_RANKS_MEMBERS_PATH",
    str(POCKET48_RANKS_DIR / "members" / "current.json"),
)
POCKET48_RANKS_MEMBERS_WEEKLY_DIR = os.getenv(
    "POCKET48_RANKS_MEMBERS_WEEKLY_DIR",
    str(POCKET48_RANKS_DIR / "members" / "weekly"),
)
POCKET48_RANKS_MVP_PATH = os.getenv(
    "POCKET48_RANKS_MVP_PATH",
    str(POCKET48_RANKS_DIR / "mvp_monthly" / "board.json"),
)
POCKET48_RANKS_OFFICIAL_WEEKLY_PATH = os.getenv(
    "POCKET48_RANKS_OFFICIAL_WEEKLY_PATH",
    str(POCKET48_RANKS_DIR / "official_weekly" / "board.json"),
)
# 年度关系报告查询页（/annual-report）：隐藏密码页，默认复用 room 页密码。
ANNUAL_REPORT_PASSWORD = os.getenv("ANNUAL_REPORT_PASSWORD") or ROOM_MESSAGES_PASSWORD
ANNUAL_REPORT_QUERY_MAX_PER_WINDOW = int(
    os.getenv("ANNUAL_REPORT_QUERY_MAX_PER_WINDOW", "20")
)
ANNUAL_REPORT_QUERY_WINDOW_SECONDS = int(
    os.getenv("ANNUAL_REPORT_QUERY_WINDOW_SECONDS", "60")
)
ANNUAL_REPORT_USER_SUGGEST_MAX_PER_WINDOW = int(
    os.getenv("ANNUAL_REPORT_USER_SUGGEST_MAX_PER_WINDOW", "120")
)
ANNUAL_REPORT_USER_SUGGEST_WINDOW_SECONDS = int(
    os.getenv("ANNUAL_REPORT_USER_SUGGEST_WINDOW_SECONDS", "60")
)
ANNUAL_REPORT_CACHE_SECONDS = int(os.getenv("ANNUAL_REPORT_CACHE_SECONDS", "300"))
ANNUAL_REPORT_STARS_CACHE_SECONDS = int(
    os.getenv("ANNUAL_REPORT_STARS_CACHE_SECONDS", "3600")
)
ANNUAL_REPORT_SHARES_PATH = os.getenv(
    "ANNUAL_REPORT_SHARES_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "all_members"
        / "annual_report_shares.json"
    ),
)
ROOM_MESSENGER_PASSWORD = os.getenv("ROOM_MESSENGER_PASSWORD") or ROOM_MESSAGES_PASSWORD
SCORE_GIFTS_DATA_PATH = os.getenv(
    "SCORE_GIFTS_DATA_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "陈嘉仪_161808449"
        / "score_gifts"
        / "score_gifts.json"
    ),
)
SCORE_GIFTS_WINTER_DATA_PATH = os.getenv(
    "SCORE_GIFTS_WINTER_DATA_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "陈嘉仪_161808449"
        / "score_gifts"
        / "score_gifts_winter.json"
    ),
)
SCORE_ALL_MEMBERS_DATA_PATH = os.getenv(
    "SCORE_ALL_MEMBERS_DATA_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "all_members"
        / "score_board.json"
    ),
)
ALL_MEMBERS_CHICKEN_BOARD_PATH = os.getenv(
    "ALL_MEMBERS_CHICKEN_BOARD_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "all_members"
        / "chicken_board.json"
    ),
)
SCORE_YUEYAOQU_DATA_PATH = os.getenv(
    "SCORE_YUEYAOQU_DATA_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "all_members"
        / "score_yueyaoqu.json"
    ),
)

# ── 应援会行程发布台（/yyh/schedule-publish） ─────────────────────────
# 默认复用 score 页密码；两个生产节点都启用，但阿里云的实际发送经腾讯云
# 共享状态桥转发（阿里云直连口袋48接口会返回 HTTP 403）。
SCHEDULE_PUBLISH_PASSWORD = (
    os.getenv("SCHEDULE_PUBLISH_PASSWORD") or SCORE_GIFTS_PASSWORD
)
_schedule_publish_enabled = os.getenv("SCHEDULE_PUBLISH_ENABLED", "").strip().lower()
SCHEDULE_PUBLISH_ENABLED = (
    bool(SCHEDULE_PUBLISH_PASSWORD)
    and _schedule_publish_enabled not in ("0", "false", "no")
)
SCHEDULE_PUBLISH_STATE_DIR = os.getenv(
    "SCHEDULE_PUBLISH_STATE_DIR", "/var/lib/snh48-web/schedule_publish"
)
SCHEDULE_PUBLISH_DRAFT_JSON_PATH = os.getenv(
    "SCHEDULE_PUBLISH_DRAFT_JSON_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "private_handover"
        / "移交包"
        / "行程组"
        / "小助理行程发布稿.json"
    ),
)
SCHEDULE_PUBLISH_DRAFT_STATE_PATH = os.getenv(
    "SCHEDULE_PUBLISH_DRAFT_STATE_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "notifications"
        / "assistant_schedule_draft_state.json"
    ),
)
SCHEDULE_PUBLISH_EVENTS_CSV_PATH = os.getenv(
    "SCHEDULE_PUBLISH_EVENTS_CSV_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "schedule_record"
        / "chenjiayi_events.csv"
    ),
)
SCHEDULE_PUBLISH_ROOM_METADATA_DIR = os.getenv(
    "SCHEDULE_PUBLISH_ROOM_METADATA_DIR",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "陈嘉仪_161808449"
        / "metadata"
    ),
)
SCHEDULE_PUBLISH_ROOM_MEDIA_ROOT = os.getenv(
    "SCHEDULE_PUBLISH_ROOM_MEDIA_ROOT",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "陈嘉仪_161808449"
    ),
)
SCHEDULE_PUBLISH_HISTORY_LIMIT = int(
    os.getenv("SCHEDULE_PUBLISH_HISTORY_LIMIT", "12")
)
SCHEDULE_PUBLISH_SCHEDULER_ENABLED = os.getenv(
    "SCHEDULE_PUBLISH_SCHEDULER_ENABLED", "true"
).lower() not in ("0", "false", "no")
# 发送/创建定时任务前的 LLM 审核。失败关闭；使用站点现有 LLM 配置。
SCHEDULE_PUBLISH_REVIEW_ENABLED = os.getenv(
    "SCHEDULE_PUBLISH_REVIEW_ENABLED", "true"
).lower() not in ("0", "false", "no")
SCHEDULE_PUBLISH_REVIEW_MODEL = os.getenv("SCHEDULE_PUBLISH_REVIEW_MODEL", LLM_MODEL)
SCHEDULE_PUBLISH_REVIEW_TIMEOUT_SECONDS = int(
    os.getenv("SCHEDULE_PUBLISH_REVIEW_TIMEOUT_SECONDS", "30")
)
# 行程发布台“行程反馈”入口。只追加带标记的表格行；由 fan-hub 的无工具抽取器处理。
SCHEDULE_PUBLISH_FEEDBACK_FILE = os.getenv(
    "SCHEDULE_PUBLISH_FEEDBACK_FILE",
    str(PROJECT_ROOT.parent / "snh48-fan-hub" / "notifications" / "admin_feedback_center.md"),
)
SCHEDULE_PUBLISH_FEEDBACK_MAX_CHARS = int(
    os.getenv("SCHEDULE_PUBLISH_FEEDBACK_MAX_CHARS", "600")
)

# ── Business Tasks (应援会业务管理页) ────────────────────────────────
# 默认复用礼物回复页密码；如需单独管理可设置 BUSINESS_ADMIN_PASSWORD。
BUSINESS_ADMIN_PASSWORD = os.getenv("BUSINESS_ADMIN_PASSWORD", GIFT_REPLIES_PASSWORD)
# 业务数据含暗账粉丝名单，腾讯云权威，经 shared_runtime_state 复制到阿里云。
BUSINESS_DATA_PATH = os.getenv(
    "BUSINESS_DATA_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "private_handover"
        / "web_state"
        / "business_tasks.json"
    ),
)

# ── Red-Blue Ledger 2026 (红蓝计分台账) ──────────────────────────────
# 页面含暗票昵称/微店买家昵称，必须密码保护；默认复用业务管理密码。
REDBLUE_LEDGER_PASSWORD = os.getenv("REDBLUE_LEDGER_PASSWORD", BUSINESS_ADMIN_PASSWORD)
REDBLUE_LEDGER_DATA_PATH = os.getenv(
    "REDBLUE_LEDGER_DATA_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "private_handover"
        / "web_state"
        / "redblue_ledger_2026.json"
    ),
)
REDBLUE_FINANCE_PATH = os.getenv(
    "REDBLUE_FINANCE_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "private_handover"
        / "web_state"
        / "redblue_finance_2026.json"
    ),
)
REDBLUE_SUPPLY_COST_PATH = os.getenv(
    "REDBLUE_SUPPLY_COST_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "private_handover"
        / "web_state"
        / "redblue_supply_cost_2026.json"
    ),
)
REDBLUE_SCORE_DATA_PATH = os.getenv(
    "REDBLUE_SCORE_DATA_PATH",
    SCORE_GIFTS_WINTER_DATA_PATH,
)
# 红蓝歌会鸡腿计分礼物：11/11–11/15 上线的特定鸡腿礼物仍带计分属性。
# 精确礼物名用逗号分隔放在 REDBLUE_CHICKEN_GIFT_NAMES；
# 判据：unit_score>0 是计分礼物；礼物目录 melee/money>0 是鸡腿礼物。
# 计分卡和鸡腿礼物在 11/11–15 可以共存，不按发送时间判断。
REDBLUE_CHICKEN_GIFT_NAMES = os.getenv("REDBLUE_CHICKEN_GIFT_NAMES", "琴音生花")
REDBLUE_CHICKEN_GIFT_IDS = os.getenv("REDBLUE_CHICKEN_GIFT_IDS", "")
REDBLUE_CHICKEN_GIFT_KEYWORDS = os.getenv("REDBLUE_CHICKEN_GIFT_KEYWORDS", "鸡腿")
# 红蓝鸡腿计分礼物：官方礼物名可能不含“鸡腿”，按“口袋48鸡腿价格 > 0 且有计分属性”兜底识别。
REDBLUE_GIFT_AUTHORITY_PATH = os.getenv(
    "REDBLUE_GIFT_AUTHORITY_PATH",
    str(PROJECT_ROOT.parent / "snh48-fan-hub" / "room_record" / "all_members" / "score_gift_authority.json"),
)
REDBLUE_WEIDIAN_ITEM_ID = os.getenv("REDBLUE_WEIDIAN_ITEM_ID", "7879362063")
REDBLUE_WEIDIAN_ITEM_IDS = [
    value.strip()
    for value in os.getenv(
        "REDBLUE_WEIDIAN_ITEM_IDS",
        f"{REDBLUE_WEIDIAN_ITEM_ID},7889970560,7898427979,7919515796",
    ).split(",")
    if value.strip()
]
# 微店计分商品默认计分方式：弦月回响是计分卡，其余计分商品默认鸡腿。
REDBLUE_WEIDIAN_CARD_ITEM_IDS = os.getenv(
    "REDBLUE_WEIDIAN_CARD_ITEM_IDS",
    "7898427979,7919515796",
)
REDBLUE_WEIDIAN_CARD_ITEM_KEYWORDS = os.getenv(
    "REDBLUE_WEIDIAN_CARD_ITEM_KEYWORDS",
    "弦月回响",
)
REDBLUE_WEIDIAN_UNIT_PRICE = float(os.getenv("REDBLUE_WEIDIAN_UNIT_PRICE", "26.25"))
REDBLUE_WEIDIAN_ORDERS_PATH = os.getenv(
    "REDBLUE_WEIDIAN_ORDERS_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "private_handover"
        / "web_state"
        / "redblue_weidian_orders_2026.json"
    ),
)
REDBLUE_IDENTITY_INDEX_PATH = os.getenv(
    "REDBLUE_IDENTITY_INDEX_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "all_members"
        / "fan_identity_index.json"
    ),
)
REDBLUE_IDENTITY_WEB_PATH = os.getenv(
    "REDBLUE_IDENTITY_WEB_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "all_members"
        / "fan_identity_web.json"
    ),
)
REDBLUE_IDENTITY_FALLBACK_PATHS = {
    "sender_identity_map": str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "陈嘉仪_161808449"
        / "score_gifts"
        / "sender_identity_map.json"
    ),
    "sender_profiles": str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "room_record"
        / "陈嘉仪_161808449"
        / "metadata"
        / "sender_profiles_state.json"
    ),
    "fan_name_map": str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "private_handover"
        / "web_state"
        / "fan_name_map.json"
    ),
}
# 台账遇到身份索引里没有的口袋48 ID 时写入重建请求；腾讯云
# fan-identity-rebuild-worker.timer 每分钟检查并立即触发全量索引重建，
# 不必等整点定时任务。done/ 下的标记保留一段时间，避免同一错误 ID
# （例如手工填错）反复触发重建。
REDBLUE_IDENTITY_REBUILD_QUEUE_DIR = os.getenv(
    "REDBLUE_IDENTITY_REBUILD_QUEUE_DIR",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "private_handover"
        / "web_state"
        / "fan_identity_rebuild_jobs"
    ),
)
REDBLUE_IDENTITY_REBUILD_ENABLED = os.getenv(
    "REDBLUE_IDENTITY_REBUILD_ENABLED", "true"
).lower() in ("1", "true", "yes")
REDBLUE_IDENTITY_REBUILD_SUPPRESS_SECONDS = int(
    os.getenv("REDBLUE_IDENTITY_REBUILD_SUPPRESS_SECONDS", "86400")
)
REDBLUE_AI_QUEUE_DIR = os.getenv(
    "REDBLUE_AI_QUEUE_DIR",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "private_handover"
        / "web_state"
        / "redblue_ai_jobs"
    ),
)
REDBLUE_WEIDIAN_QUEUE_DIR = os.getenv(
    "REDBLUE_WEIDIAN_QUEUE_DIR",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "private_handover"
        / "web_state"
        / "redblue_weidian_jobs"
    ),
)
REDBLUE_WEIDIAN_SYNC_STATE_PATH = os.getenv(
    "REDBLUE_WEIDIAN_SYNC_STATE_PATH",
    str(
        PROJECT_ROOT.parent
        / "snh48-fan-hub"
        / "private_handover"
        / "web_state"
        / "redblue_weidian_sync_state.json"
    ),
)
REDBLUE_WEIDIAN_AUTO_SYNC_ENABLED = os.getenv(
    "REDBLUE_WEIDIAN_AUTO_SYNC_ENABLED", "true"
).lower() in ("1", "true", "yes", "on")
REDBLUE_WEIDIAN_AUTO_SYNC_INTERVAL_SECONDS = int(
    os.getenv("REDBLUE_WEIDIAN_AUTO_SYNC_INTERVAL_SECONDS", "600")
)
REDBLUE_WEIDIAN_AUTO_SYNC_RETRY_SECONDS = int(
    os.getenv("REDBLUE_WEIDIAN_AUTO_SYNC_RETRY_SECONDS", "300")
)
REDBLUE_WEIDIAN_SYNC_JOB_TIMEOUT_SECONDS = int(
    os.getenv("REDBLUE_WEIDIAN_SYNC_JOB_TIMEOUT_SECONDS", "180")
)
REDBLUE_AI_PROMPT_PATH = os.getenv(
    "REDBLUE_AI_PROMPT_PATH",
    str(PROJECT_ROOT.parent / "snh48-fan-hub" / "doc" / "redblue_ai_prompt.md"),
)
REDBLUE_AI_MAX_ENTRIES = int(os.getenv("REDBLUE_AI_MAX_ENTRIES", "50"))
REDBLUE_IMAGE_EXPORT_MAX_ROWS = int(os.getenv("REDBLUE_IMAGE_EXPORT_MAX_ROWS", "500"))

# ── Fan Counts (粉丝数记录页) ────────────────────────────────────────
# 公开只读数据，由 fan-hub fan_count_collector.py 定时采集，允许同步阿里云。
FAN_COUNTS_DATA_PATH = os.getenv(
    "FAN_COUNTS_DATA_PATH",
    str(PROJECT_ROOT.parent / "snh48-fan-hub" / "social_record" / "fan_counts"),
)

# ── Room Score PK (房间计分 PK) ──────────────────────────────────────
# 复用计分礼物页密码，只读取 fan-hub 生成的派生小 JSON。
PK_SCORE_PASSWORD = SCORE_GIFTS_PASSWORD
PK_SCORE_DATA_PATH = str(
    PROJECT_ROOT.parent / "snh48-fan-hub" / "room_record" / "pk_scores" / "current.json"
)

# ── Memories (粉丝与陈嘉仪的互动记忆) ─────────────────────────────────
# 页面访问/提交密码；留空则记忆页 API 禁用，避免未设置密码时误公开。
MEMORIES_VIEW_PASSWORD = os.getenv("MEMORIES_VIEW_PASSWORD", "")
# 应援会模式密码：可查看待审内容、通过/拒绝审核、标记应援会确认。
MEMORIES_FANCLUB_PASSWORD = os.getenv("MEMORIES_FANCLUB_PASSWORD", "")
# 本人模式密码：可查看已公开待确认记忆并标记本人确认。
MEMORIES_IDOL_PASSWORD = os.getenv("MEMORIES_IDOL_PASSWORD", "")
MEMORIES_DATA_PATH = os.getenv(
    "MEMORIES_DATA_PATH",
    str(PROJECT_ROOT / "website" / "data" / "memories" / "memories.json"),
)
MEMORIES_START_DATE = os.getenv("MEMORIES_START_DATE", "2025-09-01")
MEMORIES_SUBMIT_ENABLED = os.getenv("MEMORIES_SUBMIT_ENABLED", "true").lower() not in (
    "0",
    "false",
    "no",
)
MEMORIES_SUBMIT_MAX_PER_WINDOW = int(os.getenv("MEMORIES_SUBMIT_MAX_PER_WINDOW", "5"))
MEMORIES_SUBMIT_WINDOW_SECONDS = int(os.getenv("MEMORIES_SUBMIT_WINDOW_SECONDS", "600"))

# ── Versioned runtime state shared by Tencent and Aliyun ───────────────
# Existing ROOM_MESSAGES_IGNORE_DIRECT_* values are accepted as migration
# defaults so rollout does not require exposing or replacing SSH credentials.
_shared_state_domain = os.getenv("SITE_DOMAIN", "")
_shared_state_default_node = (
    "aliyun" if ("xn--" in _shared_state_domain or "我爱你" in _shared_state_domain) else "tencent"
)
SHARED_STATE_NODE_ID = os.getenv("SHARED_STATE_NODE_ID", _shared_state_default_node).strip().lower()
SHARED_STATE_IS_PRIMARY = os.getenv(
    "SHARED_STATE_IS_PRIMARY",
    "true" if SHARED_STATE_NODE_ID == "tencent" else "false",
).lower() not in ("0", "false", "no")
_flip_cards_account_admin_enabled = os.getenv("FLIP_CARDS_ACCOUNT_ADMIN_ENABLED", "").strip().lower()
FLIP_CARDS_ACCOUNT_ADMIN_ENABLED = (
    SHARED_STATE_IS_PRIMARY
    if not _flip_cards_account_admin_enabled
    else _flip_cards_account_admin_enabled not in ("0", "false", "no")
)
_room_messenger_enabled = os.getenv("ROOM_MESSENGER_ENABLED", "").strip().lower()
ROOM_MESSENGER_ENABLED = (
    False
    if _room_messenger_enabled in ("0", "false", "no")
    else bool(ROOM_MESSENGER_PASSWORD)
    and (
        SHARED_STATE_IS_PRIMARY
        if not _room_messenger_enabled
        else _room_messenger_enabled in ("1", "true", "yes")
    )
)
_social_credentials_admin_enabled = os.getenv("SOCIAL_CREDENTIALS_ADMIN_ENABLED", "").strip().lower()
SOCIAL_CREDENTIALS_ADMIN_ENABLED = (
    SHARED_STATE_IS_PRIMARY and bool(SOCIAL_CREDENTIALS_ADMIN_PASSWORD)
    if not _social_credentials_admin_enabled
    else SHARED_STATE_IS_PRIMARY
    and _social_credentials_admin_enabled not in ("0", "false", "no")
    and bool(SOCIAL_CREDENTIALS_ADMIN_PASSWORD)
)
SHARED_STATE_SYNC_ENABLED = os.getenv(
    "SHARED_STATE_SYNC_ENABLED",
    "true" if ROOM_MESSAGES_IGNORE_DIRECT_SYNC else "false",
).lower() not in ("0", "false", "no")
SHARED_STATE_PEER = os.getenv("SHARED_STATE_PEER", ROOM_MESSAGES_IGNORE_DIRECT_PEER).strip()
SHARED_STATE_CONNECT_TIMEOUT_SECONDS = int(
    os.getenv("SHARED_STATE_CONNECT_TIMEOUT_SECONDS", str(ROOM_MESSAGES_IGNORE_DIRECT_CONNECT_TIMEOUT_SECONDS))
)
SHARED_STATE_TIMEOUT_SECONDS = int(
    os.getenv("SHARED_STATE_TIMEOUT_SECONDS", str(max(ROOM_MESSAGES_IGNORE_DIRECT_TIMEOUT_SECONDS, 20)))
)
SHARED_STATE_RETRY_INTERVAL_SECONDS = int(os.getenv("SHARED_STATE_RETRY_INTERVAL_SECONDS", "60"))
SHARED_STATE_REMOTE_ROOT = os.getenv("SHARED_STATE_REMOTE_ROOT", "/home/snh48_web")
SHARED_STATE_REMOTE_PYTHON = os.getenv(
    "SHARED_STATE_REMOTE_PYTHON", "/home/snh48_web/venv/bin/python"
)
SHARED_STATE_HISTORY_ROOT = os.getenv(
    "SHARED_STATE_HISTORY_ROOT",
    str(PROJECT_ROOT / "website" / "data" / "shared_state_history"),
)
SHARED_STATE_OUTBOX_ROOT = os.getenv(
    "SHARED_STATE_OUTBOX_ROOT",
    str(PROJECT_ROOT / "website" / "data" / "shared_state_outbox"),
)
ACTION_INBOX_ROOT = os.getenv(
    "ACTION_INBOX_ROOT",
    str(PROJECT_ROOT / "website" / "data" / "action_inbox"),
)
_default_shared_state_node_labels = {
    "tencent": "腾讯云 cjy.plus",
    "aliyun": "阿里云 cjy.我爱你",
}
_shared_state_node_labels_json = os.getenv("SHARED_STATE_NODE_LABELS_JSON", "").strip()
if _shared_state_node_labels_json:
    try:
        _configured_labels = json.loads(_shared_state_node_labels_json)
        if isinstance(_configured_labels, dict):
            for _key, _value in _configured_labels.items():
                if isinstance(_key, str) and isinstance(_value, str) and _key and _value.strip():
                    _default_shared_state_node_labels[_key.strip().lower()] = _value.strip()
    except (TypeError, ValueError):
        # A malformed optional label map must not prevent the site from booting.
        pass
SHARED_STATE_NODE_LABEL = os.getenv("SHARED_STATE_NODE_LABEL", "").strip()
if SHARED_STATE_NODE_LABEL:
    _default_shared_state_node_labels[SHARED_STATE_NODE_ID] = SHARED_STATE_NODE_LABEL
SHARED_STATE_NODE_LABELS = _default_shared_state_node_labels

# 远程弹幕兜底读取。默认只硬拦截危险地址，域名白名单先用于灰度观察；
# 确认历史弹幕源都覆盖后再开启 DANMU_REMOTE_ENFORCE_HOST_ALLOWLIST=true。
DANMU_REMOTE_TIMEOUT_SECONDS = int(os.getenv("DANMU_REMOTE_TIMEOUT_SECONDS", "15"))
DANMU_REMOTE_MAX_BYTES = int(os.getenv("DANMU_REMOTE_MAX_BYTES", str(20 * 1024 * 1024)))
DANMU_REMOTE_ALLOWED_HOSTS = tuple(
    item.strip().lower()
    for item in os.getenv("DANMU_REMOTE_ALLOWED_HOSTS", "").split(",")
    if item.strip()
)
DANMU_REMOTE_ENFORCE_HOST_ALLOWLIST = os.getenv(
    "DANMU_REMOTE_ENFORCE_HOST_ALLOWLIST", "false"
).lower() in ("1", "true", "yes")
DANMU_REMOTE_CACHE_DIR = os.getenv("DANMU_REMOTE_CACHE_DIR", "")

# ── Event/Schedule CSV (事件/行程，由 fan-hub Codex 流程维护) ──────────────
# 主文件：/home/snh48-fan-hub/schedule_record/chenjiayi_events.csv
EVENTS_CSV_PATH = os.getenv(
    "EVENTS_CSV_PATH",
    str(PROJECT_ROOT.parent / "snh48-fan-hub" / "schedule_record" / "chenjiayi_events.csv"),
)
# 兼容副本：/home/snh48-fan-hub/schedule_record/schedule.csv
SCHEDULE_CSV_PATH = os.getenv(
    "SCHEDULE_CSV_PATH",
    str(PROJECT_ROOT.parent / "snh48-fan-hub" / "schedule_record" / "schedule.csv"),
)
# 里程碑文件：/home/snh48-fan-hub/schedule_record/chenjiayi_milestones.csv
# 与主文件列结构相同，由 fan-hub 拆分维护；不存在时跳过。
MILESTONES_CSV_PATH = os.getenv(
    "MILESTONES_CSV_PATH",
    str(PROJECT_ROOT.parent / "snh48-fan-hub" / "schedule_record" / "chenjiayi_milestones.csv"),
)

# fan-hub 生成的轻量社交时间轴数据；不读取微博/抖音原始 CSV，也不在网站侧采集。
SOCIAL_TIMELINE_PATH = os.getenv(
    "SOCIAL_TIMELINE_PATH",
    str(PROJECT_ROOT.parent / "snh48-fan-hub" / "social_record" / "timeline" / "chenjiayi_social_timeline.json"),
)

# ── 出道整百天庆祝 ────────────────────────────────────────────────────────
# 第 300 天是整百天计算基准；此后每隔指定天数自动生成永久飘屏和时光轴事件。
DEBUT_300_DATE = os.getenv("DEBUT_300_DATE", "2026-07-31").strip() or "2026-07-31"
DEBUT_300_TEST_DATE = os.getenv("DEBUT_300_TEST_DATE", "").strip()
DEBUT_MILESTONE_INTERVAL_DAYS = max(1, int(os.getenv("DEBUT_MILESTONE_INTERVAL_DAYS", "100")))
# 7 表示里程碑当天至第 7 天（含）显示动画，共 8 个自然日。
DEBUT_CELEBRATION_DAYS_AFTER = max(0, int(os.getenv("DEBUT_CELEBRATION_DAYS_AFTER", "7")))

# ── JS Obfuscation ──────────────────────────────────────────────────────────
# 设置为 "true" 时使用混淆后的 JS（static/js-dist/），否则使用源文件（static/js/）
USE_OBFUSCATED_JS = os.getenv("USE_OBFUSCATED_JS", "").lower() in ("1", "true", "yes")
JS_DIST_DIR = STATIC_DIR / "js-dist" if USE_OBFUSCATED_JS else STATIC_DIR / "js"

# ── Server ─────────────────────────────────────────────────────────────────
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8000"))
SITE_DOMAIN = os.getenv("SITE_DOMAIN", "")

# ── Website Metadata ───────────────────────────────────────────────────────
SITE_TITLE = os.getenv("SITE_TITLE", "心上珍藏集")
SITE_DESCRIPTION = os.getenv(
    "SITE_DESCRIPTION",
    "记录 SNH48陈嘉仪 的公开信息，提供基于 LLM 的 AI 问答",
)

# ── ICP 备案号（可选）────────────────────────────────────────────────────────
# 备案完成后在此填写，会在页面底部显示备案号并链接到工信部
# 可通过 .env 文件或环境变量设置
SITE_ICP = os.getenv("SITE_ICP", "")

# 公安联网备案号（可选，备案审核通过后填写）
SITE_POLICE_ICP = os.getenv("SITE_POLICE_ICP", "")

# 从公安备案号中提取 code（用于链接到公安部查询页面）
# 例如 "京公网安备11010602202601号" → "11010602202601"
SITE_POLICE_ICP_CODE = os.getenv("SITE_POLICE_ICP_CODE", "")
if not SITE_POLICE_ICP_CODE and SITE_POLICE_ICP:
    # 自动提取：去掉"京公网安备"前缀和"号"后缀
    import re
    match = re.search(r"(\d+)", SITE_POLICE_ICP)
    if match:
        SITE_POLICE_ICP_CODE = match.group(1)

REDBLUE_SCORING_EVIDENCE_DIR = os.getenv(
    "REDBLUE_SCORING_EVIDENCE_DIR",
    str(PROJECT_ROOT.parent / "snh48-fan-hub" / "private_handover" / "web_state" / "redblue_scoring_evidence"),
)
