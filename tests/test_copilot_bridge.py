"""Unit tests for the Copilot Agent Bridge module."""

from __future__ import annotations

import json
import re
from pathlib import Path

from src.copilot_bridge import (
    build_copilot_briefing_packet,
    build_fallback_analysis,
    parse_copilot_response,
    save_briefing_packet,
)
from src.models import NewsItem, PriceAnalytics


def _sample_news() -> list[NewsItem]:
    return [
        NewsItem(
            id="n1",
            title="알루미늄 국제 가격 주간 6.5% 급등…공급 차질 우려",
            source="한국경제",
            published_at="2026-11-25 09:00",
            url="https://news.example.com/aluminum-1",
            summary="주요 제련소 감산 영향으로 LME 알루미늄 가격이 급등했습니다.",
            keyword="알루미늄",
            score=0.95,
            selected=True,
            category="가격동향",
        ),
        NewsItem(
            id="n2",
            title="해상 운임 지수 2주 연속 반등, 원자재 수입 비용 부담",
            source="매일경제",
            published_at="2026-11-24 14:30",
            url="https://news.example.com/freight-2",
            summary="컨테이너 및 벌크 운임이 상승하며 수입 물류비가 확대되고 있습니다.",
            keyword="알루미늄",
            score=0.82,
            selected=True,
            category="물류",
        ),
        NewsItem(
            id="n3",
            title="선택 해제된 단순 단신 기사",
            source="기타매체",
            published_at="2026-11-23 10:00",
            url="https://news.example.com/ignored-3",
            summary="실무와 무관한 기사입니다.",
            keyword="알루미늄",
            score=0.20,
            selected=False,
            category="기타",
        ),
    ]


def _sample_analytics(alert_level: str = "CRITICAL") -> PriceAnalytics:
    return PriceAnalytics(
        name="알루미늄 선물",
        unit="USD/ton",
        currency="USD",
        source="yfinance",
        latest_date="2026-11-25",
        latest_value=2580.0,
        prev_value=2510.0,
        dod_pct=2.79,
        wow_pct=6.40,
        mom_pct=8.15,
        yoy_pct=12.30,
        ma_short=2520.5,
        ma_long=2450.0,
        min_value=2300.0,
        max_value=2600.0,
        alert_level=alert_level,  # type: ignore[arg-type]
        alert_reason="전주 대비 변동률 긴급 기준(+6.0%) 초과",
        triggered_rules=[
            "[RULE-01] 단기 급등락 긴급 점검: 전주 대비 +6.40%로 긴급 기준 초과",
            "[RULE-03] 중기 추세선(20일 이동평균) 상회",
        ],
    )


def test_build_copilot_briefing_packet_includes_analytics_and_selected_news_only() -> None:
    news = _sample_news()
    analytics = _sample_analytics()
    rules = {
        "price_thresholds": {
            "wow_warning_pct": 3.0,
            "wow_critical_pct": 6.0,
            "mom_warning_pct": 5.0,
            "mom_critical_pct": 10.0,
            "yoy_warning_pct": 10.0,
            "yoy_critical_pct": 20.0,
        },
        "moving_averages": {"short_window": 5, "long_window": 20},
    }

    packet = build_copilot_briefing_packet(
        keyword="알루미늄 캔 원자재",
        news_items=news,
        price_analytics=analytics,
        business_rules=rules,
        custom_instruction="캔 원가 영향 위주로 요약해 주세요.",
    )

    assert "알루미늄 캔 원자재" in packet
    assert "캔 원가 영향 위주로 요약해 주세요." in packet
    assert "[확정 수치 데이터 — 임의 재계산 금지]" in packet
    assert "2,580.00" in packet
    assert "+6.40%" in packet
    assert "CRITICAL" in packet
    assert "[RULE-01]" in packet
    assert "알루미늄 국제 가격 주간 6.5% 급등" in packet
    assert "해상 운임 지수 2주 연속 반등" in packet
    assert "선택 해제된 단순 단신 기사" not in packet
    assert "---COPILOT_JSON_START---" in packet
    assert "---COPILOT_JSON_END---" in packet


def test_build_copilot_briefing_packet_without_price_analytics() -> None:
    packet = build_copilot_briefing_packet(
        keyword="보리 맥아",
        news_items=_sample_news(),
        price_analytics=None,
    )
    assert "연동된 가격 시계열 데이터가 없습니다" in packet
    assert "보리 맥아" in packet


def test_save_briefing_packet_creates_sanitized_utf8_file(tmp_path: Path) -> None:
    nested_dir = tmp_path / "packets"
    saved = save_briefing_packet(
        packet_text="# 테스트 패킷\n내용",
        output_dir=nested_dir,
        keyword="알루미늄/원자재: 가격?!",
    )

    assert saved.exists()
    assert saved.parent == nested_dir
    assert re.match(r"^copilot_packet_알루미늄_원자재_가격_\d{8}_\d{6}\.md$", saved.name)
    assert saved.read_text(encoding="utf-8") == "# 테스트 패킷\n내용"


def test_parse_copilot_response_delimited_json_and_url_recovery() -> None:
    payload = {
        "executive_summary": "알루미늄 가격이 주간 +6.40% 급등했습니다.",
        "market_outlook": "단기 강세 압력이 지속될 전망입니다.",
        "top_news": [
            {
                "title": "알루미늄 국제 가격 주간 6.5% 급등…공급 차질 우려",
                "source": "한국경제",
                # url intentionally omitted to verify recovery from fallback_news
                "key_point": "제련소 감산으로 공급 부족 우려가 커졌습니다.",
                "business_impact": "캔 원자재 단가 상승 압력",
                "tag": "급등락",
            }
        ],
        "policy_checks": ["[RULE-01] 긴급 보고 대상"],
        "action_items": ["[구매팀] 공급사 협의 개시"],
    }
    raw = (
        "요청하신 분석 결과입니다.\n"
        "---COPILOT_JSON_START---\n"
        f"{json.dumps(payload, ensure_ascii=False, indent=2)}\n"
        "---COPILOT_JSON_END---\n"
    )

    result = parse_copilot_response(raw, fallback_news=_sample_news(), price_analytics=_sample_analytics())

    assert result.is_fallback is False
    assert result.raw_text == raw
    assert "주간 +6.40%" in result.executive_summary
    assert result.market_outlook == "단기 강세 압력이 지속될 전망입니다."
    assert len(result.top_news) == 1
    assert result.top_news[0].url == "https://news.example.com/aluminum-1"
    assert result.top_news[0].published_at == "2026-11-25 09:00"
    assert result.policy_checks == ["[RULE-01] 긴급 보고 대상"]
    assert result.action_items == ["[구매팀] 공급사 협의 개시"]


def test_parse_copilot_response_fenced_json() -> None:
    raw = """여기 분석 결과입니다:
```json
{
  "executive_summary": "핵심 요약 테스트",
  "market_outlook": "시장 전망 테스트",
  "top_news": [],
  "policy_checks": [],
  "action_items": ["[재무팀] 환헤지 점검"]
}
```
"""
    analytics = _sample_analytics()
    result = parse_copilot_response(raw, fallback_news=_sample_news(), price_analytics=analytics)

    assert result.is_fallback is False
    assert result.executive_summary == "핵심 요약 테스트"
    assert result.market_outlook == "시장 전망 테스트"
    # Empty top_news & policy_checks recover gracefully from fallback_news & analytics
    assert len(result.top_news) == 2
    assert len(result.policy_checks) == 2
    assert result.action_items == ["[재무팀] 환헤지 점검"]


def test_parse_copilot_response_markdown_sections() -> None:
    raw = """
## 핵심 요약
국제 알루미늄 시세가 단기 급등하며 원가 부담이 확대되고 있습니다.

## 시장 전망
20일 이동평균을 상회하는 흐름으로 단기 강세가 예상됩니다.

## 주요 뉴스
1. [알루미늄 국제 가격 주간 6.5% 급등…공급 차질 우려](https://news.example.com/aluminum-1)
   - 감산 이슈 확대. 시사점: 캔 조달 비용 상승 우려
2. 해상 운임 지수 2주 연속 반등, 원자재 수입 비용 부담

## 사내 규정 점검
- [RULE-01] 전주 대비 +6.40% 변동으로 긴급 보고 대상

## 액션 아이템
- [구매팀] 금주 내 공급사 단가 협의
- [원가팀] 월간 시뮬레이션 갱신
"""
    result = parse_copilot_response(raw, fallback_news=_sample_news(), price_analytics=_sample_analytics())

    assert result.is_fallback is False
    assert "단기 급등" in result.executive_summary
    assert "20일 이동평균" in result.market_outlook
    assert len(result.top_news) == 2
    assert result.top_news[0].url == "https://news.example.com/aluminum-1"
    assert result.top_news[0].business_impact == "캔 조달 비용 상승 우려"
    assert result.top_news[1].url == "https://news.example.com/freight-2"
    assert result.policy_checks == ["[RULE-01] 전주 대비 +6.40% 변동으로 긴급 보고 대상"]
    assert result.action_items == ["[구매팀] 금주 내 공급사 단가 협의", "[원가팀] 월간 시뮬레이션 갱신"]


def test_parse_copilot_response_messy_plain_text_never_crashes() -> None:
    raw = "죄송하지만 JSON 포맷 없이 평문으로 응답합니다.\n알루미늄 수급 불안이 계속되고 있습니다. {broken json"
    result = parse_copilot_response(raw, fallback_news=_sample_news(), price_analytics=_sample_analytics())

    assert result.is_fallback is False
    assert "알루미늄 수급 불안이 계속되고 있습니다." in result.executive_summary
    assert len(result.top_news) == 2  # selected fallback items
    assert len(result.policy_checks) == 2


def test_parse_copilot_response_empty_text_delegates_to_fallback() -> None:
    result = parse_copilot_response("   \n ", fallback_news=_sample_news(), price_analytics=_sample_analytics())

    assert result.is_fallback is True
    assert "CRITICAL" in result.executive_summary
    assert len(result.top_news) == 2


def test_build_fallback_analysis_deterministic() -> None:
    analytics = _sample_analytics(alert_level="CRITICAL")
    result = build_fallback_analysis("알루미늄", _sample_news(), analytics)

    assert result.is_fallback is True
    assert "2,580.00" in result.executive_summary
    assert "CRITICAL" in result.executive_summary
    assert "2,450.00" in result.market_outlook
    assert len(result.top_news) == 2
    assert result.top_news[0].url == "https://news.example.com/aluminum-1"
    assert len(result.policy_checks) == 2
    assert len(result.action_items) >= 2

    no_price_result = build_fallback_analysis("알루미늄", _sample_news(), None)
    assert no_price_result.is_fallback is True
    assert "정성 리스크 점검" in no_price_result.executive_summary
    assert len(no_price_result.policy_checks) == 1
