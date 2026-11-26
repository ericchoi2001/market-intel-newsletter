"""Price series collectors (Yahoo Finance via yfinance and CSV/Excel upload)."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Optional

import pandas as pd
import yfinance as yf

from src.config_loader import PROJECT_ROOT
from src.models import PricePoint, PriceSeries

_DATE_ALIASES = {"date", "날짜", "일자", "기준일", "시점", "timestamp"}
_VALUE_ALIASES = {"value", "price", "가격", "단가", "종가", "close", "시세", "지수"}


def fetch_yfinance_series(
    ticker: str,
    name: str,
    unit: str,
    currency: str,
    period: str = "3mo",
    settings: dict[str, Any] | None = None,
) -> PriceSeries:
    """Fetch historical closing prices from Yahoo Finance via yfinance."""
    del settings  # Reserved for future session/proxy overrides
    clean_ticker = ticker.strip()
    if not clean_ticker:
        raise ValueError("유효한 티커(ticker)가 지정되지 않았습니다.")

    hist = yf.Ticker(clean_ticker).history(period=period)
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


def _read_price_dataframe(file_obj_or_path: str | Path | Any) -> tuple[pd.DataFrame, str]:
    """Read a CSV or Excel price file from path or file-like object."""
    if isinstance(file_obj_or_path, (str, Path)):
        path = Path(file_obj_or_path)
        if not path.exists():
            raise FileNotFoundError(f"가격 파일을 찾을 수 없습니다: {path}")
        if path.suffix.lower() in {".xlsx", ".xls"}:
            return pd.read_excel(path, engine="openpyxl"), path.name
        last_err: Exception | None = None
        for enc in ("utf-8-sig", "utf-8", "cp949", "euc-kr"):
            try:
                return pd.read_csv(path, encoding=enc), path.name
            except UnicodeDecodeError as exc:
                last_err = exc
        raise last_err if last_err else ValueError(f"CSV 파일을 읽을 수 없습니다: {path}")

    file_name = str(getattr(file_obj_or_path, "name", "") or "업로드 파일")
    if hasattr(file_obj_or_path, "seek"):
        file_obj_or_path.seek(0)
    raw_bytes = file_obj_or_path.read()
    if isinstance(raw_bytes, str):
        raw_bytes = raw_bytes.encode("utf-8")

    is_excel = file_name.lower().endswith((".xlsx", ".xls")) or raw_bytes[:2] == b"PK"
    if is_excel:
        return pd.read_excel(io.BytesIO(raw_bytes), engine="openpyxl"), file_name

    last_err = None
    for enc in ("utf-8-sig", "utf-8", "cp949", "euc-kr"):
        try:
            return pd.read_csv(io.BytesIO(raw_bytes), encoding=enc), file_name
        except UnicodeDecodeError as exc:
            last_err = exc
    raise last_err if last_err else ValueError("업로드된 CSV 파일을 읽을 수 없습니다.")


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
    df, source_name = _read_price_dataframe(file_obj_or_path)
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
