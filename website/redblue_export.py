"""红蓝计分汇总 PNG 导出（Pillow 服务端渲染）。

版式对齐 `private_handover/移交包/嘉仪业务/礼物回复/礼物回复时间线_近三周_20261021.png`：
浅紫底、白色卡片、紫色标题、单栏时间线；按昵称汇总按最长昵称动态定宽，按条目按最长昵称/业务名动态定宽（最小 820px），正文 20–27px。
未登记口袋48昵称的条目不再标红，昵称统一颜色，只在名字后保留一个低对比度 ! 标记。
按条目导出最后一列显示选定业务名，仅业务名，多个业务用 + 连接；业务名固定显示在该笔兑换最早的分摊条目（第 1 条记录）上。
登记兑换时填写了备注的，备注紧跟在业务名下方作为第二行显示（右对齐、字号更小），与业务名同一条记录；未填写备注时仍只显示一行。
已标记重复的条目在按条目导出时，昵称列使用计分时的昵称（`raw_name`），方便与当时的礼物记录和代投明细核对；这些条目的业务列固定显示破折号。
按条目导出支持可选模式：`show_price=True` 在“送出了 N 分”之后增加实际分数单价列
（售价单价优先、重复条目回退外采单价，没有单价的条目显示“不经过yyh”）；
`show_subsidy=True` 在计分时间线上方增加补贴时间线（只显示日期、昵称、金额）。
"""
from __future__ import annotations

import datetime as dt
import io
import re
from collections import OrderedDict
from typing import Any, Iterable

from website.gift_reply_export import (
    BG,
    CARD_BG,
    CARD_BORDER,
    FAINT,
    LINE,
    MUTED,
    NAME,
    SECTION_BG,
    SUBTITLE,
    TITLE,
    _display_text,
    _draw_text_fallback,
    _fallback_for,
    _font as _gift_font,
    _pil,
    _text_width,
    _text_width_fallback,
)

WIDTH = 1000
ENTRIES_WIDTH = 820
PAD = 24
FAN_COLS = 2
FAN_GAP = 14
FAN_CARD_HEIGHT = 76
FAN_NAME_SIZE = 22
FAN_SCORE_SIZE = 28
FAN_BADGE_SIZE = 18
CARD_RADIUS = 14
PNG_COMPRESS_LEVEL = 3
# 按条目导出的行高/日期头高度/日期组底部间距。卡片高度必须按同一组常量累加，
# 否则分组越多，白色卡片底部越早结束，最后一行会落到页面底色上。
ENTRIES_ROW_HEIGHT = 44
ENTRIES_DAY_HEIGHT = 46
ENTRIES_DAY_GAP = 14
SCORING_LABELS = {"计分卡": "计分卡", "鸡腿": "鸡腿"}
SCORING_COLORS = {
    "计分卡": ((55, 115, 190), (228, 238, 255)),
    "鸡腿": ((173, 58, 107), (251, 227, 238)),
}


def _font(size: int, bold: bool = False):
    return _gift_font(size, bold, scale=1)


def _score(value: Any) -> str:
    number = float(value or 0)
    if abs(number - round(number)) < 0.0001:
        return str(int(round(number)))
    return f"{number:.2f}".rstrip("0").rstrip(".")


def _draw_header(draw, title: str, period: str, filter_text: str, updated: str, width: int = WIDTH) -> int:
    draw.text((width / 2, 22), title, font=_font(50, bold=True), fill=TITLE, anchor="ma")
    draw.text(
        (width / 2, 84),
        f"{period} · 数据更新至 {updated or '-'}",
        font=_font(22),
        fill=SUBTITLE,
        anchor="ma",
    )
    y = 118
    if filter_text:
        draw.text((width / 2, y), f"筛选：{filter_text}", font=_font(18), fill=FAINT, anchor="ma")
        y += 28
    return y + 10


def _section_title(draw, top: int, title: str, hint: str = "") -> int:
    x = PAD + 20
    draw.rounded_rectangle([x, top + 4, x + 5, top + 38], radius=2, fill=(139, 108, 201))
    draw.text((x + 14, top), title, font=_font(32, bold=True), fill=TITLE, anchor="la")
    if hint:
        draw.text((WIDTH - PAD - 20, top + 12), hint, font=_font(20), fill=FAINT, anchor="ra")
    return top + 70


def _badge(draw, x: float, y: float, text: str, color, bg, *, size: int = 18) -> float:
    font = _font(size)
    width = _text_width(draw, text, font) + 16
    height = size + 10
    draw.rounded_rectangle([x, y, x + width, y + height], radius=8, fill=bg)
    draw.text((x + width / 2, y + height / 2 - 1), text, font=font, fill=color, anchor="mm")
    return width


def _warn_icon(draw, x: float, center_y: float) -> None:
    """未登记昵称标记：低对比度圆圈 + 同色系叹号，不再使用红色。"""
    radius = 9
    draw.ellipse(
        [x, center_y - radius, x + 2 * radius, center_y + radius],
        fill=(235, 230, 242),
    )
    draw.text(
        (x + radius, center_y - 1),
        "!",
        font=_font(12, bold=True),
        fill=MUTED,
        anchor="mm",
    )


def _summary_card_width(draw, fans: list[dict[str, Any]]) -> float:
    name_font = _font(FAN_NAME_SIZE, bold=True)
    name_fallback = _fallback_for(name_font)
    score_font = _font(FAN_SCORE_SIZE, bold=True)
    badge_font = _font(FAN_BADGE_SIZE)
    width = 0.0
    for fan in fans:
        name = _display_text(fan.get("fan_name") or "未登记", name_font, name_fallback)
        name_width = _text_width_fallback(draw, name, name_font, name_fallback) + (26 if fan.get("warning") else 0)
        score_width = _text_width(draw, _score(fan.get("total_score")), score_font)
        width = max(width, 16 + name_width + 10 + score_width + 16)
        scoring = fan.get("scoring") or {}
        badge_width = 0.0
        for method in ("计分卡", "鸡腿"):
            if method not in scoring:
                continue
            label = f"{SCORING_LABELS.get(method, method)} {_score(scoring[method])}"
            badge_width += _text_width(draw, label, badge_font) + 16 + 6
        if badge_width:
            width = max(width, 16 + badge_width + 16)
    return width


def _fan_card(draw, x: float, y: int, width: float, fan: dict[str, Any]) -> int:
    height = FAN_CARD_HEIGHT
    draw.rounded_rectangle([x, y, x + width, y + height], radius=12, fill=CARD_BG, outline=CARD_BORDER)
    warning = bool(fan.get("warning"))
    name_font = _font(FAN_NAME_SIZE, bold=True)
    name_fallback = _fallback_for(name_font)
    name = _display_text(fan.get("fan_name") or "未登记", name_font, name_fallback)
    _draw_text_fallback(draw, (x + 16, y + 10), name, name_font, name_fallback, fill=NAME, anchor="la")
    if warning:
        _warn_icon(draw, x + 16 + _text_width_fallback(draw, name, name_font, name_fallback) + 6, y + 21)
    draw.text(
        (x + width - 16, y + 6),
        _score(fan.get("total_score")),
        font=_font(FAN_SCORE_SIZE, bold=True),
        fill=TITLE,
        anchor="ra",
    )
    scoring = fan.get("scoring") or {}
    badge_x = x + 16
    badge_y = y + 45
    for method in ("计分卡", "鸡腿"):
        if method not in scoring:
            continue
        label = f"{SCORING_LABELS.get(method, method)} {_score(scoring[method])}"
        color, bg = SCORING_COLORS.get(method, (MUTED, (240, 240, 240)))
        badge_x += _badge(draw, badge_x, badge_y, label, color, bg, size=FAN_BADGE_SIZE) + 6
    return height


def _draw_fans(draw, top: int, fans: list[dict[str, Any]], *, width: int, card_w: float) -> int:
    grid_w = FAN_COLS * card_w + (FAN_COLS - 1) * FAN_GAP
    left = (width - grid_w) / 2
    ys = [top] * FAN_COLS
    for index, fan in enumerate(fans):
        col = index % FAN_COLS
        height = _fan_card(draw, left + col * (card_w + FAN_GAP), ys[col], card_w, fan)
        ys[col] += height + 12
    return max(ys) + 10


def _business_text(row: dict[str, Any]) -> str:
    """Export only marks the first contributing entry of a business redemption.

    Later contributing entries show an em dash; multiple businesses completed
    on the same entry are joined with '+'. Duplicate entries never carry a
    business in the export, so they always show an em dash.
    """
    if row.get("duplicate"):
        return "—"
    display_labels = row.get("business_display_labels")
    if isinstance(display_labels, list) and display_labels:
        names: list[str] = []
        for value in display_labels:
            name = str(value or "").strip()
            if name:
                names.append(name)
        if names:
            return "+".join(names)
    allocations = row.get("business_allocations")
    if isinstance(allocations, list) and allocations:
        return "—"
    names = []
    for key in ("selected_business", "selected_business_bonus"):
        value = str(row.get(key) or "").strip()
        if not value:
            continue
        name = re.sub(r"^\d+-", "", value).strip()
        if name and name not in names:
            names.append(name)
    return "+".join(names)


def _business_note(row: dict[str, Any]) -> str:
    """登记兑换时填写的备注，显示在业务名下方。

    业务名只在分摊记录的最早条目（`display_entry_id`）上显示，备注同样只跟随
    该条目；多个兑换落在同一条目时用「；」连接，重复去重。已标记重复的条目
    业务列固定为破折号，不显示备注。
    """
    if row.get("duplicate"):
        return ""
    notes = row.get("business_display_notes")
    if not isinstance(notes, list):
        return ""
    cleaned: list[str] = []
    for value in notes:
        text = " ".join(str(value or "").split())
        if text and text not in cleaned:
            cleaned.append(text)
    return "；".join(cleaned)


def _entry_name(row: dict[str, Any]) -> str:
    """按条目导出使用的昵称。

    已标记重复的条目显示“计分时的昵称”（`raw_name`），与当时的礼物记录、
    代投明细保持一致；其他条目仍显示当前口袋昵称（`fan_name`）。
    """
    if row.get("duplicate"):
        score_name = str(row.get("raw_name") or "").strip()
        if score_name:
            return score_name
    return row.get("fan_name") or row.get("raw_name") or "未登记"


def _entry_unit_price(row: dict[str, Any]) -> float | None:
    """条目实际分数单价：应援会售价优先，重复条目回退对应供给批次的外采单价。"""
    price = row.get("price")
    if not isinstance(price, dict):
        return None
    for key in ("sale_avg", "external_avg"):
        value = price.get(key)
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number > 0:
            return number
    return None


def _entry_price_text(row: dict[str, Any]) -> str:
    """单价列文案；没有售价/外采单价的条目表示未经过应援会。"""
    unit = _entry_unit_price(row)
    if unit is None:
        return "不经过yyh"
    return f"¥{unit:.2f}/分"


def _subsidy_amount(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _money(value: Any) -> str:
    return f"¥{_subsidy_amount(value):.2f}"


def _subsidy_date(row: dict[str, Any]) -> str:
    value = str(row.get("date") or "").strip()
    return value[:10] if value else "未标日期"


def _subsidy_name(row: dict[str, Any]) -> str:
    name = str(row.get("name") or "").strip()
    if not name:
        name = str(row.get("public_name") or "").strip()
    return name or "未登记"


def _subsidy_rows(subsidies: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """补贴按日期正序；没有日期的记录排在最后，同日期保持原始录入顺序。"""
    rows = [item for item in subsidies if isinstance(item, dict)]
    return sorted(
        rows,
        key=lambda item: (
            not str(item.get("date") or "").strip(),
            str(item.get("date") or "").strip(),
        ),
    )


def _day_label(day: str) -> str:
    text = str(day or "").strip()
    try:
        moment = dt.datetime.strptime(text[:10], "%Y-%m-%d")
    except ValueError:
        return text or "未标日期"
    week = "一二三四五六日"[moment.weekday()]
    return f"{moment.month}月{moment.day}日 周{week}"


def _draw_subsidies(
    draw,
    top: int,
    rows: list[dict[str, Any]],
    width: int = WIDTH,
    *,
    name_x: int,
    money_x: int,
) -> int:
    """补贴时间线：按日期分组，昵称和金额分别对齐计分时间线的昵称、分数列。"""
    groups: "OrderedDict[str, list[dict[str, Any]]]" = OrderedDict()
    for row in rows:
        groups.setdefault(_subsidy_date(row), []).append(row)
    row_h = ENTRIES_ROW_HEIGHT
    day_h = ENTRIES_DAY_HEIGHT
    content_height = sum(
        day_h + len(items) * row_h + ENTRIES_DAY_GAP for items in groups.values()
    )
    section_bottom = top + 74 + content_height + 14
    draw.rounded_rectangle(
        [PAD, top, width - PAD, section_bottom], radius=CARD_RADIUS, fill=SECTION_BG
    )
    x0 = PAD + 20
    right = width - PAD - 20
    draw.rounded_rectangle([x0, top + 16, x0 + 5, top + 48], radius=2, fill=(139, 108, 201))
    draw.text((x0 + 14, top + 10), "补贴时间线", font=_font(32, bold=True), fill=TITLE, anchor="la")
    total = sum(_subsidy_amount(item.get("amount")) for item in rows)
    draw.text(
        (right, top + 22),
        f"共 {len(rows)} 笔 · 合计 {_money(total)}",
        font=_font(20),
        fill=FAINT,
        anchor="ra",
    )

    y = top + 74
    name_font = _font(24, bold=True)
    name_fallback = _fallback_for(name_font)
    money_font = _font(22)
    for day, items in groups.items():
        draw.text((x0, y), _day_label(day), font=_font(27, bold=True), fill=TITLE, anchor="la")
        draw.text((right, y + 7), f"{len(items)} 笔", font=_font(18), fill=FAINT, anchor="ra")
        draw.line([x0, y + 36, right, y + 36], fill=LINE, width=1)
        y += day_h
        for row in items:
            center_y = y + row_h / 2
            _draw_text_fallback(
                draw,
                (name_x, center_y),
                _display_text(_subsidy_name(row), name_font, name_fallback),
                name_font,
                name_fallback,
                fill=NAME,
                anchor="lm",
            )
            draw.text(
                (money_x, center_y),
                _money(row.get("amount")),
                font=money_font,
                fill=NAME,
                anchor="lm",
            )
            y += row_h
        draw.line([x0, y + 6, right, y + 6], fill=(240, 232, 245), width=1)
        y += ENTRIES_DAY_GAP
    return section_bottom + 16


def _draw_entries(
    draw,
    top: int,
    entries: list[dict[str, Any]],
    width: int = WIDTH,
    source_offset: int = 300,
    *,
    show_price: bool = False,
    price_x: int = 0,
) -> int:
    groups: "OrderedDict[str, list[dict[str, Any]]]" = OrderedDict()
    for entry in entries:
        day = str(entry.get("source_time") or entry.get("created_at") or "")[:10] or "未标日期"
        groups.setdefault(day, []).append(entry)
    if not groups:
        return top

    section_top = top
    row_h = ENTRIES_ROW_HEIGHT
    day_h = ENTRIES_DAY_HEIGHT
    content_height = sum(day_h + len(rows) * row_h + ENTRIES_DAY_GAP for rows in groups.values())
    section_bottom = section_top + 74 + content_height + 14
    draw.rounded_rectangle(
        [PAD, section_top, width - PAD, section_bottom], radius=CARD_RADIUS, fill=SECTION_BG
    )
    x0 = PAD + 20
    right = width - PAD - 20
    draw.rounded_rectangle([x0, section_top + 16, x0 + 5, section_top + 48], radius=2, fill=(139, 108, 201))
    draw.text((x0 + 14, section_top + 10), "计分时间线", font=_font(32, bold=True), fill=TITLE, anchor="la")
    draw.text((right, section_top + 22), "按时间正序", font=_font(20), fill=FAINT, anchor="ra")

    y = section_top + 74
    time_font = _font(20)
    name_font = _font(24, bold=True)
    name_fallback = _fallback_for(name_font)
    score_font = _font(22)
    price_font = _font(18)
    business_font = _font(18)
    business_fallback = _fallback_for(business_font)
    business_note_font = _font(16)
    business_note_fallback = _fallback_for(business_note_font)
    for day, rows in groups.items():
        draw.text(
            (x0, y),
            _day_label(day),
            font=_font(27, bold=True),
            fill=TITLE,
            anchor="la",
        )
        draw.text((right, y + 7), f"{len(rows)} 条", font=_font(18), fill=FAINT, anchor="ra")
        draw.line([x0, y + 36, right, y + 36], fill=LINE, width=1)
        y += day_h
        for row in rows:
            center_y = y + row_h / 2
            time_text = str(row.get("source_time") or row.get("created_at") or "")[11:16] or "-"
            draw.text((x0, center_y), time_text, font=time_font, fill=FAINT, anchor="lm")

            name = _entry_name(row)
            name_x = x0 + 70
            source_x = x0 + source_offset
            score_x = source_x + 100
            warning = bool(row.get("warning"))
            name_text = _display_text(name, name_font, name_fallback)
            _draw_text_fallback(draw, (name_x, center_y), name_text, name_font, name_fallback, fill=NAME, anchor="lm")
            if warning:
                _warn_icon(draw, name_x + _text_width_fallback(draw, name_text, name_font, name_fallback) + 8, center_y)

            method = row.get("scoring_method") or "计分卡"
            color, bg = SCORING_COLORS.get(method, (MUTED, (240, 240, 240)))
            _badge(draw, source_x, center_y - 14, SCORING_LABELS.get(method, method), color, bg, size=18)
            score_text = f"送出了 {_score(row.get('score'))} 分"
            draw.text(
                (score_x, center_y),
                score_text,
                font=score_font,
                fill=MUTED if row.get("duplicate") else NAME,
                anchor="lm",
            )
            if show_price:
                unit = _entry_unit_price(row)
                draw.text(
                    (price_x, center_y),
                    _entry_price_text(row),
                    font=price_font,
                    fill=FAINT if unit is None else SUBTITLE,
                    anchor="lm",
                )
            business = _business_text(row)
            business_note = _business_note(row) if business and business != "—" else ""
            if business:
                _draw_text_fallback(
                    draw,
                    (right, center_y - 9 if business_note else center_y),
                    _display_text(business, business_font, business_fallback),
                    business_font,
                    business_fallback,
                    fill=SUBTITLE,
                    anchor="rm",
                )
            if business_note:
                _draw_text_fallback(
                    draw,
                    (right, center_y + 11),
                    _display_text(business_note, business_note_font, business_note_fallback),
                    business_note_font,
                    business_note_fallback,
                    fill=SUBTITLE,
                    anchor="rm",
                )

            y += row_h
        draw.line([x0, y + 6, right, y + 6], fill=(240, 232, 245), width=1)
        y += ENTRIES_DAY_GAP
    return section_bottom + 12


def _footer(draw, height: int, width: int = WIDTH) -> None:
    note_y = height - 60
    _warn_icon(draw, PAD, note_y + 9)
    draw.text(
        (PAD + 24, note_y),
        "表示暂未找到对应的口袋48账号昵称",
        font=_font(18),
        fill=(120, 100, 150),
        anchor="la",
    )
    draw.text(
        (width / 2, height - 24),
        "陈嘉仪应援会 · 红蓝计分汇总",
        font=_font(16),
        fill=(179, 164, 204),
        anchor="ma",
    )


def _render(title: str, body, *, period: str, filter_text: str, updated: str, estimated_height: int = 2000, width: int = WIDTH) -> bytes:
    Image, ImageDraw, _ = _pil()
    image = Image.new("RGB", (width, max(600, estimated_height + 140)), BG)
    draw = ImageDraw.Draw(image)
    top = _draw_header(draw, title, period, filter_text, updated, width=width)
    top = body(draw, top, width)
    content_height = max(400, top + 80)
    image = image.crop((0, 0, width, content_height))
    draw = ImageDraw.Draw(image)
    _footer(draw, content_height, width=width)
    buffer = io.BytesIO()
    # 长图体积大，压缩等级 3 与默认 6 视觉一致，编码耗时约省 1/4，体积只略增。
    image.save(buffer, format="PNG", optimize=False, compress_level=PNG_COMPRESS_LEVEL)
    return buffer.getvalue()


def render_summary_png(
    entries: Iterable[dict[str, Any]],
    *,
    summary: dict[str, Any],
    fan_summary: Iterable[dict[str, Any]],
    period: str,
    filter_text: str = "",
    updated: str = "",
) -> bytes:
    fans = list(fan_summary)
    Image, ImageDraw, _ = _pil()
    measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    card_w = _summary_card_width(measure, fans) if fans else 0
    grid_w = FAN_COLS * card_w + (FAN_COLS - 1) * FAN_GAP
    title = "红蓝计分汇总 · 按昵称汇总"
    header_w = max(
        _text_width(measure, title, _font(50, bold=True)),
        _text_width(measure, f"{period} · 数据更新至 {updated or '-'}", _font(22)),
        _text_width(measure, f"筛选：{filter_text}", _font(18)) if filter_text else 0,
    ) + 2 * PAD
    width = int(max(grid_w + 2 * PAD, header_w))

    def body(draw, top, width):
        return _draw_fans(draw, top, fans, width=width, card_w=card_w)

    estimated = 300 + ((len(fans) + FAN_COLS - 1) // FAN_COLS) * (FAN_CARD_HEIGHT + 12) + 80
    return _render(
        title,
        body,
        period=period,
        filter_text=filter_text,
        updated=updated,
        estimated_height=estimated,
        width=width,
    )


def render_entries_png(
    entries: Iterable[dict[str, Any]],
    *,
    summary: dict[str, Any],
    period: str,
    filter_text: str = "",
    updated: str = "",
    show_price: bool = False,
    subsidies: Iterable[dict[str, Any]] = (),
    show_subsidy: bool = False,
) -> bytes:
    items = list(entries)
    subsidy_rows = _subsidy_rows(subsidies) if show_subsidy else []
    title = "红蓝计分汇总 · 按条目"
    Image, ImageDraw, _ = _pil()
    measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    name_font = _font(24, bold=True)
    name_fallback = _fallback_for(name_font)
    score_font = _font(22)
    price_font = _font(18)
    price_fallback = _fallback_for(price_font)
    business_font = _font(18)
    business_fallback = _fallback_for(business_font)
    business_note_font = _font(16)
    business_note_fallback = _fallback_for(business_note_font)
    max_name_width = 0
    for item in items:
        name = _entry_name(item)
        name_width = _text_width_fallback(
            measure,
            _display_text(name, name_font, name_fallback),
            name_font,
            name_fallback,
        ) + (26 if item.get("warning") else 0)
        max_name_width = max(max_name_width, name_width)
    for item in subsidy_rows:
        name_width = _text_width_fallback(
            measure,
            _display_text(_subsidy_name(item), name_font, name_fallback),
            name_font,
            name_fallback,
        )
        max_name_width = max(max_name_width, name_width)
    source_offset = max(300, 70 + int(max_name_width) + 16)
    price_gap = 24
    max_score_width = 0
    max_price_width = 0
    for item in items:
        max_score_width = max(
            max_score_width,
            _text_width(measure, f"送出了 {_score(item.get('score'))} 分", score_font),
        )
        if show_price:
            max_price_width = max(
                max_price_width,
                _text_width_fallback(
                    measure,
                    _entry_price_text(item),
                    price_font,
                    price_fallback,
                ),
            )
    price_x = (
        PAD + 20 + source_offset + 100 + int(max_score_width) + price_gap
        if show_price
        else 0
    )
    width = ENTRIES_WIDTH
    subsidy_name_x = PAD + 20 + 70
    subsidy_money_x = PAD + 20 + source_offset + 100
    if subsidy_rows:
        subsidy_money_font = _font(22)
        subsidy_money_width = max(
            _text_width(measure, _money(item.get("amount")), subsidy_money_font)
            for item in subsidy_rows
        )
        width = max(
            width,
            subsidy_money_x + int(subsidy_money_width) + (PAD + 20) + 1,
        )
    for item in items:
        business = _business_text(item)
        business_note = _business_note(item) if business and business != "—" else ""
        widths = []
        if business:
            widths.append(
                _text_width_fallback(
                    measure,
                    _display_text(business, business_font, business_fallback),
                    business_font,
                    business_fallback,
                )
            )
        if business_note:
            widths.append(
                _text_width_fallback(
                    measure,
                    _display_text(business_note, business_note_font, business_note_fallback),
                    business_note_font,
                    business_note_fallback,
                )
            )
        business_width = max(widths, default=0)
        score_text = f"送出了 {_score(item.get('score'))} 分"
        required = (
            204
            + source_offset
            + _text_width(measure, score_text, score_font)
            + business_width
        )
        if show_price:
            required = max(
                required,
                price_x
                + max_price_width
                + price_gap
                + business_width
                + (PAD + 20),
            )
        width = max(width, int(required) + 1)
    header_w = max(
        _text_width(measure, title, _font(50, bold=True)),
        _text_width(measure, f"{period} · 数据更新至 {updated or '-'}", _font(22)),
        _text_width(measure, f"筛选：{filter_text}", _font(18)) if filter_text else 0,
    ) + 2 * PAD
    width = max(width, int(header_w))

    def body(draw, top, width):
        if subsidy_rows:
            top = _draw_subsidies(
                draw,
                top,
                subsidy_rows,
                width=width,
                name_x=subsidy_name_x,
                money_x=subsidy_money_x,
            )
        return _draw_entries(
            draw,
            top,
            items,
            width=width,
            source_offset=source_offset,
            show_price=show_price,
            price_x=price_x,
        )

    day_rows: "OrderedDict[str, int]" = OrderedDict()
    for item in items:
        day = str(item.get("source_time") or item.get("created_at") or "")[:10] or "未标日期"
        day_rows[day] = day_rows.get(day, 0) + 1
    subsidy_day_rows: "OrderedDict[str, int]" = OrderedDict()
    for item in subsidy_rows:
        day = _subsidy_date(item)
        subsidy_day_rows[day] = subsidy_day_rows.get(day, 0) + 1
    subsidy_height = (
        74
        + sum(
            ENTRIES_DAY_HEIGHT + count * ENTRIES_ROW_HEIGHT + ENTRIES_DAY_GAP
            for count in subsidy_day_rows.values()
        )
        + 14
        + 16
        if subsidy_rows
        else 0
    )
    estimated = (
        subsidy_height
        + 280
        + sum(
            ENTRIES_DAY_HEIGHT + count * ENTRIES_ROW_HEIGHT + ENTRIES_DAY_GAP
            for count in day_rows.values()
        )
        + 80
    )
    return _render(
        title,
        body,
        period=period,
        filter_text=filter_text,
        updated=updated,
        estimated_height=estimated,
        width=width,
    )
