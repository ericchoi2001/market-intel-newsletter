"""End-to-end Streamlit UI smoke tests using Streamlit AppTest (offline-safe)."""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

APP_PATH = Path(__file__).resolve().parent.parent / "app.py"


def test_express_two_click_offline_ui_flow() -> None:
    """Verify 2-click express workflow: Step 1 collect+draft -> Step 4 preview & .eml export."""
    at = AppTest.from_file(APP_PATH, default_timeout=25)
    at.run()
    assert not at.exception, f"Initial render failed: {at.exception}"
    assert len(at.tabs) == 4

    # Step 1: Enable offline demo mode and run 1-click express collection + draft
    at.sidebar.checkbox[0].set_value(True).run()
    assert at.session_state["offline_demo_mode"] is True

    collect_btn = [b for b in at.button if "수집 & 기본 카드뉴스 한 번에 만들기" in b.label][0]
    collect_btn.click().run()
    assert not at.exception, f"Collect failed: {at.exception}"
    assert not at.error, f"Unexpected st.error on collect: {[e.value for e in at.error]}"
    assert len(at.session_state["news_items"]) > 0
    assert at.session_state["price_analytics"] is not None
    assert at.session_state["chart_path"] is not None
    assert len(at.session_state["copilot_packet"]) > 100
    assert at.session_state["analysis_result"] is not None
    assert at.session_state["analysis_result"].is_fallback is True

    # Jump straight to Step 4: Export .eml file without needing Step 3
    eml_btn = [b for b in at.button if ".eml 파일 저장" in b.label][0]
    eml_btn.click().run()
    assert not at.exception, f"EML export failed: {at.exception}"
    assert not at.error, f"Unexpected st.error on EML export: {[e.value for e in at.error]}"
    assert at.session_state["last_dispatch_result"] is not None
    assert at.session_state["last_dispatch_result"].success is True
    assert at.session_state["eml_bytes"] is not None
    assert len(at.session_state["eml_bytes"]) > 500


def test_copilot_json_paste_updates_analysis() -> None:
    """Verify pasting a valid Copilot JSON payload in Tab 3 updates analysis_result cleanly."""
    at = AppTest.from_file(APP_PATH, default_timeout=25)
    at.run()
    assert not at.exception, f"Initial render failed: {at.exception}"

    at.sidebar.checkbox[0].set_value(True).run()
    collect_btn = [b for b in at.button if "수집 & 기본 카드뉴스 한 번에 만들기" in b.label][0]
    collect_btn.click().run()
    assert not at.exception, f"Collect failed: {at.exception}"
    assert at.session_state["analysis_result"] is not None

    expected_summary = "알루미늄 선물 강세로 인해 캔 원자재 조달 원가 상승 리스크 점검이 필요합니다."
    copilot_payload = (
        "---COPILOT_JSON_START---\n"
        "{\n"
        f'  "executive_summary": "{expected_summary}",\n'
        '  "market_outlook": "단기 공급 차질 우려로 강보합세가 전망됩니다.",\n'
        '  "top_news": [\n'
        "    {\n"
        '      "title": "글로벌 알루미늄 공급망 점검",\n'
        '      "source": "테스트경제",\n'
        '      "key_point": "원재료 조달 단가 상승 압력 확대",\n'
        '      "business_impact": "2분기 캔 패키징 예산 재점검 필요",\n'
        '      "tag": "원자재"\n'
        "    }\n"
        "  ],\n"
        '  "policy_checks": ["사내 헷지 비율 기준(50~70%) 준수 여부 확인"],\n'
        '  "action_items": ["구매팀 주간 LME 알루미늄 모니터링 강화"]\n'
        "}\n"
        "---COPILOT_JSON_END---"
    )

    copilot_ta = [ta for ta in at.text_area if ta.key == "copilot_raw_input"][0]
    copilot_ta.set_value(copilot_payload).run()
    assert not at.exception, f"Setting copilot_raw_input failed: {at.exception}"

    apply_btn = [b for b in at.button if "Copilot 답변 반영하기" in b.label][0]
    apply_btn.click().run()
    assert not at.exception, f"Apply Copilot response failed: {at.exception}"
    assert not at.error, f"Unexpected st.error on Copilot apply: {[e.value for e in at.error]}"
    assert at.session_state["analysis_result"] is not None
    assert at.session_state["analysis_result"].is_fallback is False
    assert at.session_state["analysis_result"].executive_summary == expected_summary
