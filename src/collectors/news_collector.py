"""News collectors (Google News RSS, Naver Search API, CSV/Excel upload) and ranker."""

from __future__ import annotations

import difflib
import hashlib
import html
import math
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlparse

import feedparser
import pandas as pd
import requests

from src.config_loader import (
    PROJECT_ROOT,
    get_requests_kwargs,
    load_business_rules,
    load_settings,
)
from src.models import NewsItem
from src.utils import now_kst, read_tabular_file, to_kst_naive

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")

_NAVER_DOMAIN_PRESS_MAP: dict[str, str] = {
    "hankyung.com": "한국경제",
    "mk.co.kr": "매일경제",
    "yna.co.kr": "연합뉴스",
    "sedaily.com": "서울경제",
    "mt.co.kr": "머니투데이",
    "edaily.co.kr": "이데일리",
    "biz.chosun.com": "조선비즈",
    "chosun.com": "조선일보",
    "joongang.co.kr": "중앙일보",
    "donga.com": "동아일보",
    "fnnews.com": "파이낸셜뉴스",
    "heraldcorp.com": "헤럴드경제",
    "asiae.co.kr": "아시아경제",
    "newsis.com": "뉴시스",
    "news1.kr": "뉴스1",
    "etnews.com": "전자신문",
    "hankookilbo.com": "한국일보",
    "khan.co.kr": "경향신문",
    "hani.co.kr": "한겨레",
}
_SORTED_NAVER_DOMAIN_PRESS: list[tuple[str, str]] = sorted(
    _NAVER_DOMAIN_PRESS_MAP.items(),
    key=lambda item: len(item[0]),
    reverse=True,
)

_COLUMN_ALIASES: dict[str, set[str]] = {
    "title": {"title", "제목", "기사제목", "뉴스제목", "headline"},
    "source": {"source", "언론사", "출처", "매체", "press", "publisher"},
    "published_at": {"published_at", "날짜", "일자", "date", "published", "작성일", "발행일", "일시"},
    "url": {"url", "링크", "link", "기사링크"},
    "summary": {"summary", "요약", "내용", "본문", "description"},
    "category": {"category", "카테고리", "분류"},
}


def _clean_html_text(raw: str | None) -> str:
    """Strip HTML tags, unescape entities, and normalize whitespace."""
    if not raw:
        return ""
    unescaped = html.unescape(str(raw))
    stripped = _HTML_TAG_RE.sub(" ", unescaped)
    return _WHITESPACE_RE.sub(" ", stripped).strip()


def _make_news_id(title: str, url: str) -> str:
    """Generate a deterministic short hash ID for a news article."""
    seed = f"{title.strip()}|{url.strip()}".encode("utf-8")
    return hashlib.sha256(seed).hexdigest()[:12]


def _parse_datetime(value: Any) -> datetime | None:
    """Best-effort parser converting RSS struct_time, RFC2822, or ISO strings to KST naive datetime."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return to_kst_naive(value)

    # feedparser time.struct_time (feedparser normalizes parsed dates to UTC)
    if hasattr(value, "tm_year") and hasattr(value, "tm_mon"):
        try:
            dt = datetime(
                value.tm_year,
                value.tm_mon,
                value.tm_mday,
                value.tm_hour,
                value.tm_min,
                value.tm_sec,
                tzinfo=timezone.utc,
            )
            return to_kst_naive(dt)
        except (TypeError, ValueError):
            return None

    text = str(value).strip()
    if not text or text.lower() in {"nan", "nat", "none"}:
        return None

    # RFC 2822 (e.g. "Thu, 26 Nov 2026 09:15:00 +0900")
    try:
        dt = parsedate_to_datetime(text)
        if dt is not None:
            return to_kst_naive(dt)
    except (TypeError, ValueError, IndexError):
        pass

    # ISO-8601 / common YYYY-MM-DD formats
    normalized = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
        return to_kst_naive(dt)
    except ValueError:
        pass

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y.%m.%d %H:%M", "%Y.%m.%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _format_published_at(value: Any, fallback: str = "") -> str:
    dt = _parse_datetime(value)
    if dt is not None:
        return dt.strftime("%Y-%m-%d %H:%M")
    return fallback.strip()


def _extract_google_title_and_source(entry: Any) -> tuple[str, str]:
    raw_title = _clean_html_text(entry.get("title", ""))
    source_obj = entry.get("source")
    source_name = ""
    if isinstance(source_obj, dict):
        source_name = _clean_html_text(source_obj.get("title", ""))
    elif hasattr(source_obj, "title"):
        source_name = _clean_html_text(getattr(source_obj, "title", ""))

    if source_name:
        suffix = f" - {source_name}"
        if raw_title.endswith(suffix):
            raw_title = raw_title[: -len(suffix)].strip()
        return raw_title, source_name

    if " - " in raw_title:
        head, tail = raw_title.rsplit(" - ", 1)
        if head.strip() and tail.strip():
            return head.strip(), tail.strip()

    return raw_title, "Google 뉴스"


def _clean_google_summary(summary: str, title: str, source: str) -> str:
    """Drop redundant Google RSS summaries that merely repeat the title and source."""
    if not summary:
        return ""
    if summary == title or summary == f"{title} {source}":
        return ""
    if summary.startswith(title):
        remainder = summary[len(title) :].strip()
        if not remainder or remainder == source:
            return ""
    return summary


def _resolve_naver_press(url: str) -> str:
    """Map a Naver news article URL domain to a clean Korean press name."""
    if not url:
        return "네이버뉴스"
    domain = urlparse(url).netloc.lower().split(":", 1)[0].removeprefix("www.")
    if not domain:
        return "네이버뉴스"
    for known_domain, press_name in _SORTED_NAVER_DOMAIN_PRESS:
        if domain == known_domain or domain.endswith(f".{known_domain}"):
            return press_name
    return domain


def _safe_http_get(
    url: str,
    req_kwargs: dict[str, Any],
    **extra_kwargs: Any,
) -> requests.Response:
    """Perform HTTP GET with automatic SSL fallback for corporate SSL inspection proxies."""
    merged = {**req_kwargs, **extra_kwargs}
    if merged.get("verify") is False:
        try:
            import urllib3

            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except Exception:
            pass
    try:
        return requests.get(url, **merged)
    except requests.exceptions.SSLError:
        if merged.get("verify", True) is False:
            raise
        try:
            import urllib3

            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except Exception:
            pass
        fallback_kwargs = {**merged, "verify": False}
        return requests.get(url, **fallback_kwargs)


def fetch_google_news_rss(
    keyword: str,
    days: int = 7,
    settings: dict[str, Any] | None = None,
) -> list[NewsItem]:
    """Fetch news articles from Google News RSS honoring corporate proxy/SSL settings."""
    encoded = quote_plus(keyword.strip())
    url = (
        f"https://news.google.com/rss/search?"
        f"q={encoded}+when:{int(days)}d&hl=ko&gl=KR&ceid=KR:ko"
    )
    req_kwargs = get_requests_kwargs(settings or {})
    resp = _safe_http_get(url, req_kwargs)
    resp.raise_for_status()

    feed = feedparser.parse(resp.content)
    items: list[NewsItem] = []
    for entry in getattr(feed, "entries", []):
        title, source = _extract_google_title_and_source(entry)
        if not title:
            continue
        link = str(entry.get("link", "")).strip()
        raw_summary = _clean_html_text(entry.get("summary") or entry.get("description") or "")
        summary = _clean_google_summary(raw_summary, title, source)
        published_raw = (
            entry.get("published")
            or entry.get("updated")
            or entry.get("published_parsed")
            or entry.get("updated_parsed")
        )
        published_at = _format_published_at(published_raw, fallback=str(entry.get("published", "")))
        items.append(
            NewsItem(
                id=_make_news_id(title, link),
                title=title,
                source=source,
                published_at=published_at,
                url=link,
                summary=summary,
                keyword=keyword,
            )
        )
    return items


def fetch_naver_news_api(
    keyword: str,
    max_items: int = 20,
    settings: dict[str, Any] | None = None,
    days: int | None = None,
) -> list[NewsItem]:
    """Fetch news articles via Naver Search OpenAPI when client credentials are configured."""
    cfg = settings or {}
    news_cfg = cfg.get("news", {})
    client_id = str(news_cfg.get("naver_client_id", "")).strip()
    client_secret = str(news_cfg.get("naver_client_secret", "")).strip()
    if not client_id or not client_secret:
        return []

    req_kwargs = get_requests_kwargs(cfg)
    headers = dict(req_kwargs.pop("headers", {}))
    headers["X-Naver-Client-Id"] = client_id
    headers["X-Naver-Client-Secret"] = client_secret

    params = {
        "query": keyword.strip(),
        "display": max(1, min(int(max_items), 100)),
        "sort": "date",
    }
    resp = _safe_http_get(
        "https://openapi.naver.com/v1/search/news.json",
        req_kwargs,
        params=params,
        headers=headers,
    )
    resp.raise_for_status()
    payload = resp.json()

    cutoff = now_kst() - timedelta(days=days) if days is not None else None
    items: list[NewsItem] = []
    for raw in payload.get("items", []):
        title = _clean_html_text(raw.get("title", ""))
        if not title:
            continue
        pub_raw = raw.get("pubDate")
        pub_dt = _parse_datetime(pub_raw)
        if cutoff is not None and pub_dt is not None and pub_dt < cutoff:
            continue
        url = str(raw.get("originallink") or raw.get("link") or "").strip()
        source = _resolve_naver_press(url)
        summary = _clean_html_text(raw.get("description", ""))
        published_at = _format_published_at(pub_raw, fallback=str(pub_raw or ""))
        items.append(
            NewsItem(
                id=_make_news_id(title, url),
                title=title,
                source=source,
                published_at=published_at,
                url=url,
                summary=summary,
                keyword=keyword,
            )
        )
    return items


def _resolve_columns(columns: Any) -> dict[str, str]:
    """Map canonical NewsItem field names to actual DataFrame column names."""
    mapping: dict[str, str] = {}
    for col in columns:
        normalized = str(col).strip().lower()
        for target, aliases in _COLUMN_ALIASES.items():
            if target not in mapping and normalized in aliases:
                mapping[target] = str(col)
                break
    return mapping


def _clean_cell(val: Any) -> str:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return ""
    if pd.isna(val):
        return ""
    return str(val).strip()


def load_news_from_file(file_obj_or_path: str | Path | Any, keyword: str = "") -> list[NewsItem]:
    """Load NewsItem list from a CSV or Excel file (path or UploadedFile/BytesIO)."""
    df, _ = read_tabular_file(file_obj_or_path)
    if df.empty:
        return []

    col_map = _resolve_columns(df.columns)
    if "title" not in col_map:
        raise ValueError("뉴스 파일에서 'title(제목)' 컬럼을 찾을 수 없습니다.")

    items: list[NewsItem] = []
    for _, row in df.iterrows():
        title = _clean_html_text(_clean_cell(row[col_map["title"]]))
        if not title:
            continue
        source = _clean_cell(row[col_map["source"]]) if "source" in col_map else ""
        published_raw = row[col_map["published_at"]] if "published_at" in col_map else ""
        published_cell = _clean_cell(published_raw)
        published_at = _format_published_at(published_raw, fallback=published_cell) if published_cell else ""
        url = _clean_cell(row[col_map["url"]]) if "url" in col_map else ""
        summary = _clean_html_text(_clean_cell(row[col_map["summary"]])) if "summary" in col_map else ""
        category = _clean_cell(row[col_map["category"]]) if "category" in col_map else "시장동향"

        items.append(
            NewsItem(
                id=_make_news_id(title, url),
                title=title,
                source=source or "사내 자료",
                published_at=published_at,
                url=url,
                summary=summary,
                keyword=keyword,
                category=category or "시장동향",
            )
        )
    return items


def _normalize_title_for_dedup(title: str) -> str:
    return _WHITESPACE_RE.sub(" ", title.lower()).strip()


def _score_news_item(
    item: NewsItem,
    keyword_tokens: list[str],
    priority_keywords: list[str],
    trusted_sources: list[str],
    half_life_days: float,
    now: datetime,
) -> float:
    # 1. Recency decay (up to 40 points)
    pub_dt = _parse_datetime(item.published_at)
    if pub_dt is not None:
        age_days = max(0.0, (now - pub_dt).total_seconds() / 86400.0)
        recency_factor = 0.5 ** (age_days / max(half_life_days, 0.1))
        recency_score = 40.0 * recency_factor
    else:
        recency_score = 15.0

    title_lower = item.title.lower()
    text_lower = f"{item.title} {item.summary}".lower()

    # 2. Keyword token match (up to 35 points)
    if keyword_tokens:
        title_hits = sum(1 for tok in keyword_tokens if tok in title_lower)
        body_hits = sum(1 for tok in keyword_tokens if tok in text_lower)
        token_ratio = (0.7 * title_hits + 0.3 * body_hits) / len(keyword_tokens)
        keyword_score = 35.0 * min(1.0, token_ratio)
    else:
        keyword_score = 0.0

    # 3. Priority keywords bonus (up to 25 points, 5 pts per matched priority keyword)
    priority_hits = sum(1 for pk in priority_keywords if pk.lower() in text_lower)
    priority_score = min(25.0, priority_hits * 5.0)

    # 4. Trusted source boost (+15 points)
    source_lower = item.source.lower()
    is_trusted = any(ts.lower() in source_lower for ts in trusted_sources if ts)
    source_score = 15.0 if is_trusted else 0.0

    return round(recency_score + keyword_score + priority_score + source_score, 4)


def deduplicate_and_rank_news(
    items: list[NewsItem],
    keyword: str,
    rules: dict[str, Any] | None = None,
    max_items: int = 15,
) -> list[NewsItem]:
    """Deduplicate near-identical titles and rank articles by recency, relevance, and source trust."""
    if not items or max_items <= 0:
        return []

    scoring_cfg = (rules or {}).get("news_scoring", {})
    threshold = float(scoring_cfg.get("duplicate_similarity_threshold", 0.65))
    half_life = float(scoring_cfg.get("recency_half_life_days", 3.0))
    trusted_sources = [str(s) for s in scoring_cfg.get("trusted_sources", [])]
    priority_keywords = [str(k) for k in scoring_cfg.get("priority_keywords", [])]
    keyword_tokens = [tok.lower() for tok in keyword.split() if tok.strip()]

    now = now_kst()
    scored: list[NewsItem] = []
    for item in items:
        item.score = _score_news_item(
            item=item,
            keyword_tokens=keyword_tokens,
            priority_keywords=priority_keywords,
            trusted_sources=trusted_sources,
            half_life_days=half_life,
            now=now,
        )
        scored.append(item)

    scored.sort(key=lambda x: (x.score, x.published_at), reverse=True)

    kept: list[NewsItem] = []
    kept_norm_titles: list[str] = []
    kept_urls: set[str] = set()

    for item in scored:
        if item.url and item.url in kept_urls:
            continue
        norm_title = _normalize_title_for_dedup(item.title)
        is_duplicate = any(
            difflib.SequenceMatcher(None, norm_title, prev).ratio() >= threshold
            for prev in kept_norm_titles
        )
        if is_duplicate:
            continue

        kept.append(item)
        kept_norm_titles.append(norm_title)
        if item.url:
            kept_urls.add(item.url)
        if len(kept) >= max_items:
            break

    return kept


def collect_news(
    keyword: str,
    days: int = 7,
    settings: dict[str, Any] | None = None,
    rules: dict[str, Any] | None = None,
    use_sample_fallback: bool = True,
) -> tuple[list[NewsItem], list[str]]:
    """Collect news from configured sources with graceful offline/firewall fallback."""
    resolved_settings = settings if settings is not None else load_settings()
    resolved_rules = rules if rules is not None else load_business_rules()

    news_cfg = resolved_settings.get("news", {})
    max_per_source = int(news_cfg.get("max_items_per_source", 25))
    max_final = int(news_cfg.get("max_final_candidates", 15))

    collected: list[NewsItem] = []
    notices: list[str] = []

    # 1. Google News RSS
    try:
        google_items = fetch_google_news_rss(
            keyword=keyword,
            days=days,
            settings=resolved_settings,
        )[:max_per_source]
        collected.extend(google_items)
        if google_items:
            notices.append(f"Google 뉴스 RSS에서 {len(google_items)}건의 기사를 수집했습니다.")
        else:
            notices.append("Google 뉴스 RSS에서 검색된 기사가 없습니다.")
    except Exception as exc:
        notices.append(
            f"Google 뉴스 RSS 수집에 실패했습니다 (네트워크/SSL/프록시 확인 필요): {exc}"
        )

    # 2. Naver Search API (only if credentials exist)
    client_id = str(news_cfg.get("naver_client_id", "")).strip()
    client_secret = str(news_cfg.get("naver_client_secret", "")).strip()
    if client_id and client_secret:
        try:
            naver_items = fetch_naver_news_api(
                keyword=keyword,
                max_items=max_per_source,
                settings=resolved_settings,
                days=days,
            )
            collected.extend(naver_items)
            notices.append(f"네이버 뉴스 API에서 {len(naver_items)}건의 기사를 수집했습니다.")
        except Exception as exc:
            notices.append(f"네이버 뉴스 API 수집에 실패했습니다: {exc}")
    else:
        notices.append(
            "Naver 뉴스 API 미설정 (현재 Google 뉴스 RSS만 사용 중 — 사이드바에서 키를 등록하면 국내 뉴스가 함께 수집됩니다)"
        )

    # 3. Sample fallback if nothing collected
    if not collected and use_sample_fallback:
        sample_path = PROJECT_ROOT / "sample_data" / "sample_news.csv"
        try:
            collected = load_news_from_file(sample_path, keyword=keyword)
            notices.append(
                "실시간 뉴스를 가져오지 못해 사내 샘플 데이터(sample_data/sample_news.csv)로 대체했습니다."
            )
        except Exception as exc:
            notices.append(f"샘플 뉴스 데이터 로딩에 실패했습니다: {exc}")

    ranked = deduplicate_and_rank_news(
        collected,
        keyword=keyword,
        rules=resolved_rules,
        max_items=max_final,
    )
    return ranked, notices
