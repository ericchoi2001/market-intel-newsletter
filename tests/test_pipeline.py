"""Offline unit tests for the headless briefing pipeline (src/pipeline.py)."""

from __future__ import annotations

from pathlib import Path

from src.pipeline import PipelineResult, run_briefing_pipeline


def test_run_briefing_pipeline_offline_auto_resolves_ticker_and_builds_outputs(
    tmp_path: Path,
) -> None:
    result = run_briefing_pipeline(
        keyword="알루미늄",
        offline_demo_mode=True,
        output_dir=tmp_path,
    )

    assert isinstance(result, PipelineResult)
    assert result.keyword == "알루미늄"
    assert result.resolved_ticker == "ALI=F"
    assert "알루미늄" in result.resolved_price_name
    assert result.resolved_unit == "USD/ton"
    assert result.resolved_currency == "USD"
    assert result.ticker_note

    assert len(result.news_items) > 0
    assert result.price_analytics is not None
    assert result.price_analytics.latest_value > 0

    expected_chart = tmp_path / "latest_price_chart.png"
    assert result.chart_path == str(expected_chart)
    assert expected_chart.is_file()
    assert expected_chart.stat().st_size > 1000

    assert "알루미늄" in result.copilot_packet
    assert "[확정 수치 데이터" in result.copilot_packet
    assert "(요약 없음)" not in result.copilot_packet

    assert result.analysis_result is not None
    assert result.analysis_result.is_fallback is True
    assert len(result.analysis_result.top_news) > 0
    assert result.analysis_result.executive_summary


def test_run_briefing_pipeline_price_mode_none_skips_price_and_chart(
    tmp_path: Path,
) -> None:
    result = run_briefing_pipeline(
        keyword="알루미늄",
        price_mode="none",
        offline_demo_mode=True,
        output_dir=tmp_path,
    )

    assert result.resolved_ticker == ""
    assert result.price_analytics is None
    assert result.chart_path is None
    assert not (tmp_path / "latest_price_chart.png").exists()
    assert any("제외" in msg for msg in result.price_notices)

    assert len(result.news_items) > 0
    assert "연동된 가격 시계열 데이터가 없습니다" in result.copilot_packet
    assert result.analysis_result is not None
    assert result.analysis_result.is_fallback is True
    assert "정성 리스크 점검" in result.analysis_result.executive_summary
