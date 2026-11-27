"""Keyword-to-ticker resolver using the corporate catalog and Yahoo Finance search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
import yfinance as yf

from src.collectors.price_collector import (
    _build_insecure_yfinance_session,
    apply_yfinance_proxy,
)
from src.config_loader import PROJECT_ROOT
from src.models import TickerCandidate


def load_ticker_catalog(root: Path | None = None) -> list[dict[str, Any]]:
    """Load the standard keyword-to-ticker catalog from config/ticker_catalog.yaml."""
    base_dir = root or PROJECT_ROOT
    catalog_path = base_dir / "config" / "ticker_catalog.yaml"
    if not catalog_path.exists():
        return []
    with catalog_path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        return []
    catalog = data.get("catalog", [])
    if not isinstance(catalog, list):
        return []
    return [dict(item) for item in catalog if isinstance(item, dict)]


def _score_catalog_entry(
    entry: dict[str, Any],
    norm_keyword: str,
    tokens: list[str],
) -> tuple[int, int, int, int] | None:
    ticker = str(entry.get("ticker", "")).strip()
    name = str(entry.get("name", "")).strip()
    if not ticker:
        return None

    ticker_lower = ticker.lower()
    name_lower = name.lower()
    aliases = [str(a).strip().lower() for a in entry.get("aliases", []) if str(a).strip()]

    full_exact = int(
        norm_keyword == ticker_lower
        or norm_keyword == name_lower
        or norm_keyword in aliases
    )

    exact_token_hits = sum(
        1 for tok in tokens if tok in aliases or tok == ticker_lower
    )

    full_substr = 0
    if len(norm_keyword) >= 2:
        if (
            norm_keyword in name_lower
            or norm_keyword in ticker_lower
            or any(
                norm_keyword in alias or alias in norm_keyword
                for alias in aliases
                if len(alias) >= 2
            )
        ):
            full_substr = 1

    substr_token_hits = 0
    for tok in tokens:
        if len(tok) < 2:
            continue
        if (
            tok in name_lower
            or tok in ticker_lower
            or any(tok in alias or alias in tok for alias in aliases if len(alias) >= 2)
        ):
            substr_token_hits += 1

    if not any((full_exact, exact_token_hits, full_substr, substr_token_hits)):
        return None

    return (full_exact, exact_token_hits, full_substr, substr_token_hits)


def match_catalog_tickers(
    keyword: str,
    catalog: list[dict[str, Any]] | None = None,
    max_results: int = 5,
) -> list[TickerCandidate]:
    """Match a keyword against the standard corporate ticker catalog."""
    raw_kw = " ".join((keyword or "").strip().lower().split())
    if not raw_kw or max_results <= 0:
        return []

    entries = catalog if catalog is not None else load_ticker_catalog()
    tokens = [tok for tok in raw_kw.split() if tok]

    scored: list[tuple[tuple[int, int, int, int], dict[str, Any]]] = []
    for entry in entries:
        score = _score_catalog_entry(entry, raw_kw, tokens)
        if score is not None:
            scored.append((score, entry))

    scored.sort(key=lambda item: item[0], reverse=True)

    results: list[TickerCandidate] = []
    for _, entry in scored[:max_results]:
        results.append(
            TickerCandidate(
                ticker=str(entry.get("ticker", "")).strip(),
                name=str(entry.get("name", "")).strip(),
                unit=str(entry.get("unit", "")).strip(),
                currency=str(entry.get("currency", "USD")).strip() or "USD",
                category=str(entry.get("category", "원자재/지수")).strip() or "원자재/지수",
                match_type="catalog",
                note=str(entry.get("note", "")).strip(),
                sample_csv=str(entry.get("sample_csv", "")).strip(),
                suggested_news_query=str(entry.get("suggested_news_query", "")).strip(),
            )
        )
    return results


def search_yahoo_tickers(
    query: str,
    max_results: int = 5,
    settings: dict[str, Any] | None = None,
) -> list[TickerCandidate]:
    """Search Yahoo Finance tickers dynamically via yfinance.Search."""
    clean_query = (query or "").strip()
    if not clean_query or max_results <= 0:
        return []

    apply_yfinance_proxy(settings)
    net = settings.get("network", {}) if isinstance(settings, dict) else {}
    ssl_verify = bool(net.get("ssl_verify", True)) if isinstance(net, dict) else True

    quotes = []
    if not ssl_verify:
        insecure_session = _build_insecure_yfinance_session(settings)
        try:
            search_result = (
                yf.Search(clean_query, max_results=max_results, session=insecure_session)
                if insecure_session is not None
                else yf.Search(clean_query, max_results=max_results)
            )
            quotes = getattr(search_result, "quotes", None) or []
        except Exception:
            return []
    else:
        try:
            search_result = yf.Search(clean_query, max_results=max_results)
            quotes = getattr(search_result, "quotes", None) or []
        except Exception:
            insecure_session = _build_insecure_yfinance_session(settings)
            if insecure_session is None:
                return []
            try:
                search_result = yf.Search(
                    clean_query, max_results=max_results, session=insecure_session
                )
                quotes = getattr(search_result, "quotes", None) or []
            except Exception:
                return []

    results: list[TickerCandidate] = []
    for quote in quotes:
        if not isinstance(quote, dict):
            continue
        symbol = str(quote.get("symbol", "")).strip()
        if not symbol:
            continue
        name = str(quote.get("shortname") or quote.get("longname") or symbol).strip()
        quote_type = str(quote.get("quoteType") or "").strip()
        exchange = str(quote.get("exchange") or "").strip()
        currency = str(quote.get("currency") or "USD").strip() or "USD"

        meta_parts = [part for part in (exchange, quote_type) if part]
        note = (
            f"Yahoo Finance 검색 결과 ({' · '.join(meta_parts)})"
            if meta_parts
            else "Yahoo Finance 실시간 검색 결과"
        )
        results.append(
            TickerCandidate(
                ticker=symbol,
                name=name,
                unit=currency,
                currency=currency,
                category=quote_type or "Yahoo 검색",
                match_type="yahoo_search",
                note=note,
                suggested_news_query=clean_query,
            )
        )
        if len(results) >= max_results:
            break

    return results


def resolve_keyword_to_tickers(
    keyword: str,
    allow_live_search: bool = True,
    settings: dict[str, Any] | None = None,
    max_results: int = 5,
) -> list[TickerCandidate]:
    """Resolve a user keyword via corporate catalog first, falling back to Yahoo search."""
    matches = match_catalog_tickers(keyword, max_results=max_results)
    if matches:
        return matches
    if allow_live_search:
        return search_yahoo_tickers(keyword, max_results=max_results, settings=settings)
    return []
