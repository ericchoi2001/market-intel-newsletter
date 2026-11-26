"""Headless end-to-end orchestration pipeline and CLI entrypoint."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import sys
from typing import Any, Optional

from src.analytics import analyze_price_series
from src.collectors import (
    collect_news,
    collect_price_series,
    deduplicate_and_rank_news,
    load_news_from_file,
    load_price_from_file,
)
from src.config_loader import PROJECT_ROOT, load_business_rules, load_settings
from src.copilot_bridge import (
    build_copilot_briefing_packet,
    build_fallback_analysis,
    save_briefing_packet,
)
from src.dispatcher import export_as_eml, parse_recipients
from src.models import (
    CopilotAnalysisResult,
    NewsletterPayload,
    NewsItem,
    PriceAnalytics,
    PriceSeries,
)
from src.renderer import generate_price_chart, render_newsletter_html, save_newsletter_html
from src.utils import now_kst

_VALID_PRICE_MODES = {"auto", "upload", "none"}


@dataclass
class PipelineResult:
    """Bundled outputs produced by a single briefing pipeline execution."""

    keyword: str
    resolved_ticker: str
    resolved_price_name: str
    resolved_unit: str
    resolved_currency: str
    ticker_note: str
    news_items: list[NewsItem]
    news_notices: list[str]
    price_analytics: Optional[PriceAnalytics]
    price_notices: list[str]
    chart_path: Optional[str]
    copilot_packet: str
    analysis_result: CopilotAnalysisResult


def _collect_pipeline_news(
    keyword: str,
    days: int,
    uploaded_news_file: Any,
    offline_demo_mode: bool,
    settings: dict[str, Any],
    rules: dict[str, Any],
) -> tuple[list[NewsItem], list[str]]:
    max_final = int(settings.get("news", {}).get("max_final_candidates", 15))

    if uploaded_news_file is not None:
        raw_news = load_news_from_file(uploaded_news_file, keyword=keyword)
        ranked = deduplicate_and_rank_news(
            raw_news,
            keyword=keyword,
            rules=rules,
            max_items=max_final,
        )
        file_label = getattr(uploaded_news_file, "name", None) or str(uploaded_news_file)
        notice = (
            f"사내 뉴스 파일({file_label})에서 {len(raw_news)}건을 불러와 "
            f"상위 {len(ranked)}건으로 정리했습니다."
        )
        return ranked, [notice]

    if offline_demo_mode:
        sample_news_path = PROJECT_ROOT / "sample_data" / "sample_news.csv"
        raw_news = load_news_from_file(sample_news_path, keyword=keyword)
        ranked = deduplicate_and_rank_news(
            raw_news,
            keyword=keyword,
            rules=rules,
            max_items=max_final,
        )
        notice = f"오프라인 데모 모드: 샘플 뉴스(sample_data/sample_news.csv) {len(ranked)}건을 불러왔습니다."
        return ranked, [notice]

    return collect_news(
        keyword=keyword,
        days=days,
        settings=settings,
        rules=rules,
        use_sample_fallback=True,
    )


def _collect_pipeline_price(
    price_mode: str,
    keyword: str,
    ticker: str,
    price_name: str,
    price_unit: str,
    price_currency: str,
    sample_csv: str,
    uploaded_price_file: Any,
    offline_demo_mode: bool,
    settings: dict[str, Any],
) -> tuple[Optional[PriceSeries], list[str]]:
    notices: list[str] = []
    display_name = price_name or keyword

    if price_mode == "none":
        notices.append("가격 데이터 제외 옵션이 선택되어 뉴스 중심 브리핑으로 구성합니다.")
        return None, notices

    if price_mode == "upload":
        if uploaded_price_file is None:
            notices.append("업로드된 사내 가격 파일이 없어 가격 분석 및 차트 생성을 건너뛰었습니다.")
            return None, notices
        series = load_price_from_file(
            uploaded_price_file,
            name=display_name,
            unit=price_unit,
            currency=price_currency,
        )
        file_label = getattr(uploaded_price_file, "name", None) or str(uploaded_price_file)
        notices.append(f"사내 가격 파일({file_label})에서 {len(series.points)}개 포인트를 불러왔습니다.")
        return series, notices

    if offline_demo_mode:
        fallback_csv = sample_csv or "sample_data/sample_price_aluminum.csv"
        series, collected_notices = collect_price_series(
            ticker="",
            name=display_name,
            unit=price_unit,
            currency=price_currency,
            sample_csv=fallback_csv,
            settings=settings,
        )
        if series is not None and ticker:
            series.ticker = ticker
        notices.append("오프라인 데모 모드: 외부 시세 API 호출을 건너뛰고 샘플 데이터를 사용합니다.")
        notices.extend(collected_notices)
        return series, notices

    series, collected_notices = collect_price_series(
        ticker=ticker,
        name=display_name,
        unit=price_unit,
        currency=price_currency,
        sample_csv=sample_csv or None,
        settings=settings,
    )
    notices.extend(collected_notices)
    return series, notices


def run_briefing_pipeline(
    keyword: str,
    days: int = 7,
    price_mode: str = "auto",
    ticker: str = "",
    price_name: str = "",
    price_unit: str = "",
    price_currency: str = "USD",
    sample_csv: str = "",
    uploaded_news_file: Any = None,
    uploaded_price_file: Any = None,
    offline_demo_mode: bool = False,
    custom_instruction: str = "",
    settings: dict[str, Any] | None = None,
    rules: dict[str, Any] | None = None,
    output_dir: str | Path | None = None,
) -> PipelineResult:
    """Execute data collection, price analytics, chart rendering, packet build, and fallback summary."""
    resolved_settings = settings if settings is not None else load_settings()
    resolved_rules = rules if rules is not None else load_business_rules()

    clean_keyword = (keyword or "").strip() or "시장 동향"
    mode = (price_mode or "auto").strip().lower()
    if mode not in _VALID_PRICE_MODES:
        raise ValueError(f"지원하지 않는 price_mode입니다: {price_mode!r} (auto/upload/none 중 선택)")

    resolved_output_dir = (
        Path(output_dir)
        if output_dir is not None
        else PROJECT_ROOT / str(resolved_settings.get("app", {}).get("output_dir", "output"))
    )

    resolved_ticker = (ticker or "").strip()
    resolved_price_name = (price_name or "").strip()
    resolved_unit = (price_unit or "").strip()
    resolved_currency = (price_currency or "").strip() or "USD"
    resolved_sample_csv = (sample_csv or "").strip()
    ticker_note = ""
    auto_resolve_notice = ""

    if mode == "auto" and not resolved_ticker:
        from src.collectors.ticker_resolver import resolve_keyword_to_tickers

        candidates = resolve_keyword_to_tickers(
            clean_keyword,
            allow_live_search=not offline_demo_mode,
        )
        if candidates:
            best = candidates[0]
            resolved_ticker = best.ticker.strip()
            if not resolved_price_name:
                resolved_price_name = best.name.strip()
            if not resolved_unit:
                resolved_unit = best.unit.strip()
            if best.currency:
                resolved_currency = best.currency.strip()
            if not resolved_sample_csv and best.sample_csv:
                resolved_sample_csv = best.sample_csv.strip()
            ticker_note = best.note.strip() if best.note else ""
            auto_resolve_notice = (
                f"키워드 '{clean_keyword}'에서 시세 티커 '{resolved_ticker}' "
                f"({resolved_price_name or resolved_ticker})를 자동 매칭했습니다."
            )

    if mode != "none" and not resolved_price_name:
        resolved_price_name = clean_keyword

    news_items, news_notices = _collect_pipeline_news(
        keyword=clean_keyword,
        days=days,
        uploaded_news_file=uploaded_news_file,
        offline_demo_mode=offline_demo_mode,
        settings=resolved_settings,
        rules=resolved_rules,
    )

    price_series, price_notices = _collect_pipeline_price(
        price_mode=mode,
        keyword=clean_keyword,
        ticker=resolved_ticker,
        price_name=resolved_price_name,
        price_unit=resolved_unit,
        price_currency=resolved_currency,
        sample_csv=resolved_sample_csv,
        uploaded_price_file=uploaded_price_file,
        offline_demo_mode=offline_demo_mode,
        settings=resolved_settings,
    )
    if auto_resolve_notice:
        price_notices.insert(0, auto_resolve_notice)

    price_analytics: Optional[PriceAnalytics] = None
    chart_path: Optional[str] = None
    if price_series is not None and price_series.points:
        price_analytics = analyze_price_series(price_series, rules=resolved_rules)
        resolved_output_dir.mkdir(parents=True, exist_ok=True)
        chart_out = resolved_output_dir / "latest_price_chart.png"
        generate_price_chart(price_analytics, chart_out)
        chart_path = str(chart_out)

    copilot_packet = build_copilot_briefing_packet(
        keyword=clean_keyword,
        news_items=news_items,
        price_analytics=price_analytics,
        business_rules=resolved_rules,
        custom_instruction=custom_instruction,
    )

    analysis_result = build_fallback_analysis(
        keyword=clean_keyword,
        news_items=news_items,
        price_analytics=price_analytics,
    )

    return PipelineResult(
        keyword=clean_keyword,
        resolved_ticker=resolved_ticker,
        resolved_price_name=resolved_price_name,
        resolved_unit=resolved_unit,
        resolved_currency=resolved_currency,
        ticker_note=ticker_note,
        news_items=news_items,
        news_notices=news_notices,
        price_analytics=price_analytics,
        price_notices=price_notices,
        chart_path=chart_path,
        copilot_packet=copilot_packet,
        analysis_result=analysis_result,
    )


def _format_subject(template: str, keyword: str, issue_date: str) -> str:
    try:
        return template.format(keyword=keyword, issue_date=issue_date)
    except Exception:
        return f"[마켓 브리핑] {keyword} 주요 뉴스 & 가격 트렌드 ({issue_date})"


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.pipeline",
        description="사내 마켓 인텔리전스 브리핑 자동 실행 파이프라인 (CLI)",
    )
    parser.add_argument(
        "--keyword",
        "-k",
        required=True,
        help="분석할 시장/원자재 키워드 (예: '알루미늄')",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=7,
        help="뉴스 수집 기간 (일, 기본값: 7)",
    )
    parser.add_argument(
        "--price-mode",
        choices=sorted(_VALID_PRICE_MODES),
        default="auto",
        help="가격 데이터 소스 모드 (auto | upload | none, 기본값: auto)",
    )
    parser.add_argument(
        "--ticker",
        default="",
        help="수동 지정 Yahoo Finance 티커 (미지정 시 키워드 기반 자동 매칭)",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="오프라인 데모 모드 (외부 네트워크 호출 없이 샘플 데이터 사용)",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="결과물 저장 디렉터리 (미지정 시 settings.yaml의 app.output_dir 사용)",
    )
    parser.add_argument(
        "--save-packet",
        action="store_true",
        help="Copilot 브리핑 패킷(.md)을 output 디렉터리에 저장",
    )
    parser.add_argument(
        "--export-html",
        action="store_true",
        help="렌더링된 카드뉴스 HTML 파일을 output 디렉터리에 저장",
    )
    parser.add_argument(
        "--export-eml",
        action="store_true",
        help="렌더링된 카드뉴스를 Outlook용 .eml 초안으로 내보내기",
    )
    parser.add_argument(
        "--to",
        default="",
        help="수신자 이메일 주소 (세미콜론 또는 쉼표 구분)",
    )
    parser.add_argument(
        "--cc",
        default="",
        help="참조(CC) 이메일 주소 (세미콜론 또는 쉼표 구분)",
    )
    parser.add_argument(
        "--subject",
        default="",
        help="메일 제목 (미지정 시 기본 템플릿 사용)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for headless/scheduled briefing runs."""
    parser = _build_cli_parser()
    args = parser.parse_args(argv)

    settings = load_settings()
    rules = load_business_rules()
    out_dir = (
        Path(args.output_dir)
        if args.output_dir
        else PROJECT_ROOT / str(settings.get("app", {}).get("output_dir", "output"))
    )

    result = run_briefing_pipeline(
        keyword=args.keyword,
        days=args.days,
        price_mode=args.price_mode,
        ticker=args.ticker,
        offline_demo_mode=args.offline,
        settings=settings,
        rules=rules,
        output_dir=out_dir,
    )

    print(f"[완료] 키워드: {result.keyword}")
    print(f" - 뉴스 수집: {len(result.news_items)}건")
    if result.price_analytics is not None:
        print(
            f" - 가격 지표: {result.price_analytics.name} "
            f"({result.resolved_ticker or 'N/A'}) | "
            f"최신가 {result.price_analytics.latest_value:,.2f} {result.price_analytics.unit} | "
            f"경보 {result.price_analytics.alert_level}"
        )
    else:
        print(" - 가격 지표: 미연동")
    if result.chart_path:
        print(f" - 차트 저장: {result.chart_path}")

    if args.save_packet:
        packet_path = save_briefing_packet(result.copilot_packet, out_dir, result.keyword)
        print(f" - Copilot 패킷 저장: {packet_path}")

    if args.export_html or args.export_eml:
        issue_date = now_kst().strftime("%Y-%m-%d")
        subject_tpl = str(
            settings.get("outlook", {}).get(
                "default_subject_template",
                "[마켓 브리핑] {keyword} 주요 뉴스 & 가격 트렌드 ({issue_date})",
            )
        )
        subject = args.subject.strip() or _format_subject(subject_tpl, result.keyword, issue_date)
        app_cfg = settings.get("app", {})
        payload = NewsletterPayload(
            title=subject,
            subtitle=f"{result.keyword} 주간·수시 마켓 인텔리전스 브리핑",
            issue_date=issue_date,
            keyword=result.keyword,
            author=str(app_cfg.get("default_author", "실무 담당자")),
            organization=str(app_cfg.get("organization", "Market Intelligence Team")),
            analysis=result.analysis_result,
            price_analytics=result.price_analytics,
            chart_image_path=result.chart_path,
        )

        if args.export_html:
            html_standalone = render_newsletter_html(payload, inline_base64_image=True)
            html_path = save_newsletter_html(html_standalone, out_dir, result.keyword)
            print(f" - HTML 저장: {html_path}")

        if args.export_eml:
            html_cid = render_newsletter_html(payload, inline_base64_image=False)
            dispatch_res = export_as_eml(
                subject=subject,
                html_body=html_cid,
                to_list=parse_recipients(args.to),
                cc_list=parse_recipients(args.cc),
                chart_image_path=result.chart_path,
                chart_cid=payload.chart_cid,
                output_dir=out_dir,
            )
            print(f" - EML 내보내기: {dispatch_res.message}")
            if not dispatch_res.success:
                return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
