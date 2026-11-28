"""按条目导出 PNG 的版式回归：最后一行必须完整落在白色卡片内。"""
from __future__ import annotations

import io
import unittest

from PIL import Image

from website.gift_reply_export import BG, SECTION_BG
from website.redblue_export import (
    ENTRIES_DAY_GAP,
    ENTRIES_DAY_HEIGHT,
    ENTRIES_ROW_HEIGHT,
    PAD,
    _day_label,
    _entry_price_text,
    _subsidy_rows,
    render_entries_png,
)

ENTRY_SEPARATOR = (240, 232, 245)


def _entries(days: int, rows_per_day: int) -> list[dict]:
    items = []
    for day in range(days):
        date = f"2026-11-{day + 1:02d}"
        for row in range(rows_per_day):
            items.append(
                {
                    "id": f"{date}-{row}",
                    "fan_name": f"粉丝{row}",
                    "raw_name": f"粉丝{row}",
                    "score": 1,
                    "source": "room",
                    "scoring_method": "计分卡",
                    "source_time": f"{date} 12:00:00",
                    "duplicate": False,
                }
            )
    return items


class RedblueEntriesExportLayoutTests(unittest.TestCase):
    def _render(self, entries: list[dict]) -> Image.Image:
        png = render_entries_png(
            entries,
            summary={},
            period="全部时间",
            filter_text="",
            updated="2026-11-17 20:00",
        )
        return Image.open(io.BytesIO(png)).convert("RGB")

    def test_last_day_separator_stays_inside_card(self) -> None:
        days, rows_per_day = 12, 2
        entries = _entries(days, rows_per_day)
        image = self._render(entries)
        width, height = image.size

        # _draw_header 在无筛选时返回 128；卡片从该位置开始。
        section_top = 128
        content_height = days * (
            ENTRIES_DAY_HEIGHT + rows_per_day * ENTRIES_ROW_HEIGHT + ENTRIES_DAY_GAP
        )
        section_bottom = section_top + 74 + content_height + 14

        # 距离卡片右边缘 25px：避开圆角和右对齐文字，仍覆盖分隔线范围。
        x = width - PAD - 25
        self.assertEqual(image.getpixel((x, section_bottom - 1)), SECTION_BG)
        self.assertEqual(image.getpixel((x, section_bottom + 1)), BG)

        # 最后一条的分隔线必须画在卡片内部（旧版会画到卡片下方的页面底色上）。
        last_row_top = (
            section_top
            + 74
            + (days - 1) * (ENTRIES_DAY_HEIGHT + rows_per_day * ENTRIES_ROW_HEIGHT + ENTRIES_DAY_GAP)
            + ENTRIES_DAY_HEIGHT
            + (rows_per_day - 1) * ENTRIES_ROW_HEIGHT
        )
        separator_y = last_row_top + ENTRIES_ROW_HEIGHT + 6
        self.assertLess(separator_y, section_bottom)
        self.assertEqual(image.getpixel((x, separator_y)), ENTRY_SEPARATOR)

    def test_price_text_prefers_sale_unit_price(self) -> None:
        self.assertEqual(
            _entry_price_text({"price": {"sale_avg": 26.25, "external_avg": 28.4167}}),
            "¥26.25/分",
        )

    def test_price_text_falls_back_to_external_unit_price(self) -> None:
        self.assertEqual(
            _entry_price_text({"price": {"external_avg": 28.4167}}),
            "¥28.42/分",
        )

    def test_price_text_without_price_marks_not_through_fanclub(self) -> None:
        self.assertEqual(_entry_price_text({"price": {}}), "不经过yyh")
        self.assertEqual(_entry_price_text({}), "不经过yyh")

    def test_price_column_keeps_business_name_separate(self) -> None:
        entries = _entries(1, 1)
        entries[0]["price"] = {"sale_avg": 20}
        entries[0]["selected_business"] = "18-换口袋头像或背景两天"
        plain = self._render(entries)
        priced_png = render_entries_png(
            entries,
            summary={},
            period="全部时间",
            filter_text="",
            updated="2026-11-17 20:00",
            show_price=True,
        )
        priced = Image.open(io.BytesIO(priced_png)).convert("RGB")
        self.assertGreater(priced.size[0], plain.size[0])

    def test_day_label_matches_scoring_timeline_format(self) -> None:
        self.assertEqual(_day_label("2026-11-10"), "11月10日 周二")
        self.assertEqual(_day_label("未标日期"), "未标日期")

    def test_subsidy_rows_sort_by_date_with_missing_date_last(self) -> None:
        rows = _subsidy_rows(
            [
                {"name": "B", "date": "2026-11-13", "amount": 2},
                {"name": "C", "date": "", "amount": 3},
                {"name": "A", "date": "2026-11-10", "amount": 1},
            ]
        )
        self.assertEqual([row["name"] for row in rows], ["A", "B", "C"])

    def test_subsidy_timeline_is_added_above_scoring_timeline(self) -> None:
        entries = _entries(1, 2)
        plain = self._render(entries)
        subsidies = [
            {"name": "PT2", "date": "2026-11-10", "amount": 2187.5},
            {"name": "徐某人", "date": "2026-11-10", "amount": 1500},
            {"name": "PT2", "date": "2026-11-13", "amount": 2500},
        ]
        combined_png = render_entries_png(
            entries,
            summary={},
            period="全部时间",
            filter_text="",
            updated="2026-11-17 20:00",
            subsidies=subsidies,
            show_subsidy=True,
        )
        combined = Image.open(io.BytesIO(combined_png)).convert("RGB")
        # 11-10 两条、11-13 一条，按日期分组后与计分时间线的日头结构一致。
        expected_extra = (
            74
            + (ENTRIES_DAY_HEIGHT + 2 * ENTRIES_ROW_HEIGHT + ENTRIES_DAY_GAP)
            + (ENTRIES_DAY_HEIGHT + 1 * ENTRIES_ROW_HEIGHT + ENTRIES_DAY_GAP)
            + 14
            + 16
        )
        self.assertEqual(combined.size[1] - plain.size[1], expected_extra)

    def test_subsidy_timeline_expands_for_long_nickname(self) -> None:
        entries = _entries(1, 1)
        plain = self._render(entries)
        long_name = "补贴昵称" * 10
        combined_png = render_entries_png(
            entries,
            summary={},
            period="全部时间",
            filter_text="",
            updated="2026-11-17 20:00",
            subsidies=[{"name": long_name, "date": "2026-11-10", "amount": 100}],
            show_subsidy=True,
        )
        combined = Image.open(io.BytesIO(combined_png)).convert("RGB")
        self.assertGreater(combined.size[0], plain.size[0])


if __name__ == "__main__":
    unittest.main()
