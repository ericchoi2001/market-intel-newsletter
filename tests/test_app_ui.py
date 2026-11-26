"""End-to-end Streamlit UI smoke tests using Streamlit AppTest (offline-safe)."""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

APP_PATH = Path(__file__).resolve().parent.parent / "app.py"


def test_full_four_step_offline_ui_flow() -> None:
    """Verify Step 1 (Collect) -> Step 2 (Curate) -> Step 3 (Analyze) -> Step 4 (Preview & EML)."""
    at = AppTest.from_file(APP_PATH, default_timeout=20)
    at.run()
    assert not at.exception, f"Initial render failed: {at.exception}"
    assert len(at.tabs) == 4

    # Step 1: Enable offline demo mode and run collection
    at.sidebar.checkbox[0].set_value(True).run()
    assert at.session_state["offline_demo_mode"] is True

    collect_btn = [b for b in at.button if "수집 실행" in b.label][0]
    collect_btn.click().run()
    assert not at.exception, f"Collect failed: {at.exception}"
    assert not at.error, f"Unexpected st.error on collect: {[e.value for e in at.error]}"
    assert len(at.session_state["news_items"]) > 0
    assert at.session_state["price_analytics"] is not None
    assert at.session_state["chart_path"] is not None
    assert len(at.session_state["copilot_packet"]) > 100

    # Step 3: Trigger local fallback summary (also verifies no widget-key conflicts on rerun)
    fallback_btn = [b for b in at.button if "기본 요약 자동 생성" in b.label][0]
    fallback_btn.click().run()
    assert not at.exception, f"Fallback analysis failed: {at.exception}"
    assert at.session_state["analysis_result"] is not None
    assert at.session_state["analysis_result"].is_fallback is True

    # Step 4: Export .eml file and confirm valid output
    eml_btn = [b for b in at.button if ".eml 파일 저장" in b.label][0]
    eml_btn.click().run()
    assert not at.exception, f"EML export failed: {at.exception}"
    assert at.session_state["last_dispatch_result"] is not None
    assert at.session_state["last_dispatch_result"].success is True
    assert at.session_state["eml_bytes"] is not None
    assert len(at.session_state["eml_bytes"]) > 500
