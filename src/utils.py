"""Shared utilities for KST time handling, CSV/Excel loading, and formatting."""

from __future__ import annotations

import io
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pandas as pd

KST = timezone(timedelta(hours=9))


def now_kst() -> datetime:
    """Return current Korea Standard Time as a naive datetime."""
    return datetime.now(KST).replace(tzinfo=None)


def to_kst_naive(dt: datetime) -> datetime:
    """Convert timezone-aware datetime to KST naive; leave naive datetime as-is."""
    if dt.tzinfo is not None:
        return dt.astimezone(KST).replace(tzinfo=None)
    return dt


def sanitize_filename_slug(text: str, max_len: int = 40, fallback: str = "briefing") -> str:
    """Build a Windows-safe filename slug preserving Korean/alphanumeric tokens."""
    cleaned = re.sub(r"[^\w가-힣-]+", "_", (text or "").strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_-")
    if not cleaned:
        return fallback
    return cleaned[:max_len].rstrip("_-") or fallback


def format_number(value: Optional[float]) -> str:
    if value is None:
        return "N/A"
    if abs(value) >= 10:
        return f"{value:,.2f}"
    return f"{value:,.3f}".rstrip("0").rstrip(".") or "0"


def format_signed_pct(value: Optional[float]) -> str:
    if value is None:
        return "N/A"
    sign = "+" if value > 0 else ""
    return f"{sign}{value:.2f}%"


def read_tabular_file(file_obj_or_path: str | Path | Any) -> tuple[pd.DataFrame, str]:
    """Read a CSV (UTF-8/CP949/EUC-KR) or XLSX file from path or file-like object."""
    if isinstance(file_obj_or_path, (str, Path)):
        path = Path(file_obj_or_path)
        if not path.exists():
            raise FileNotFoundError(f"파일을 찾을 수 없습니다: {path}")
        suffix = path.suffix.lower()
        if suffix == ".xls":
            raise ValueError("구형 .xls 파일은 지원하지 않습니다. Excel에서 .xlsx 또는 .csv로 저장해 주세요.")
        if suffix == ".xlsx":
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

    lower_name = file_name.lower()
    if lower_name.endswith(".xls") and not lower_name.endswith(".xlsx") and raw_bytes[:2] != b"PK":
        raise ValueError("구형 .xls 파일은 지원하지 않습니다. Excel에서 .xlsx 또는 .csv로 저장해 주세요.")

    is_xlsx = lower_name.endswith(".xlsx") or raw_bytes[:2] == b"PK"
    if is_xlsx:
        return pd.read_excel(io.BytesIO(raw_bytes), engine="openpyxl"), file_name

    last_err = None
    for enc in ("utf-8-sig", "utf-8", "cp949", "euc-kr"):
        try:
            return pd.read_csv(io.BytesIO(raw_bytes), encoding=enc), file_name
        except UnicodeDecodeError as exc:
            last_err = exc
    raise last_err if last_err else ValueError("업로드된 CSV 파일을 읽을 수 없습니다.")


def save_env_values(env_path: Path, updates: dict[str, str]) -> Path:
    """Create or safely update key=value pairs in a local .env file."""
    existing_lines: list[str] = []
    if env_path.exists():
        existing_lines = env_path.read_text(encoding="utf-8").splitlines()

    remaining = {k: v.strip() for k, v in updates.items()}
    new_lines: list[str] = []
    for line in existing_lines:
        stripped = line.strip()
        matched_key = None
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in remaining:
                matched_key = key
        if matched_key is not None:
            new_lines.append(f"{matched_key}={remaining.pop(matched_key)}")
        else:
            new_lines.append(line)

    for key, val in remaining.items():
        new_lines.append(f"{key}={val}")

    env_path.write_text("\n".join(new_lines).rstrip() + "\n", encoding="utf-8")
    return env_path
