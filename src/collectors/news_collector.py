"""News collectors (Google News RSS, Naver Search API, CSV/Excel upload) and ranker."""

from __future__ import annotations

import difflib
import hashlib
import html
import io
import math
import re
from datetime import datetime, timezone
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

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")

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
    """Best-effort parser converting RSS struct_time, RFC2822, or ISO strings to naive local-style datetime."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value

    # feedparser time.struct_time
    if hasattr(value, "tm_year") and hasattr(value, "tm_mon"):
        try:
            return datetime(
                value.tm_year,
                value.tm_mon,
                value.tm_mday,
                value.tm_hour,
                value.tm_min,
                value.tm_sec,
            )
        except (TypeError, ValueError):
            return None

    text = str(value).strip()
    if not text or text.lower() in {"nan", "nat", "none"}:
        return None

    # RFC 2822 (e.g. "Thu, 26 Nov 2026 09:15:00 +0900")
    try:
        dt = parsedate_to_datetime(text)
        if dt is not None:
            if dt.tzinfo is not None:
                dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
            return dt
    except (TypeError, ValueError, IndexError):
        pass

    # ISO-8601 / common YYYY-MM-DD formats
    normalized = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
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
    resp = requests.get(url, **req_kwargs)
    resp.raise_for_status()

    feed = feedparser.parse(resp.content)
    items: list[NewsItem] = []
    for entry in getattr(feed, "entries", []):
        title, source = _extract_google_title_and_source(entry)
        if not title:
            continue
        link = str(entry.get("link", "")).strip()
        summary = _clean_html_text(entry.get("summary") or entry.get("description") or "")
        if summary == title:
            summary = ""
        published_raw = entry.get("published_parsed") or entry.get("published") or entry.get("updated_parsed")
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
    resp = requests.get(
        "https://openapi.naver.com/v1/search/news.json",
        params=params,
        headers=headers,
        **req_kwargs,
    )
    resp.raise_for_status()
    payload = resp.json()

    items: list[NewsItem] = []
    for raw in payload.get("items", []):
        title = _clean_html_text(raw.get("title", ""))
        if not title:
            continue
        url = str(raw.get("originallink") or raw.get("link") or "").strip()
        domain = urlparse(url).netloc.removeprefix("www.") if url else ""
        source = domain or "네이버뉴스"
        summary = _clean_html_text(raw.get("description", ""))
        published_at = _format_published_at(raw.get("pubDate"), fallback=str(raw.get("pubDate", "")))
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


def _read_news_dataframe(file_obj_or_path: str | Path | Any) -> pd.DataFrame:
    """Read a CSV or Excel file from a path or file-like object."""
    is_path = isinstance(file_obj_or_path, (str, Path))
    if is_path:
        path = Path(file_obj_or_path)
        if not path.exists():
            raise FileNotFoundError(f"뉴스 파일을 찾을 수 없습니다: {path}")
        is_excel = path.suffix.lower() in {".xlsx", ".xls"}
        if is_excel:
            return pd.read_excel(path, engine="openpyxl")
        last_err: Exception | None = None
        for enc in ("utf-8-sig", "utf-8", "cp949", "euc-kr"):
            try:
                return pd.read_csv(path, encoding=enc)
            except UnicodeDecodeError as exc:
                last_err = exc
        raise last_err if last_err else ValueError(f"CSV 파일을 읽을 수 없습니다: {path}")

    # File-like object (e.g., Streamlit UploadedFile or BytesIO)
    name = str(getattr(file_obj_or_path, "name", "") or "").lower()
    if hasattr(file_obj_or_path, "seek"):
        file_obj_or_path.seek(0)
    raw_bytes = file_obj_or_path.read()
    if isinstance(raw_bytes, str):
        raw_bytes = raw_bytes.encode("utf-8")

    is_excel = name.endswith((".xlsx", ".xls")) or raw_bytes[:2] == b"PK"
    if is_excel:
        return pd.read_excel(io.BytesIO(raw_bytes), engine="openpyxl")

    last_err = None
    for enc in ("utf-8-sig", "utf-8", "cp949", "euc-kr"):
        try:
            return pd.read_csv(io.BytesIO(raw_bytes), encoding=enc)
        except UnicodeDecodeError as exc:
            last_err = exc
    raise last_err if last_err else ValueError("업로드된 CSV 파일을 읽을 수 없습니다.")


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
    df = _read_news_dataframe(file_obj_or_path)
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

    now = datetime.now()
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
            )
            collected.extend(naver_items)
            notices.append(f"네이버 뉴스 API에서 {len(naver_items)}건의 기사를 수집했습니다.")
        except Exception as exc:
            notices.append(f"네이버 뉴스 API 수집에 실패했습니다: {exc}")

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
