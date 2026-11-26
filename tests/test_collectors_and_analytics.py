"""Offline-safe unit tests for Phase 1 collectors and price analytics."""

from __future__ import annotations

import io
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from src.analytics import analyze_price_series
from src.collectors import (
    collect_news,
    collect_price_series,
    deduplicate_and_rank_news,
    fetch_google_news_rss,
    fetch_naver_news_api,
    fetch_yfinance_series,
    load_news_from_file,
    load_price_from_file,
    match_catalog_tickers,
    resolve_keyword_to_tickers,
)
from src.config_loader import PROJECT_ROOT, load_business_rules
from src.models import NewsItem, PricePoint, PriceSeries
from src.utils import now_kst


# ---------------------------------------------------------------------------
# News collector tests
# ---------------------------------------------------------------------------


def test_fetch_google_news_rss_parses_html_and_source() -> None:
    rss_xml = """<?xml version="1.0" encoding="UTF-8" ?>
    <rss version="2.0">
      <channel>
        <item>
          <title>알루미늄 가격 급등세 지속 - 한국경제</title>
          <link>https://example.com/g/1</link>
          <pubDate>Thu, 26 Nov 2026 09:00:00 +0900</pubDate>
          <description>&lt;b&gt;알루미늄&lt;/b&gt; 선물 상승 &amp;amp; 공급 차질</description>
          <source url="https://hankyung.com">한국경제</source>
        </item>
      </channel>
    </rss>""".encode("utf-8")

    mock_resp = MagicMock()
    mock_resp.content = rss_xml
    mock_resp.raise_for_status.return_value = None

    with patch("src.collectors.news_collector.requests.get", return_value=mock_resp) as mock_get:
        items = fetch_google_news_rss("알루미늄 가격", days=7, settings={"network": {"ssl_verify": False}})

    assert mock_get.called
    assert mock_get.call_args.kwargs["verify"] is False
    assert len(items) == 1
    item = items[0]
    assert item.title == "알루미늄 가격 급등세 지속"
    assert item.source == "한국경제"
    assert item.summary == "알루미늄 선물 상승 & 공급 차질"
    assert len(item.id) == 12
    assert item.published_at.startswith("2026-11-26")


def test_fetch_naver_news_api_requires_credentials_and_cleans_tags() -> None:
    assert fetch_naver_news_api("알루미늄", settings={}) == []

    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {
        "items": [
            {
                "title": "&lt;b&gt;알루미늄&lt;/b&gt; 캔 원가 상승 &amp; 전망",
                "originallink": "https://www.mk.co.kr/news/123",
                "link": "https://news.naver.com/123",
                "description": "<b>원자재</b> 가격 급등",
                "pubDate": "Thu, 26 Nov 2026 10:30:00 +0900",
            }
        ]
    }
    settings = {"news": {"naver_client_id": "cid", "naver_client_secret": "csec"}}
    with patch("src.collectors.news_collector.requests.get", return_value=mock_resp):
        items = fetch_naver_news_api("알루미늄", max_items=10, settings=settings)

    assert len(items) == 1
    assert "<b>" not in items[0].title
    assert "<b>" not in items[0].summary
    assert items[0].source == "매일경제"


def test_google_news_rss_converts_utc_to_kst_and_strips_redundant_summary() -> None:
    rss_xml = """<?xml version="1.0" encoding="UTF-8" ?>
    <rss version="2.0">
      <channel>
        <item>
          <title>보리 국제 시세 보합세 - 매일경제</title>
          <link>https://example.com/g/2</link>
          <pubDate>Thu, 26 Nov 2026 00:15:00 +0000</pubDate>
          <description>보리 국제 시세 보합세 매일경제</description>
          <source url="https://mk.co.kr">매일경제</source>
        </item>
      </channel>
    </rss>""".encode("utf-8")

    mock_resp = MagicMock()
    mock_resp.content = rss_xml
    mock_resp.raise_for_status.return_value = None

    with patch("src.collectors.news_collector.requests.get", return_value=mock_resp):
        items = fetch_google_news_rss("보리", days=7)

    assert len(items) == 1
    assert items[0].published_at == "2026-11-26 09:15"
    assert items[0].summary == ""


def test_fetch_naver_news_api_maps_press_names_and_filters_by_days() -> None:
    fresh_pub = (now_kst() - timedelta(days=1)).strftime("%a, %d %b %Y %H:%M:%S +0900")
    stale_pub = (now_kst() - timedelta(days=10)).strftime("%a, %d %b %Y %H:%M:%S +0900")

    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {
        "items": [
            {
                "title": "알루미늄 수급 점검",
                "originallink": "https://www.hankyung.com/economy/1",
                "link": "https://news.naver.com/1",
                "description": "최신 기사",
                "pubDate": fresh_pub,
            },
            {
                "title": "조선비즈 환율 전망",
                "originallink": "https://biz.chosun.com/stock/2",
                "link": "https://news.naver.com/2",
                "description": "최신 기사2",
                "pubDate": fresh_pub,
            },
            {
                "title": "오래된 기사",
                "originallink": "https://www.yna.co.kr/view/3",
                "link": "https://news.naver.com/3",
                "description": "기간 초과",
                "pubDate": stale_pub,
            },
        ]
    }
    settings = {"news": {"naver_client_id": "cid", "naver_client_secret": "csec"}}
    with patch("src.collectors.news_collector.requests.get", return_value=mock_resp):
        items = fetch_naver_news_api("알루미늄", max_items=10, settings=settings, days=7)

    assert [item.source for item in items] == ["한국경제", "조선비즈"]
    assert all(item.title != "오래된 기사" for item in items)


def test_load_news_from_sample_csv_and_korean_uploaded_files() -> None:
    sample_items = load_news_from_file(PROJECT_ROOT / "sample_data" / "sample_news.csv", keyword="알루미늄")
    assert len(sample_items) == 5
    assert sample_items[0].source == "한국경제"

    # Korean-column CSV upload via BytesIO
    csv_buf = io.BytesIO(
        "제목,언론사,날짜,링크,요약\n원달러 환율 상승,연합뉴스,2026-11-26 08:00,https://example.com/fx,수입 원가 압박\n".encode(
            "utf-8-sig"
        )
    )
    csv_buf.name = "custom_news.csv"
    csv_items = load_news_from_file(csv_buf, keyword="환율")
    assert len(csv_items) == 1
    assert csv_items[0].title == "원달러 환율 상승"
    assert csv_items[0].source == "연합뉴스"

    # Excel (.xlsx) upload via BytesIO
    xlsx_buf = io.BytesIO()
    pd.DataFrame(
        [{"제목": "맥아 보리 수급 점검", "출처": "매일경제", "일자": "2026-11-25", "링크": "https://example.com/grain"}]
    ).to_excel(xlsx_buf, index=False, engine="openpyxl")
    xlsx_buf.name = "news.xlsx"
    xlsx_items = load_news_from_file(xlsx_buf, keyword="보리")
    assert len(xlsx_items) == 1
    assert xlsx_items[0].source == "매일경제"


def test_deduplicate_and_rank_news_filters_similar_and_boosts_trusted() -> None:
    now = datetime.now()
    fresh = (now - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")
    old = (now - timedelta(days=10)).strftime("%Y-%m-%d %H:%M")

    rules = load_business_rules()
    candidates = [
        NewsItem(
            id="1",
            title="알루미늄 가격 급등 전망 원자재 수급 우려",
            source="블로그",
            published_at=old,
            url="https://example.com/1",
        ),
        NewsItem(
            id="2",
            title="알루미늄 가격 급등 전망 원자재 수급 우려 확산",  # near-duplicate of #1/#3
            source="연합뉴스",
            published_at=fresh,
            url="https://example.com/2",
        ),
        NewsItem(
            id="3",
            title="전혀 다른 맥아 보리 작황 보고서",
            source="기타매체",
            published_at=old,
            url="https://example.com/3",
        ),
    ]

    ranked = deduplicate_and_rank_news(candidates, keyword="알루미늄 가격", rules=rules, max_items=10)
    titles = [item.title for item in ranked]
    assert len(ranked) == 2
    assert ranked[0].id == "2"  # fresh + trusted source kept over older near-duplicate #1
    assert "전혀 다른 맥아 보리 작황 보고서" in titles


def test_collect_news_falls_back_to_sample_on_network_error() -> None:
    with patch("src.collectors.news_collector.fetch_google_news_rss", side_effect=OSError("SSL blocked")):
        items, notices = collect_news(
            keyword="알루미늄",
            settings={"news": {"max_items_per_source": 10, "max_final_candidates": 3}},
            use_sample_fallback=True,
        )

    assert len(items) == 3
    assert any("실패" in msg for msg in notices)
    assert any("샘플" in msg for msg in notices)


# ---------------------------------------------------------------------------
# Price collector tests
# ---------------------------------------------------------------------------


def test_fetch_yfinance_series_sorts_and_rounds() -> None:
    df = pd.DataFrame(
        {"Close": [2510.12345, 2490.5]},
        index=pd.to_datetime(["2026-11-26", "2026-11-25"]),
    )
    mock_ticker = MagicMock()
    mock_ticker.history.return_value = df

    with patch("src.collectors.price_collector.yf.Ticker", return_value=mock_ticker):
        series = fetch_yfinance_series("ALI=F", "알루미늄", "USD/ton", "USD")

    assert series.ticker == "ALI=F"
    assert [p.date for p in series.points] == ["2026-11-25", "2026-11-26"]
    assert series.points[1].value == 2510.1235


def test_load_price_from_sample_and_uploaded_files() -> None:
    sample_series = load_price_from_file(
        PROJECT_ROOT / "sample_data" / "sample_price_aluminum.csv",
        name="알루미늄",
        unit="USD/ton",
        currency="USD",
    )
    assert len(sample_series.points) == 45
    assert sample_series.points[0].date == "2026-09-25"
    assert sample_series.points[-1].date == "2026-11-26"

    # Korean-column CSV with comma-separated numeric strings & unsorted dates
    csv_buf = io.BytesIO(
        "날짜,단가\n2026-11-26,\"1,420.50\"\n2026-11-25,\"1,410.00\"\nbad-date,100\n".encode("utf-8-sig")
    )
    csv_buf.name = "fx.csv"
    fx_series = load_price_from_file(csv_buf, name="환율", unit="KRW", currency="KRW")
    assert len(fx_series.points) == 2
    assert fx_series.points[0].value == 1410.0
    assert fx_series.points[1].value == 1420.5

    # Excel upload
    xlsx_buf = io.BytesIO()
    pd.DataFrame([{"기준일": "2026-11-24", "종가": 500.25}]).to_excel(xlsx_buf, index=False, engine="openpyxl")
    xlsx_buf.name = "prices.xlsx"
    xlsx_series = load_price_from_file(xlsx_buf)
    assert len(xlsx_series.points) == 1
    assert xlsx_series.points[0].value == 500.25


def test_collect_price_series_falls_back_gracefully() -> None:
    with patch("src.collectors.price_collector.fetch_yfinance_series", side_effect=RuntimeError("timeout")):
        series, notices = collect_price_series(
            ticker="ALI=F",
            name="알루미늄 선물",
            unit="USD/ton",
            currency="USD",
            sample_csv="sample_data/sample_price_aluminum.csv",
        )

    assert series is not None
    assert len(series.points) == 45
    assert any("실패" in msg for msg in notices)
    assert any("샘플" in msg for msg in notices)


# ---------------------------------------------------------------------------
# Price analytics tests
# ---------------------------------------------------------------------------


def test_analyze_price_series_raises_on_empty() -> None:
    empty = PriceSeries(name="빈 시리즈", unit="USD", currency="USD", source="test", points=[])
    with pytest.raises(ValueError):
        analyze_price_series(empty)


def test_analyze_price_series_computes_metrics_and_triggers_rules() -> None:
    rules = load_business_rules()
    rules = {
        **rules,
        "policy_rules": [
            *rules.get("policy_rules", []),
            {
                "id": "RULE-05",
                "condition": "yoy_abs_gte_warning",
                "title": "연간 원가 구조 점검",
                "description": "전년 대비 변동률 주의 기준 초과",
            },
        ],
    }

    # Build 30 daily points ending 2026-11-26 plus 1 point 365 days earlier
    base_date = datetime(2026, 10, 28)
    points = [PricePoint(date="2025-11-26", value=95.0)]
    for i in range(30):
        d = (base_date + timedelta(days=i)).strftime("%Y-%m-%d")
        val = 100.0
        if i == 28:
            val = 108.0
        elif i == 29:
            val = 115.0  # +15% vs 1 week ago (100), +15% MoM (2026-10-29=100), +21.05% YoY (95), above MA20
        points.append(PricePoint(date=d, value=val))

    # Shuffle input to confirm sorting
    shuffled = list(reversed(points))
    series = PriceSeries(name="테스트 품목", unit="USD/ton", currency="USD", source="unit-test", points=shuffled)

    analytics = analyze_price_series(series, rules=rules)

    assert analytics.latest_date == "2026-11-26"
    assert analytics.latest_value == 115.0
    assert analytics.prev_value == 108.0
    assert analytics.dod_pct == round(((115.0 - 108.0) / 108.0) * 100.0, 2)
    assert analytics.wow_pct == 15.0
    assert analytics.mom_pct == 15.0
    assert analytics.yoy_pct == round(((115.0 - 95.0) / 95.0) * 100.0, 2)
    assert analytics.ma_short is not None
    assert analytics.ma_long is not None
    assert analytics.min_value == 95.0
    assert analytics.max_value == 115.0
    assert analytics.alert_level == "CRITICAL"
    assert "긴급" in analytics.alert_reason

    rule_ids = [r.split("]")[0].lstrip("[") for r in analytics.triggered_rules]
    assert "RULE-01" in rule_ids  # wow_abs_gte_critical
    assert "RULE-02" in rule_ids  # mom_abs_gte_warning
    assert "RULE-03" in rule_ids  # above_ma_long
    assert "RULE-05" in rule_ids  # yoy_abs_gte_warning
    assert "RULE-04" not in rule_ids


def test_analyze_price_series_warning_and_normal_states() -> None:
    rules = load_business_rules()
    base_date = datetime(2026, 11, 1)

    # Normal series (flat 100.0)
    normal_points = [
        PricePoint(date=(base_date + timedelta(days=i)).strftime("%Y-%m-%d"), value=100.0)
        for i in range(25)
    ]
    normal_res = analyze_price_series(
        PriceSeries(name="안정 품목", unit="KRW", currency="KRW", source="test", points=normal_points),
        rules=rules,
    )
    assert normal_res.alert_level == "NORMAL"
    assert normal_res.alert_reason == "정상 범위 내 변동"
    assert normal_res.triggered_rules == []

    # Warning series (drops 4% WoW -> WARNING & below MA20)
    warn_points = [
        PricePoint(date=(base_date + timedelta(days=i)).strftime("%Y-%m-%d"), value=100.0)
        for i in range(24)
    ]
    warn_points.append(PricePoint(date=(base_date + timedelta(days=24)).strftime("%Y-%m-%d"), value=96.0))
    warn_res = analyze_price_series(
        PriceSeries(name="하락 품목", unit="KRW", currency="KRW", source="test", points=warn_points),
        rules=rules,
    )
    assert warn_res.alert_level == "WARNING"
    assert warn_res.wow_pct == -4.0
    assert any(r.startswith("[RULE-04]") for r in warn_res.triggered_rules)


# ---------------------------------------------------------------------------
# Ticker resolver tests
# ---------------------------------------------------------------------------


def test_match_catalog_tickers_resolves_aluminum_and_barley() -> None:
    aluminum = match_catalog_tickers("알루미늄")
    assert aluminum
    assert aluminum[0].ticker == "ALI=F"
    assert aluminum[0].match_type == "catalog"

    barley = match_catalog_tickers("보리")
    assert barley
    assert barley[0].ticker == "ZW=F"
    assert barley[0].match_type == "catalog"

    # Single-char exact alias ("금") should match GC=F without noisy substring matches
    gold = match_catalog_tickers("금")
    assert gold
    assert gold[0].ticker == "GC=F"


def test_resolve_keyword_to_tickers_falls_back_to_yahoo_search() -> None:
    mock_search = MagicMock()
    mock_search.quotes = [
        {
            "symbol": "ZN=F",
            "shortname": "Zinc Futures",
            "quoteType": "FUTURE",
            "exchange": "CMX",
            "currency": "USD",
        }
    ]

    with patch("src.collectors.ticker_resolver.yf.Search", return_value=mock_search) as search_cls:
        candidates = resolve_keyword_to_tickers(
            "아연선물특수키워드",
            allow_live_search=True,
            settings={"network": {"https_proxy": "http://proxy.corp:8080"}},
            max_results=3,
        )

    assert search_cls.called
    assert len(candidates) == 1
    assert candidates[0].ticker == "ZN=F"
    assert candidates[0].name == "Zinc Futures"
    assert candidates[0].match_type == "yahoo_search"
    assert candidates[0].currency == "USD"
