from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "website/templates/redblue_ledger_2026.html"


class RedblueLedgerTemplateTests(unittest.TestCase):
    def setUp(self) -> None:
        if not TEMPLATE.is_file():
            self.skipTest("redblue 页面未在当前工作区")
        self.source = TEMPLATE.read_text(encoding="utf-8")

    def test_entries_export_mode_modal_entry_points_exist(self) -> None:
        self.assertNotIn('id="exportEntriesPriceBtn"', self.source)
        self.assertIn('id="exportEntriesModal"', self.source)
        self.assertIn('id="exportWithPrice"', self.source)
        self.assertIn('id="exportWithSubsidy"', self.source)
        self.assertIn('id="exportEntriesConfirmBtn"', self.source)
        self.assertIn(
            '$("exportEntriesBtn").addEventListener("click", openExportEntriesModal);',
            self.source,
        )
        self.assertIn('query += "&with_price=true";', self.source)
        self.assertIn('query += "&with_subsidy=true";', self.source)
        self.assertIn("不经过yyh", self.source)

    def test_batch_proxy_detail_entry_points_exist(self) -> None:
        self.assertIn('id="proxyBatchBtn"', self.source)
        self.assertIn('$("proxyBatchBtn").addEventListener("click", openProxyBatch);', self.source)
        self.assertIn("function selectedProxyEntries()", self.source)
        self.assertIn("function renderProxyBatch(rows, skipped)", self.source)

    def test_batch_proxy_detail_only_accepts_settled_proxy_entries(self) -> None:
        self.assertIn(
            "return selected.has(entry.id) && entry.proxy_settlement && entry.proxy_settlement.method;",
            self.source,
        )
        self.assertIn("请先勾选已完成代投的条目", self.source)

    def test_batch_share_text_aggregates_by_gift_and_name(self) -> None:
        self.assertIn("function batchProxyShareLines(rows)", self.source)
        self.assertIn('var key = giftName + "\\u0000" + person;', self.source)
        self.assertIn('lines.push(group.name + " 的" + score(group.count) + "个" + group.gift);', self.source)
        self.assertIn('var lines = ["包含："];', self.source)

    def test_batch_modal_hides_confirm_button(self) -> None:
        self.assertIn('$("proxyTitle").textContent = "代投明细（合计）";', self.source)
        self.assertIn('$("proxyConfirmBtn").classList.add("hidden");', self.source)

    def test_selected_nickname_modal_entry_points_exist(self) -> None:
        self.assertIn('id="exportSelectedNicknamesBtn"', self.source)
        self.assertIn('$("exportSelectedNicknamesBtn").addEventListener("click", openNicknameModal);', self.source)
        self.assertIn('id="nicknameModal"', self.source)
        self.assertIn('id="nicknameText"', self.source)
        self.assertIn('id="copyNicknamesBtn"', self.source)
        self.assertIn("function openNicknameModal()", self.source)
        self.assertIn("async function copyNicknames()", self.source)
        self.assertIn('$("nicknameText").value = names.join("\\n");', self.source)
        self.assertIn("if (!selected.has(entry.id)) return;", self.source)
        self.assertNotIn("seen.has(name)", self.source)
        self.assertNotIn('names.sort(function (left, right)', self.source)
        self.assertNotIn('link.download = "红蓝计分_选中昵称_', self.source)

    def test_date_filters_include_time_inputs(self) -> None:
        self.assertIn('id="timeFrom" type="time" step="60"', self.source)
        self.assertIn('id="timeTo" type="time" step="60"', self.source)
        self.assertIn('params.set("time_from", $("timeFrom").value);', self.source)
        self.assertIn('params.set("time_to", $("timeTo").value);', self.source)
        self.assertIn("function syncTimeFilterInputs()", self.source)
        self.assertIn('$("timeFrom").title = hasFrom ? "不填则从 00:00 开始" : "先选开始日期";', self.source)

    def test_batch_redemption_entry_points_exist(self) -> None:
        self.assertIn('id="batchRedemptionBtn"', self.source)
        self.assertIn('id="batchRedemptionModal"', self.source)
        self.assertIn('$("batchRedemptionBtn").addEventListener("click", openBatchRedemptionModal);', self.source)
        self.assertIn("function openBatchRedemptionModal()", self.source)
        self.assertIn("function renderBatchRedemption()", self.source)
        self.assertIn('"/api/redblue/redemptions/batch"', self.source)
        self.assertIn("每条各生成一笔兑换", self.source)

    def test_entry_edit_shows_actual_source_and_scoring(self) -> None:
        self.assertIn("function entryEditSourceLabel(entry)", self.source)
        self.assertIn('return method ? base + "·" + method : base;', self.source)
        self.assertIn(
            '$("entrySource").innerHTML = \'<option value="\' + esc(entry.source || "manual") + \'">\' + esc(entryEditSourceLabel(entry)) + \'</option>\';',
            self.source,
        )

    def test_entry_edit_skips_invalid_duplicate_toggle(self) -> None:
        self.assertIn('id="entryDuplicateField"', self.source)
        self.assertIn(
            "var duplicateLocked = associationEntry || proxyLocked;",
            self.source,
        )
        self.assertIn(
            'if (!$("entryDuplicateField").classList.contains("hidden")) {\n      payload.duplicate = $("entryDuplicate").checked;\n    }',
            self.source,
        )
        self.assertIn("if (!editingId) {\n      payload.source = source;\n    }", self.source)


    def test_status_filter_groups_by_dimension(self) -> None:
        self.assertNotIn('<option value="normal">', self.source)
        self.assertNotIn(">正常<", self.source)
        self.assertNotIn("hideAbnormal", self.source)
        self.assertNotIn("hide_abnormal", self.source)
        self.assertIn('<optgroup label="投送状态">', self.source)
        self.assertIn('<optgroup label="订单状态">', self.source)
        self.assertIn('<optgroup label="异常">', self.source)
        self.assertIn('<option value="warning">身份待确认</option>', self.source)
        self.assertIn('<option value="duplicate">重复</option>', self.source)
        self.assertIn('id="includeDuplicate"', self.source)
    def test_redemption_modal_reuses_loaded_data(self) -> None:
        self.assertIn("function fullRedemptionView()", self.source)
        self.assertIn("function redemptionPayload()", self.source)
        self.assertIn("if (fullRedemptionView() && data && data.entries) {", self.source)
        self.assertIn("redemptionCache = null;", self.source)
        self.assertIn("正在加载兑换数据…", self.source)


if __name__ == "__main__":
    unittest.main()
