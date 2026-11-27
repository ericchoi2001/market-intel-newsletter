"""Price series collectors (Yahoo Finance via yfinance and CSV/Excel upload)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pandas as pd
import yfinance as yf

from src.config_loader import PROJECT_ROOT
from src.models import PricePoint, PriceSeries
from src.utils import read_tabular_file

_DATE_ALIASES = {"date", "날짜", "일자", "기준일", "시점", "timestamp"}
_VALUE_ALIASES = {"value", "price", "가격", "단가", "종가", "close", "시세", "지수"}


def apply_yfinance_proxy(settings: dict[str, Any] | None = None) -> None:
    """Apply configured HTTP/HTTPS proxy to yfinance safely if available."""
    net = settings.get("network", {}) if isinstance(settings, dict) else {}
    if not isinstance(net, dict):
        return
    proxy_url = str(net.get("https_proxy") or net.get("http_proxy") or "").strip()
    if not proxy_url:
        return
    try:
        if hasattr(yf, "config") and hasattr(yf.config, "network"):
            yf.config.network.proxy = proxy_url
            return
        if hasattr(yf, "set_config"):
            yf.set_config(proxy=proxy_url)
    except Exception:
        pass


def _build_insecure_yfinance_session(settings: dict[str, Any] | None = None) -> Any | None:
    """Build a curl_cffi session with verify=False for corporate SSL inspection networks."""
    try:
        from curl_cffi import requests as curl_requests

        net = settings.get("network", {}) if isinstance(settings, dict) else {}
        proxies: dict[str, str] = {}
        if isinstance(net, dict):
            if net.get("http_proxy"):
                proxies["http"] = str(net["http_proxy"]).strip()
            if net.get("https_proxy"):
                proxies["https"] = str(net["https_proxy"]).strip()
        kwargs: dict[str, Any] = {"impersonate": "chrome", "verify": False}
        if proxies:
            kwargs["proxies"] = proxies
        return curl_requests.Session(**kwargs)
    except Exception:
        return None


def fetch_yfinance_series(
    ticker: str,
    name: str,
    unit: str,
    currency: str,
    period: str = "3mo",
    settings: dict[str, Any] | None = None,
) -> PriceSeries:
    """Fetch historical closing prices from Yahoo Finance with automatic corporate SSL fallback."""
    apply_yfinance_proxy(settings)
    clean_ticker = ticker.strip()
    if not clean_ticker:
        raise ValueError("유효한 티커(ticker)가 지정되지 않았습니다.")

    net = settings.get("network", {}) if isinstance(settings, dict) else {}
    ssl_verify = bool(net.get("ssl_verify", True)) if isinstance(net, dict) else True

    hist = None
    first_err: Exception | None = None
    if not ssl_verify:
        insecure_session = _build_insecure_yfinance_session(settings)
        if insecure_session is not None:
            hist = yf.Ticker(clean_ticker, session=insecure_session).history(period=period)
        else:
            hist = yf.Ticker(clean_ticker).history(period=period)
    else:
        try:
            hist = yf.Ticker(clean_ticker).history(period=period)
        except Exception as exc:
            first_err = exc
        if (hist is None or getattr(hist, "empty", True)) and first_err is not None:
            insecure_session = _build_insecure_yfinance_session(settings)
            if insecure_session is not None:
                try:
                    hist = yf.Ticker(clean_ticker, session=insecure_session).history(period=period)
                except Exception:
                    raise first_err
            else:
                raise first_err
        elif hist is None or getattr(hist, "empty", True):
            # yfinance often swallows curl SSL certificate errors and returns an empty DataFrame
            insecure_session = _build_insecure_yfinance_session(settings)
            if insecure_session is not None:
                try:
                    retry_hist = yf.Ticker(clean_ticker, session=insecure_session).history(period=period)
                    if retry_hist is not None and not retry_hist.empty:
                        hist = retry_hist
                except Exception:
                    pass

    if hist is None or hist.empty or "Close" not in hist.columns:
        raise ValueError(f"티커 '{clean_ticker}'의 시세 데이터를 가져오지 못했습니다.")

    close_series = hist["Close"].dropna()
    if close_series.empty:
        raise ValueError(f"티커 '{clean_ticker}'의 종가(Close) 데이터가 비어 있습니다.")

    points_by_date: dict[str, float] = {}
    for idx, val in close_series.items():
        dt = pd.to_datetime(idx, errors="coerce")
        if pd.isna(dt):
            continue
        date_str = dt.strftime("%Y-%m-%d")
        points_by_date[date_str] = round(float(val), 4)

    if not points_by_date:
        raise ValueError(f"티커 '{clean_ticker}'의 유효한 시계열 포인트가 없습니다.")

    points = [
        PricePoint(date=date_str, value=value)
        for date_str, value in sorted(points_by_date.items(), key=lambda item: item[0])
    ]
    return PriceSeries(
        name=name,
        unit=unit,
        currency=currency,
        source=f"Yahoo Finance ({clean_ticker})",
        ticker=clean_ticker,
        points=points,
    )


def _detect_column(columns: Any, aliases: set[str]) -> str | None:
    for col in columns:
        if str(col).strip().lower() in aliases:
            return str(col)
    return None


def load_price_from_file(
    file_obj_or_path: str | Path | Any,
    name: str = "사내 가격 데이터",
    unit: str = "",
    currency: str = "KRW",
) -> PriceSeries:
    """Load PriceSeries from a CSV or Excel file with Korean/English column auto-detection."""
    df, source_name = read_tabular_file(file_obj_or_path)
    if df.empty:
        raise ValueError("가격 파일이 비어 있습니다.")

    date_col = _detect_column(df.columns, _DATE_ALIASES)
    value_col = _detect_column(df.columns, _VALUE_ALIASES)
    if date_col is None or value_col is None:
        raise ValueError(
            "가격 파일에서 날짜 컬럼(date/날짜/일자) 또는 가격 컬럼(value/price/가격/단가/종가)을 찾을 수 없습니다."
        )

    cleaned = pd.DataFrame()
    cleaned["date"] = pd.to_datetime(df[date_col], errors="coerce")
    raw_vals = df[value_col].astype(str).str.replace(",", "", regex=False).str.strip()
    cleaned["value"] = pd.to_numeric(raw_vals, errors="coerce")
    cleaned = cleaned.dropna(subset=["date", "value"])
    if cleaned.empty:
        raise ValueError("파싱 가능한 유효한 날짜/가격 행이 없습니다.")

    cleaned["date_str"] = cleaned["date"].dt.strftime("%Y-%m-%d")
    cleaned = cleaned.sort_values("date_str").drop_duplicates(subset=["date_str"], keep="last")

    points = [
        PricePoint(date=str(row["date_str"]), value=round(float(row["value"]), 4))
        for _, row in cleaned.iterrows()
    ]
    return PriceSeries(
        name=name,
        unit=unit,
        currency=currency,
        source=f"파일 ({source_name})",
        ticker="",
        points=points,
    )


def collect_price_series(
    ticker: str,
    name: str,
    unit: str,
    currency: str,
    sample_csv: str | None = None,
    period: str = "3mo",
    settings: dict[str, Any] | None = None,
) -> tuple[Optional[PriceSeries], list[str]]:
    """Collect a price series via yfinance with graceful fallback to sample CSV."""
    notices: list[str] = []
    clean_ticker = (ticker or "").strip()

    if clean_ticker:
        try:
            series = fetch_yfinance_series(
                ticker=clean_ticker,
                name=name,
                unit=unit,
                currency=currency,
                period=period,
                settings=settings,
            )
            if series.points:
                notices.append(
                    f"실시간 시세({clean_ticker}) {len(series.points)}개 포인트를 불러왔습니다."
                )
                return series, notices
        except Exception as exc:
            notices.append(
                f"실시간 시세({clean_ticker}) 조회에 실패하여 대체 데이터를 확인합니다: {exc}"
            )

    if sample_csv:
        candidate = Path(sample_csv)
        if not candidate.is_absolute() and not candidate.exists():
            candidate = PROJECT_ROOT / sample_csv
        try:
            series = load_price_from_file(
                candidate,
                name=name,
                unit=unit,
                currency=currency,
            )
            series.ticker = clean_ticker
            series.source = f"샘플 데이터 ({candidate.name})"
            notices.append(
                f"샘플 가격 데이터({candidate.name}) {len(series.points)}개 포인트를 불러왔습니다."
            )
            return series, notices
        except Exception as exc:
            notices.append(f"샘플 가격 데이터({sample_csv}) 로딩에 실패했습니다: {exc}")

    return None, notices
