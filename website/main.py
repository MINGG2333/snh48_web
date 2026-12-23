#!/usr/bin/env python3
"""
SNH48 演艺信息站 - FastAPI Application
"""
from __future__ import annotations

import json
import os
import random
import sys
import time
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from website import audit_log
from website import config as cfg
from website import live_covers
from website import media_fallback
from website.debut_milestones import build_homepage_context
from website.json_gzip import JsonGZipMiddleware

app = FastAPI(
    title=cfg.SITE_TITLE,
    description=cfg.SITE_DESCRIPTION,
    version="0.1.0",
    docs_url="/docs" if cfg.ENABLE_API_DOCS else None,
    redoc_url="/redoc" if cfg.ENABLE_API_DOCS else None,
    openapi_url="/openapi.json" if cfg.ENABLE_API_DOCS else None,
)
app.add_middleware(JsonGZipMiddleware)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(cfg.TRUSTED_HOSTS))

# ── Static Files ───────────────────────────────────────────────────────────
# Mount JS/CSS separately first (may be obfuscated/minified in production)
# More-specific mounts must come BEFORE the general /static mount
if cfg.USE_OBFUSCATED_JS:
    _js_dir = cfg.STATIC_DIR / "js-dist"
    if _js_dir.exists():
        app.mount("/static/js", StaticFiles(directory=str(_js_dir)), name="static_js")
    _css_dir = cfg.STATIC_DIR / "css-dist"
    if _css_dir.exists():
        app.mount("/static/css", StaticFiles(directory=str(_css_dir)), name="static_css")
app.mount("/static", StaticFiles(directory=str(cfg.STATIC_DIR)), name="static")

# ── Live Covers (official CDN first; local NAS fallback restored on demand) ─
# Pages use the official CDN first; a missing local fallback queues a restore
# request for the desktop/NAS worker instead of permanently storing media here.
@app.get("/live-covers/{filename}")
def live_cover_file(filename: str):
    if Path(filename).name != filename or filename in {".", ".."}:
        raise HTTPException(status_code=404, detail="封面不存在")
    for _p in live_covers.cover_dirs():
        candidate = _p / filename
        try:
            if candidate.is_file():
                return FileResponse(candidate)
        except OSError:
            continue
    media_fallback.request_media_restore(
        kind="room_live_covers",
        filename=filename,
        target_path=f"room_record/陈嘉仪_161808449/live_covers/{filename}",
    )
    raise HTTPException(status_code=404, detail="封面不存在")



# ── Templates ──────────────────────────────────────────────────────────────
class _CompatibleTemplates(Jinja2Templates):
    """Keep the repository's legacy ``(name, context)`` calls working."""

    def TemplateResponse(self, name_or_request, context_or_name=None, context=None, **kwargs):
        if isinstance(name_or_request, str):
            template_name = name_or_request
            template_context = context_or_name or {}
            request = template_context.get("request")
            return super().TemplateResponse(
                request, template_name, template_context, **kwargs
            )
        return super().TemplateResponse(
            name_or_request, context_or_name, context, **kwargs
        )


templates = _CompatibleTemplates(directory=str(cfg.TEMPLATES_DIR))


# ── Cache Busting Helper ──────────────────────────────────────────────────
def static_version(filename: str) -> str:
    """Return version string based on file modification time for cache busting."""
    filepath = cfg.STATIC_DIR / filename.lstrip("/")
    if filepath.exists():
        return str(int(os.path.getmtime(filepath)))
    return "1"


def _room_messenger_inline_css() -> str:
    """Inline minified page CSS so iPhone Safari never depends on local CSS links."""
    for path in (
        cfg.STATIC_DIR / "css-dist" / "room_messenger.css",
        cfg.STATIC_DIR / "css" / "room_messenger.css",
    ):
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            continue
    return ""


def _yyh_schedule_publish_inline_css() -> str:
    """Inline room-messenger base CSS plus the schedule page CSS."""
    parts: list[str] = []
    for name in ("room_messenger.css", "yyh_schedule_publish.css"):
        for path in (
            cfg.STATIC_DIR / "css-dist" / name,
            cfg.STATIC_DIR / "css" / name,
        ):
            try:
                parts.append(path.read_text(encoding="utf-8"))
                break
            except OSError:
                continue
    return "\n".join(parts)


# ── Favicon (random rotation) ──────────────────────────────────────────────

FAVICON_DIR = cfg.STATIC_DIR / "images" / "favicons"


@app.get("/favicon.ico")
async def favicon():
    """Randomly pick one favicon from the favicons directory each request."""
    if not FAVICON_DIR.is_dir():
        return HTMLResponse(status_code=204)
    icons = sorted(FAVICON_DIR.glob("favicon*.png"))
    if not icons:
        return HTMLResponse(status_code=204)
    chosen = random.choice(icons)
    return FileResponse(
        chosen,
        media_type="image/png",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


# ── Simple CAPTCHA helper for complaint form ────────────────────────────────


def _generate_captcha() -> tuple[str, str]:
    """Generate a simple arithmetic CAPTCHA question and answer."""
    a = random.randint(1, 20)
    b = random.randint(1, 9)
    op = random.choice(["+", "-"])
    if op == "-" and a < b:
        a, b = b, a
    if op == "+":
        answer = str(a + b)
    else:
        answer = str(a - b)
    question = f"{a} {op} {b} = ?"
    return question, answer


# ── Frontend Page Routes ───────────────────────────────────────────────────


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """Landing page with fullscreen background and floating/sliding text."""
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_description": cfg.SITE_DESCRIPTION,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "debut_300": build_homepage_context(),
            "static_version": static_version,
        },
    )


_AUDIO_PLAYER_ALLOWED_HOSTS = (
    "mp4-new1.48.cn", "source.48.cn", "source3.48.cn",
    "kd48-nosdn.yunxinsvr.com", "nim.nosdn.127.net",
)


@app.get("/audio-player", response_class=HTMLResponse)
async def audio_player(request: Request, url: str = ""):
    """口袋语音在线播放页（QQ/飞书等外链点开时避免浏览器直接弹下载）。"""
    from urllib.parse import urlparse

    audio_url = ""
    try:
        parsed = urlparse(url)
        if parsed.scheme == "https" and parsed.hostname in _AUDIO_PLAYER_ALLOWED_HOSTS:
            audio_url = url
    except ValueError:
        audio_url = ""
    return templates.TemplateResponse(
        "audio_player.html",
        {"request": request, "site_title": cfg.SITE_TITLE, "audio_url": audio_url},
    )


@app.get("/gift-effect", response_class=HTMLResponse)
async def gift_effect_player(request: Request, zip: str = "", name: str = ""):
    """礼物全屏动效在线播放页（QQ/飞书等外链点开时避免浏览器直接下载 zip）。"""
    from urllib.parse import urlparse

    zip_url = ""
    try:
        parsed = urlparse(zip)
        if parsed.scheme == "https" and parsed.hostname in _AUDIO_PLAYER_ALLOWED_HOSTS:
            zip_url = zip
    except ValueError:
        zip_url = ""
    gift_name = " ".join(str(name or "").split())[:30]
    return templates.TemplateResponse(
        "gift_effect.html",
        {"request": request, "site_title": cfg.SITE_TITLE, "zip_url": zip_url, "gift_name": gift_name},
    )


@app.get("/about", response_class=HTMLResponse)
async def about(request: Request):
    """About page."""
    return templates.TemplateResponse(
        "about.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


@app.get("/qa", response_class=HTMLResponse)
async def qa_page(request: Request):
    """AI Q&A page."""
    return templates.TemplateResponse(
        "qa.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_description": cfg.SITE_DESCRIPTION,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "site_domain": cfg.SITE_DOMAIN,
            "static_version": static_version,
            "qa_enabled": cfg.QA_ENABLED,
            # QA config injected server-side as JSON (not in static JS)
            "qa_config_json": json.dumps({
                "timeout_seconds": cfg.QA_TIMEOUT_SECONDS,
                "poll_interval_ms": cfg.QA_POLL_INTERVAL_MS,
                "warn_seconds": cfg.QA_WARN_SECONDS,
                "max_question_length": 20,
            }),
        },
        status_code=200 if cfg.QA_ENABLED else 503,
    )


@app.get("/timeline", response_class=HTMLResponse)
async def timeline_page(request: Request):
    """Timeline page showing Chen Jiayi's journey."""
    return templates.TemplateResponse(
        "timeline.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


@app.get("/big-screen-map", response_class=HTMLResponse)
async def big_screen_map_page(request: Request):
    """上海/全国商场大屏点位地图页面。"""
    return templates.TemplateResponse(
        "big_screen_map.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_description": "上海 Modern Sky Lab 周边商场大屏点位地图",
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


@app.get("/api/replay/{live_id}/transcript.json")
async def replay_transcript(live_id: str):
    """返回该场逐句转录（segments），供电台页 KTV 面板使用。"""
    import glob

    if not live_id.isdigit():
        raise HTTPException(status_code=404, detail="invalid live id")
    root = Path(cfg.PROJECT_ROOT).parent / "snh48-fan-hub" / "live_archive"
    matches = glob.glob(str(root / "*" / "archive" / "sessions" / f"*_{live_id}" / "transcripts" / "segments.jsonl"))
    if not matches:
        raise HTTPException(status_code=404, detail="transcript not found")
    segments = []
    try:
        with open(matches[0], encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    segments.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return {"live_id": live_id, "segments": segments}


@app.get("/api/replay/{live_id}/subtitles.vtt")
async def replay_subtitles(live_id: str):
    """返回该场已转录的 VTT 字幕；没有转录时 404，页面会忽略。"""
    import glob
    from fastapi.responses import FileResponse

    if not live_id.isdigit():
        raise HTTPException(status_code=404, detail="invalid live id")
    root = Path(cfg.PROJECT_ROOT).parent / "snh48-fan-hub" / "live_archive"
    matches = glob.glob(str(root / "*" / "archive" / "sessions" / f"*_{live_id}" / "transcripts" / "subtitles.vtt"))
    if not matches:
        raise HTTPException(status_code=404, detail="subtitle not found")
    return FileResponse(matches[0], media_type="text/vtt", headers={"Cache-Control": "public, max-age=300"})


@app.get("/replay/{live_id}", response_class=HTMLResponse)
async def replay_page(request: Request, live_id: str):
    """Video or radio replay page with synchronized danmu."""
    # Look up replay_url from summary CSV
    replay_url = ""
    title = "直播回放"
    date = ""
    is_radio = False
    cover_url = ""
    cover_fallback_url = ""
    try:
        import csv
        from pathlib import Path
        csv_paths = [
            Path(cfg.LIVE_PUSH_REPLAY_ROOT) / "live_index.csv",
            Path(cfg.LIVE_PUSH_REPLAY_ROOT) / "陈嘉仪_161808449" / "summary.csv",
        ]
        live_root = getattr(cfg, "LIVE_RECORD_ROOT", "")
        if live_root:
            csv_paths.append(Path(live_root) / "live_index.csv")
            csv_paths.append(Path(live_root) / "陈嘉仪_161808449" / "summary.csv")
        seen_csv_paths = set()
        matched = False
        for csv_path in csv_paths:
            if matched:
                break
            if csv_path in seen_csv_paths:
                continue
            seen_csv_paths.add(csv_path)
            if not csv_path.exists():
                continue
            with open(csv_path, "r", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    if (row.get("live_id") or "").strip() != live_id:
                        continue
                    play_url = (row.get("play_url") or row.get("official_replay_url") or "").strip()
                    vstatus = (row.get("video_status") or row.get("official_replay_status") or "").strip()
                    if play_url and vstatus in ("available", "downloaded", "replaced"):
                        replay_url = play_url
                    is_radio = (row.get("live_type") or "").strip() == "2"
                    title = (row.get("title") or "").strip() or ("电台回放" if is_radio else "直播回放")
                    date = (
                        (row.get("push_bj") or "").strip()
                        or (row.get("live_ctime_bj") or "").strip()
                        or (row.get("start_bj") or "").strip()
                    )
                    cover_url, cover_fallback_url = live_covers.cover_urls(row)
                    matched = True
                    break
    except Exception:
        pass

    return templates.TemplateResponse(
        "replay.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
            "replay_url": replay_url or "",
            "live_id": live_id,
            "title": title,
            "date": date,
            "is_radio": is_radio,
            "cover_url": cover_url,
            "cover_fallback_url": cover_fallback_url,
        },
    )


@app.get("/scroller-admin", response_class=HTMLResponse)
async def scroller_admin_page(request: Request):
    """Scroller text management page."""
    return templates.TemplateResponse(
        "scroller_admin.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


@app.get("/social-credentials-admin", response_class=HTMLResponse)
async def social_credentials_admin_page(request: Request):
    """Unlinked, password-protected social credential maintenance page."""
    if not cfg.SOCIAL_CREDENTIALS_ADMIN_ENABLED:
        raise HTTPException(status_code=404, detail="Not Found")
    return templates.TemplateResponse(
        "social_credentials_admin.html",
        {"request": request, "site_title": cfg.SITE_TITLE},
        headers={"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex, nofollow"},
    )


@app.get("/terms", response_class=HTMLResponse)
async def terms_page(request: Request):
    """Terms of Service page."""
    return templates.TemplateResponse(
        "terms.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


@app.get("/privacy", response_class=HTMLResponse)
async def privacy_page(request: Request):
    """Privacy Policy page."""
    return templates.TemplateResponse(
        "privacy.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


@app.get("/complaint", response_class=HTMLResponse)
async def complaint_page(request: Request):
    """Complaint & Report page."""
    captcha_question, captcha_answer = _generate_captcha()
    from website.captcha import issue_challenge

    return templates.TemplateResponse(
        "complaint.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
            "captcha_question": captcha_question,
            "captcha_challenge": issue_challenge(
                captcha_answer, ttl_seconds=cfg.COMPLAINT_CAPTCHA_TTL_SECONDS
            ),
        },
    )


@app.get("/fans-stats", response_class=HTMLResponse)
async def fans_stats_page(request: Request):
    """Public read-only fan-count statistics page."""
    return templates.TemplateResponse(
        "fans_stats.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


@app.get("/fans", response_class=HTMLResponse)
async def fans_short_link():
    """Short link redirecting to the fan-count statistics page."""
    return RedirectResponse(url="/fans-stats", status_code=302)


@app.get("/ob", response_class=HTMLResponse)
async def ob_page(request: Request):
    """Admin observation page - activity grouped by estimated browser visitor."""
    return templates.TemplateResponse(
        "ob.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


@app.get("/room/gifts", response_class=HTMLResponse)
async def gift_replies_page(request: Request):
    """Admin page for gift reply status."""
    return templates.TemplateResponse(
        "gift_replies.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


@app.get("/room/gift-senders", response_class=HTMLResponse)
async def gift_reply_senders_page(request: Request):
    """Admin page for periodic combined replies grouped by sender."""
    return templates.TemplateResponse(
        "gift_reply_senders.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


@app.get("/room", response_class=HTMLResponse)
@app.get("/room-messages", response_class=HTMLResponse)
async def room_messages_page(request: Request):
    """Admin page for room messages."""
    return templates.TemplateResponse(
        "room_messages.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


@app.get("/room/messenger", response_class=HTMLResponse)
@app.get("/room-messenger", response_class=HTMLResponse)
async def room_messenger_page(request: Request):
    """Password-protected personal-account room messenger page."""
    response = templates.TemplateResponse(
        "room_messenger.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
            "inline_css": _room_messenger_inline_css(),
            "room_messenger_enabled": cfg.ROOM_MESSENGER_ENABLED,
            "room_messenger_node": cfg.SHARED_STATE_NODE_ID,
        },
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@app.get("/yyh/schedule-publish", response_class=HTMLResponse)
@app.get("/yyh/schedule", response_class=HTMLResponse)
async def yyh_schedule_publish_page(request: Request):
    """Password-protected 应援会 itinerary publish page."""
    response = templates.TemplateResponse(
        "yyh_schedule_publish.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
            "inline_css": _yyh_schedule_publish_inline_css(),
            "yyh_schedule_publish_enabled": cfg.SCHEDULE_PUBLISH_ENABLED,
            "yyh_schedule_publish_node": cfg.SHARED_STATE_NODE_ID,
        },
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@app.get("/radio", response_class=HTMLResponse)
@app.get("/room-voice-replays", response_class=HTMLResponse)
async def room_voice_replays_page(request: Request):
    """Password-protected member-room voice replay page."""
    return templates.TemplateResponse(
        "room_voice_replays.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


@app.get("/flip", response_class=HTMLResponse)
@app.get("/flip-cards", response_class=HTMLResponse)
async def flip_cards_page(request: Request):
    """Password-protected Pocket48 flip-card record page."""
    return templates.TemplateResponse(
        "flip_cards.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


SCORE_SEASON_META = {
    "2026-summer": {
        "label": "2026 青春盛典",
        "start": "2026-05-30",
        "end": "2026-08-08",
    },
    "2026-winter": {
        "label": "2026 红蓝歌会",
        "start": "2026-10-24",
        "end": "",
    },
}


@app.get("/score")
@app.get("/score-gifts")
async def score_gifts_redirect():
    """Keep old entry points pointing at the latest scoring season."""
    return RedirectResponse("/score/2026-winter", status_code=308)


@app.get("/score/2026-summer", response_class=HTMLResponse)
@app.get("/score/2026-winter", response_class=HTMLResponse)
async def score_gifts_page(request: Request):
    """Admin page for scoring gift statistics."""
    season = request.url.path.rstrip("/").rsplit("/", 1)[-1]
    meta = SCORE_SEASON_META.get(season) or SCORE_SEASON_META["2026-winter"]
    return templates.TemplateResponse(
        "score_gifts.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
            "season": season,
            "season_label": meta["label"],
            "season_start": meta["start"],
            "season_end": meta["end"],
        },
    )


@app.get("/score/all-members", response_class=HTMLResponse)
@app.get("/score/all", response_class=HTMLResponse)
async def score_all_members_page(request: Request):
    """Admin page for the all-member scoring board."""
    return templates.TemplateResponse(
        "score_all_members.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
        headers={"Cache-Control": "no-store"},
    )


@app.get("/pocket48-ranks", response_class=HTMLResponse)
async def pocket48_ranks_page(request: Request):
    """Password-protected Pocket48 leaderboard page (score-page password)."""
    return templates.TemplateResponse(
        "pocket48_ranks.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
        headers={"Cache-Control": "no-store"},
    )


@app.get("/annual-report", response_class=HTMLResponse)
@app.get("/report", response_class=HTMLResponse)
async def annual_report_page(request: Request):
    """Password-protected Pocket48 annual relationship report lookup page."""
    return templates.TemplateResponse(
        "annual_report.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow"},
    )


@app.get("/score/yueyaoqu", response_class=HTMLResponse)
@app.get("/score/leyaoqu", response_class=HTMLResponse)
async def score_yueyaoqu_page(request: Request):
    """Password-protected 乐曜曲 / monthly MVP page."""
    return templates.TemplateResponse(
        "score_yueyaoqu.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
        headers={"Cache-Control": "no-store"},
    )


@app.get("/score-pk", response_class=HTMLResponse)
async def pk_score_page(request: Request):
    """Password-protected live room score-PK page."""
    return templates.TemplateResponse(
        "pk_score.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


@app.get("/business", response_class=HTMLResponse)
@app.get("/business-admin", response_class=HTMLResponse)
async def business_admin_page(request: Request):
    """Password-protected fan-club business admin page (Tencent-authoritative, Aliyun replica)."""
    return templates.TemplateResponse(
        "business_admin.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


@app.get("/business/redblue2026", response_class=HTMLResponse)
@app.get("/business-admin/redblue2026", response_class=HTMLResponse)
async def redblue_ledger_page(request: Request):
    """Password-protected red-blue scoring ledger (2026)."""
    return templates.TemplateResponse(
        "redblue_ledger_2026.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


@app.get("/weidian-orders", response_class=HTMLResponse)
async def weidian_orders_page(request: Request):
    """Password-protected general Weidian order management page."""
    return templates.TemplateResponse(
        "weidian_orders.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


@app.get("/memory", response_class=HTMLResponse)
@app.get("/memories", response_class=HTMLResponse)
async def memories_page(request: Request):
    """Public memory page with password-protected confirmation modes."""
    return templates.TemplateResponse(
        "memories.html",
        {
            "request": request,
            "site_title": cfg.SITE_TITLE,
            "site_icp": cfg.SITE_ICP,
            "site_police_icp": cfg.SITE_POLICE_ICP,
            "site_police_icp_code": cfg.SITE_POLICE_ICP_CODE,
            "static_version": static_version,
        },
    )


# ── API Routes ─────────────────────────────────────────────────────────────


@app.on_event("startup")
async def startup():
    """
    On startup:
    1. Back up old qa_archive when QA is enabled
    2. Initialize interaction log session
    3. Load the QA engine on enabled nodes before accepting requests; failures
       leave a retryable status without preventing the website from starting
    """
    if cfg.QA_ENABLED:
        kb_dir = Path(cfg.KB_DIR)
        if kb_dir.exists():
            from website.logging_setup import backup_and_recreate_qa_archive
            backed_up = backup_and_recreate_qa_archive(kb_dir)
            if backed_up:
                print(f"✓ qa_archive backed up successfully at {kb_dir}")
        else:
            print(f"  KB directory {kb_dir} does not exist yet, skipping qa_archive backup.")

    transcript_dir = Path(__file__).resolve().parent.parent / "transcript_analyze"
    if transcript_dir.exists():
        _backup_log_files(transcript_dir)

    from website.logging_setup import get_session_dir
    session_dir = get_session_dir()
    print(f"✓ Interaction log session started: {session_dir}")

    from website.shared_runtime_state import start_replication_worker
    start_replication_worker()
    print(f"✓ Shared runtime-state replication worker started as {cfg.SHARED_STATE_NODE_ID}.")

    from website.redblue_ledger_api import start_weidian_auto_sync
    start_weidian_auto_sync()
    print(f"✓ Red-blue Weidian auto-sync checked (primary={cfg.SHARED_STATE_IS_PRIMARY}).")

    try:
        from website.room_messenger_api import start_scheduler as start_room_messenger_scheduler
        if start_room_messenger_scheduler():
            print("✓ Room messenger scheduler started.")
        else:
            print("  Room messenger is disabled on this node.")
    except Exception as e:
        print(f"! Room messenger scheduler failed to start: {e}")

    try:
        from website.schedule_publish_api import start_scheduler as start_schedule_publish_scheduler
        if start_schedule_publish_scheduler():
            print("✓ YYH schedule-publish scheduler started.")
        else:
            print("  YYH schedule-publish is disabled on this node.")
    except Exception as e:
        print(f"! YYH schedule-publish scheduler failed to start: {e}")

    if not cfg.QA_ENABLED:
        print("  QA is disabled on this node; routes and warmup are not loaded.")
    elif cfg.QA_WARMUP_ON_STARTUP:
        try:
            from website.qa_api.router import warmup_qa_engine_sync
            if warmup_qa_engine_sync():
                print("✓ QA engine loaded during startup.")
            else:
                print("! QA engine startup load failed; QA will remain retryable.")
        except Exception as e:
            print(f"! QA engine not available at startup: {e}")
            print("  You can still serve the frontend and retry QA later.")
    else:
        print("  QA engine startup warmup disabled; it will load lazily when QA is used.")

    try:
        from website.identity_index import start_warmup as start_identity_index_warmup
        start_identity_index_warmup()
        print("✓ Identity index warmup started.")
    except Exception as e:
        print(f"! Identity index warmup failed to start: {e}")

    try:
        from website.ob_api.router import start_cache_warmup
        start_cache_warmup()
        print("✓ OB cache warmup started.")
    except Exception as e:
        print(f"! OB cache warmup failed to start: {e}")


def _backup_log_files(transcript_dir: Path) -> None:
    """Backup existing log files in various locations."""
    import shutil
    from datetime import datetime

    log_files = [
        transcript_dir / "kb_qa.log",
        transcript_dir.parent / "kb_qa.log",
        transcript_dir.parent / "snh48_screen.log",
    ]

    backup_dir = transcript_dir / "logs_backup"
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    for log_file in log_files:
        if log_file.exists() and log_file.stat().st_size > 0:
            try:
                backup_name = f"{log_file.name}_{timestamp}"
                backup_path = backup_dir / backup_name
                backup_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(log_file), str(backup_path))
                log_file.write_text("")
                print(f"✓ Backed up {log_file.name} → logs_backup/{backup_name}")
            except OSError as e:
                print(f"  ! Failed to backup {log_file.name}: {e}")


# Must be imported last to avoid circular imports. Disabled nodes deliberately
# avoid importing transcript_analyze and do not expose any /api/qa routes.
if cfg.QA_ENABLED:
    from website.qa_api.router import router as qa_router
    app.include_router(qa_router)

from website.scroller_api.router import router as scroller_router
app.include_router(scroller_router)

from website.complaint_api.router import router as complaint_router
app.include_router(complaint_router)

from website.track_api.router import router as track_router
app.include_router(track_router)

from website.balance_api.router import router as balance_router  # CHANGED: 新增余额查询接口
app.include_router(balance_router)  # CHANGED

from website.timeline_api.router import router as timeline_router
app.include_router(timeline_router)

from website.ob_api.router import router as ob_router
app.include_router(ob_router)

from website.gift_replies_api import router as gift_replies_router
app.include_router(gift_replies_router)

from website.room_messages_api import router as room_messages_router
app.include_router(room_messages_router)

from website.room_messenger_api import router as room_messenger_router
app.include_router(room_messenger_router)

from website.schedule_publish_api import router as schedule_publish_router
app.include_router(schedule_publish_router)

from website.room_voice_replays_api import router as room_voice_replays_router
app.include_router(room_voice_replays_router)

from website.flip_cards_api import router as flip_cards_router
app.include_router(flip_cards_router)

from website.score_gifts_api import router as score_gifts_router
app.include_router(score_gifts_router)

from website.score_all_members_api import router as score_all_members_router
app.include_router(score_all_members_router)

from website.score_yueyaoqu_api import router as score_yueyaoqu_router
app.include_router(score_yueyaoqu_router)

from website.pocket48_ranks_api import router as pocket48_ranks_router
app.include_router(pocket48_ranks_router)

from website.annual_report_api import router as annual_report_router
app.include_router(annual_report_router)

from website.business_api import router as business_router
app.include_router(business_router)

from website.redblue_ledger_api import router as redblue_ledger_router
app.include_router(redblue_ledger_router)

from website.weidian_orders_api import router as weidian_orders_router
app.include_router(weidian_orders_router)

from website.fan_stats_api import router as fan_stats_router
app.include_router(fan_stats_router)

from website.pk_score_api import router as pk_score_router
app.include_router(pk_score_router)

from website.memories_api import router as memories_router
app.include_router(memories_router)

from website.feedback_chat_api import router as feedback_chat_router
app.include_router(feedback_chat_router)

from website.social_credentials_admin_api import router as social_credentials_admin_router
app.include_router(social_credentials_admin_router)


# ── 写操作审计中间件 ───────────────────────────────────────────────────────


@app.middleware("http")
async def audit_write_requests(request: Request, call_next):
    """记录所有写 API 的调用方、参数摘要和结果；审计失败不影响请求。"""
    method = request.method.upper()
    mutating = method in {"POST", "PUT", "PATCH", "DELETE"}
    body_bytes = b""
    if mutating:
        try:
            body_bytes = await request.body()
        except Exception:  # noqa: BLE001
            body_bytes = b""
    started = time.perf_counter()
    response = await call_next(request)
    if mutating and not audit_log.should_skip(request.url.path):
        payload: object = ""
        if body_bytes:
            try:
                payload = json.loads(body_bytes.decode("utf-8", errors="replace"))
            except (ValueError, UnicodeDecodeError):
                payload = body_bytes[:1000].decode("utf-8", errors="replace")
        visitor_id = ""
        try:
            from website.visitor_observation import read_device_cookie

            visitor_id = read_device_cookie(request.cookies.get("ob_device_profile")) or ""
        except Exception:  # noqa: BLE001
            visitor_id = ""
        try:
            from website.rate_limiter import get_client_ip

            client_ip = get_client_ip(request)
        except Exception:  # noqa: BLE001
            client_ip = request.client.host if request.client else ""
        audit_log.record(
            method=method,
            path=request.url.path,
            query=request.url.query,
            status=response.status_code,
            duration_ms=int((time.perf_counter() - started) * 1000),
            ip=client_ip,
            user_agent=request.headers.get("user-agent", ""),
            visitor_id=visitor_id,
            body=payload,
        )
    return response


# ── Security Headers Middleware ─────────────────────────────────────────────


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """Add security-related HTTP headers to all responses."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("website.main:app", host=cfg.HOST, port=cfg.PORT, reload=False)
