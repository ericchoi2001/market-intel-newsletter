"""Unit tests for Phase 3 chart generator and Outlook HTML renderer."""

from __future__ import annotations

from pathlib import Path
import re

from src.models import (
    CopilotAnalysisResult,
    CuratedNewsSummary,
    NewsletterPayload,
    PriceAnalytics,
    PricePoint,
)
from src.renderer import generate_price_chart, render_newsletter_html, save_newsletter_html


def _sample_analytics(alert_level: str = "WARNING") -> PriceAnalytics:
    return PriceAnalytics(
        name="LME Aluminum",
        unit="USD/MT",
        currency="USD",
        source="LME",
        latest_date="2026-11-26",
        latest_value=2640.5,
        prev_value=2580.0,
        dod_pct=2.34,
        wow_pct=4.25,
        mom_pct=-1.10,
        yoy_pct=8.40,
        ma_short=2590.0,
        ma_long=2520.0,
        min_value=2480.0,
        max_value=2660.0,
        alert_level=alert_level,  # type: ignore[arg-type]
        alert_reason="단기 이동평균 대비 +1.95% 상승 및 주간 변동률 임계치 도달",
        triggered_rules=["WEEKLY_SPIKE_WARNING"],
        points=[
            PricePoint(date="2026-11-01", value=2480.0),
            PricePoint(date="2026-11-08", value=2535.0),
            PricePoint(date="2026-11-15", value=2560.0),
            PricePoint(date="2026-11-22", value=2580.0),
            PricePoint(date="2026-11-26", value=2640.5),
        ],
    )


def _sample_payload(chart_path: Path | None, is_fallback: bool = False) -> NewsletterPayload:
    analysis = CopilotAnalysisResult(
        executive_summary="알루미늄 국제 시세가 전주 대비 4.25% 반등하며 단기 변동성이 확대되었습니다.",
        market_outlook="동절기 전력비 상승과 재고 감소 영향으로 단기 강보합 흐름이 예상됩니다.",
        top_news=[
            CuratedNewsSummary(
                title="LME 알루미늄 재고 3주 연속 감소, 공급 타이트 우려",
                source="Reuters",
                url="https://example.com/news/1",
                published_at="2026-11-26",
                key_point="글로벌 창고 재고 감소로 현물 프리미엄이 확대되고 있습니다.",
                business_impact="캔 원판 및 패키징 원가 상승 압력에 대비한 선구매 검토가 필요합니다.",
                tag="공급망",
            ),
            CuratedNewsSummary(
                title="국내 맥주 캔 패키징 업계 4분기 원가 모니터링 강화",
                source="한국경제",
                url="",
                published_at="2026-11-25",
                key_point="주요 식음료 제조사들이 헤징 비율 상향을 논의 중입니다.",
                business_impact="조달팀 헤징 가이드라인 기준 재점검 권고",
                tag="업계동향",
            ),
        ],
        policy_checks=[
            "원자재 주간 변동률 ±3% 초과 시 구매위원회 보고 규정 확인",
            "안전재고 30일 이상 유지 여부 점검",
        ],
        action_items=[
            "12월 알루미늄 캔 원판 발주 물량 단가 확정 협의",
            "헤징 포지션 비율 상향안 재무팀 공유",
        ],
        is_fallback=is_fallback,
    )
    return NewsletterPayload(
        title="알루미늄 시장 인텔리전스 브리핑",
        subtitle="주간 원자재 가격 변동 및 공급망 핵심 동향",
        issue_date="2026-11-26",
        keyword="알루미늄 캔 원가",
        author="구매전략팀 AI Assistant",
        organization="OB맥주 구매전략실",
        analysis=analysis,
        price_analytics=_sample_analytics(),
        chart_image_path=str(chart_path) if chart_path else None,
        chart_cid="price_trend_chart",
    )


def test_generate_price_chart_creates_valid_png(tmp_path: Path) -> None:
    analytics = _sample_analytics("CRITICAL")
    out_file = tmp_path / "charts" / "lme_aluminum.png"

    result = generate_price_chart(analytics, out_file)

    assert result == out_file
    assert result.is_file()
    data = result.read_bytes()
    assert len(data) > 1000
    assert data[:8] == b"\x89PNG\r\n\x1a\n"


def test_generate_price_chart_handles_single_point_without_ma(tmp_path: Path) -> None:
    analytics = PriceAnalytics(
        name="Wheat",
        unit="USD/bu",
        currency="USD",
        source="CBOT",
        latest_date="2026-11-26",
        latest_value=550.0,
        min_value=550.0,
        max_value=550.0,
        alert_level="NORMAL",
        points=[],
    )
    out_file = tmp_path / "single.png"

    result = generate_price_chart(analytics, out_file)

    assert result.is_file()
    assert result.stat().st_size > 0


def test_render_newsletter_html_cid_and_base64_modes(tmp_path: Path) -> None:
    chart_path = generate_price_chart(_sample_analytics(), tmp_path / "chart.png")
    payload = _sample_payload(chart_path, is_fallback=True)

    html_cid = render_newsletter_html(payload, inline_base64_image=False)
    html_b64 = render_newsletter_html(payload, inline_base64_image=True)

    assert "cid:price_trend_chart" in html_cid
    assert "data:image/png;base64," not in html_cid

    assert "data:image/png;base64," in html_b64
    assert "cid:price_trend_chart" not in html_b64

    for html in (html_cid, html_b64):
        lower = html.lower()
        assert "display: flex" not in lower
        assert "display:flex" not in lower
        assert "display: grid" not in lower
        assert "display:grid" not in lower
        assert "<script" not in lower
        assert "var(--" not in lower
        assert 'width="680"' in html
        assert "알루미늄 시장 인텔리전스 브리핑" in html
        assert "+4.25%" in html
        assert "-1.10%" in html
        assert "주의" in html
        assert "비즈니스 시사점" in html
        assert "로컬 요약 모드" in html


def test_save_newsletter_html_writes_utf8_file(tmp_path: Path) -> None:
    payload = _sample_payload(None)
    html = render_newsletter_html(payload)

    saved = save_newsletter_html(html, tmp_path / "out", "알루미늄 / 캔 원가")

    assert saved.is_file()
    assert re.match(r"^newsletter_알루미늄_캔_원가_\d{8}_\d{6}\.html$", saved.name)
    assert "알루미늄 시장 인텔리전스 브리핑" in saved.read_text(encoding="utf-8")
