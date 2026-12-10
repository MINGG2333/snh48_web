from website import redblue_ledger_api


def test_latest_redblue_guide_image_prefers_newest_date(tmp_path, monkeypatch):
    monkeypatch.setattr(redblue_ledger_api, "REDBLUE_GUIDE_DIR", tmp_path)
    (tmp_path / "红蓝大对决-业务图_最终交付_20261030.png").write_bytes(b"old")
    newest = tmp_path / "红蓝大对决-业务图_第一至三阶段通用_20261210.png"
    newest.write_bytes(b"new")
    (tmp_path / "红蓝大对决-业务图_未标日期.png").write_bytes(b"ignored")
    (tmp_path / "README.md").write_text("ignored", encoding="utf-8")

    assert redblue_ledger_api._latest_redblue_guide_image() == newest


def test_latest_redblue_guide_image_missing_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(redblue_ledger_api, "REDBLUE_GUIDE_DIR", tmp_path / "missing")

    assert redblue_ledger_api._latest_redblue_guide_image() is None
