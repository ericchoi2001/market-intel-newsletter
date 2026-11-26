"""Deterministic price analytics & corporate policy rule evaluator."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

from src.config_loader import load_business_rules
from src.models import AlertLevel, PriceAnalytics, PricePoint, PriceSeries


def _parse_date(date_str: str) -> date:
    return datetime.strptime(date_str.strip(), "%Y-%m-%d").date()


def _pct_change(current: float, base: Optional[float]) -> Optional[float]:
    if base is None or base == 0:
        return None
    return round(((current - base) / base) * 100.0, 2)


def _find_reference_point(
    points: list[PricePoint],
    latest_dt: date,
    min_days_ago: int,
    fallback_neg_idx: Optional[int] = None,
) -> Optional[PricePoint]:
    """Find the nearest chronological point at least `min_days_ago` earlier, with optional index fallback."""
    for point in reversed(points[:-1]):
        delta_days = (latest_dt - _parse_date(point.date)).days
        if delta_days >= min_days_ago:
            return point
    if fallback_neg_idx is not None and len(points) >= abs(fallback_neg_idx):
        return points[fallback_neg_idx]
    return None


def _moving_average(points: list[PricePoint], window: int) -> Optional[float]:
    if window <= 0 or len(points) < window:
        return None
    slice_vals = [p.value for p in points[-window:]]
    return round(sum(slice_vals) / window, 4)


def _format_rule_message(rule: dict[str, Any]) -> str:
    rule_id = str(rule.get("id", "RULE")).strip()
    title = str(rule.get("title", "")).strip()
    desc = str(rule.get("description", "")).strip()
    if desc:
        return f"[{rule_id}] {title}: {desc}"
    return f"[{rule_id}] {title}"


def analyze_price_series(
    series: PriceSeries,
    rules: dict[str, Any] | None = None,
) -> PriceAnalytics:
    """Compute deterministic change rates, moving averages, alert level, and triggered policy rules."""
    if not series.points:
        raise ValueError("가격 시계열(points)이 비어 있어 분석할 수 없습니다.")

    resolved_rules = rules if rules is not None else load_business_rules()
    sorted_points = sorted(series.points, key=lambda p: _parse_date(p.date))

    latest = sorted_points[-1]
    latest_dt = _parse_date(latest.date)
    latest_value = float(latest.value)
    prev_value = float(sorted_points[-2].value) if len(sorted_points) >= 2 else None

    dod_pct = _pct_change(latest_value, prev_value)

    wow_ref = _find_reference_point(sorted_points, latest_dt, min_days_ago=5, fallback_neg_idx=-6)
    wow_pct = _pct_change(latest_value, wow_ref.value if wow_ref else None)

    mom_ref = _find_reference_point(sorted_points, latest_dt, min_days_ago=28, fallback_neg_idx=-21)
    mom_pct = _pct_change(latest_value, mom_ref.value if mom_ref else None)

    yoy_ref = _find_reference_point(sorted_points, latest_dt, min_days_ago=350, fallback_neg_idx=None)
    yoy_pct = _pct_change(latest_value, yoy_ref.value if yoy_ref else None)

    ma_cfg = resolved_rules.get("moving_averages", {})
    short_window = int(ma_cfg.get("short_window", 5))
    long_window = int(ma_cfg.get("long_window", 20))
    ma_short = _moving_average(sorted_points, short_window)
    ma_long = _moving_average(sorted_points, long_window)

    values = [p.value for p in sorted_points]
    min_value = min(values)
    max_value = max(values)

    thresholds = resolved_rules.get("price_thresholds", {})
    wow_warn = float(thresholds.get("wow_warning_pct", 3.0))
    wow_crit = float(thresholds.get("wow_critical_pct", 6.0))
    mom_warn = float(thresholds.get("mom_warning_pct", 5.0))
    mom_crit = float(thresholds.get("mom_critical_pct", 10.0))
    yoy_warn = float(thresholds.get("yoy_warning_pct", 10.0))
    yoy_crit = float(thresholds.get("yoy_critical_pct", 20.0))

    critical_reasons: list[str] = []
    warning_reasons: list[str] = []

    checks = [
        ("전주 대비(WoW)", wow_pct, wow_warn, wow_crit),
        ("전월 대비(MoM)", mom_pct, mom_warn, mom_crit),
        ("전년 대비(YoY)", yoy_pct, yoy_warn, yoy_crit),
    ]
    for label, pct, warn_th, crit_th in checks:
        if pct is None:
            continue
        if abs(pct) >= crit_th:
            critical_reasons.append(f"{label} {pct:+.2f}% (긴급 기준 ±{crit_th:g}% 초과)")
        elif abs(pct) >= warn_th:
            warning_reasons.append(f"{label} {pct:+.2f}% (주의 기준 ±{warn_th:g}% 초과)")

    alert_level: AlertLevel
    if critical_reasons:
        alert_level = "CRITICAL"
        alert_reason = " / ".join(critical_reasons + warning_reasons)
    elif warning_reasons:
        alert_level = "WARNING"
        alert_reason = " / ".join(warning_reasons)
    else:
        alert_level = "NORMAL"
        alert_reason = "정상 범위 내 변동"

    condition_map: dict[str, bool] = {
        "wow_abs_gte_critical": wow_pct is not None and abs(wow_pct) >= wow_crit,
        "wow_abs_gte_warning": wow_pct is not None and abs(wow_pct) >= wow_warn,
        "mom_abs_gte_critical": mom_pct is not None and abs(mom_pct) >= mom_crit,
        "mom_abs_gte_warning": mom_pct is not None and abs(mom_pct) >= mom_warn,
        "yoy_abs_gte_critical": yoy_pct is not None and abs(yoy_pct) >= yoy_crit,
        "yoy_abs_gte_warning": yoy_pct is not None and abs(yoy_pct) >= yoy_warn,
        "above_ma_long": ma_long is not None and latest_value > ma_long,
        "below_ma_long": ma_long is not None and latest_value < ma_long,
    }

    triggered_rules: list[str] = []
    for rule in resolved_rules.get("policy_rules", []):
        cond = str(rule.get("condition", "")).strip()
        if condition_map.get(cond, False):
            triggered_rules.append(_format_rule_message(rule))

    return PriceAnalytics(
        name=series.name,
        unit=series.unit,
        currency=series.currency,
        source=series.source,
        latest_date=latest.date,
        latest_value=latest_value,
        prev_value=prev_value,
        dod_pct=dod_pct,
        wow_pct=wow_pct,
        mom_pct=mom_pct,
        yoy_pct=yoy_pct,
        ma_short=ma_short,
        ma_long=ma_long,
        min_value=min_value,
        max_value=max_value,
        alert_level=alert_level,
        alert_reason=alert_reason,
        triggered_rules=triggered_rules,
        points=sorted_points,
    )
