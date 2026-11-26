"""Headless Matplotlib executive price trend chart generator."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

from matplotlib import font_manager  # noqa: E402
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker as mticker  # noqa: E402

from src.models import AlertLevel, PriceAnalytics, PricePoint  # noqa: E402

_PREFERRED_FONTS = (
    "Malgun Gothic",
    "NanumGothic",
    "AppleGothic",
    "DejaVu Sans",
)

_ALERT_COLORS: dict[AlertLevel, str] = {
    "NORMAL": "#16A34A",
    "WARNING": "#D97706",
    "CRITICAL": "#DC2626",
}


def _configure_korean_font() -> str:
    """Select the first available Korean-capable font without failing on headless hosts."""
    available = {f.name for f in font_manager.fontManager.ttflist}
    chosen = "DejaVu Sans"
    for candidate in _PREFERRED_FONTS:
        if candidate in available:
            chosen = candidate
            break
    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = [chosen, "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    return chosen


def _parse_date(date_str: str) -> datetime:
    """Parse YYYY-MM-DD (or ISO timestamp prefix) safely into a datetime."""
    cleaned = (date_str or "").strip()[:10]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
    return datetime.now()


def _format_signed_pct(value: float | None) -> str:
    if value is None:
        return "N/A"
    sign = "+" if value > 0 else ""
    return f"{sign}{value:.2f}%"


def _format_price_value(value: float) -> str:
    if abs(value) >= 100:
        return f"{value:,.2f}"
    if abs(value) >= 10:
        return f"{value:,.2f}"
    return f"{value:,.3f}".rstrip("0").rstrip(".") or "0"


def generate_price_chart(analytics: PriceAnalytics, output_path: str | Path) -> Path:
    """Render an executive-ready PNG price trend chart and return its output Path."""
    _configure_korean_font()

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    points = analytics.points or [
        PricePoint(date=analytics.latest_date, value=analytics.latest_value)
    ]
    parsed_pairs = sorted(
        ((_parse_date(p.date), float(p.value)) for p in points),
        key=lambda item: item[0],
    )
    dates = [pair[0] for pair in parsed_pairs]
    values = [pair[1] for pair in parsed_pairs]

    fig, ax = plt.subplots(figsize=(9, 4.2), dpi=160)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")

    # Compute y-axis bounds with comfortable breathing room for fill & annotation.
    all_y = list(values)
    if analytics.ma_short is not None:
        all_y.append(float(analytics.ma_short))
    if analytics.ma_long is not None:
        all_y.append(float(analytics.ma_long))

    y_min = min(all_y)
    y_max = max(all_y)
    y_span = y_max - y_min
    pad = max(y_span * 0.18, abs(y_max) * 0.02, 0.5)
    y_bottom = y_min - pad * 0.75
    y_top = y_max + pad * 1.15
    ax.set_ylim(y_bottom, y_top)

    # Primary price line and subtle light-blue fill underneath.
    ax.plot(
        dates,
        values,
        color="#0F2942",
        linewidth=2.4,
        solid_capstyle="round",
        label=f"{analytics.name} 가격",
        zorder=3,
    )
    ax.fill_between(
        dates,
        values,
        y_bottom,
        color="#3B82F6",
        alpha=0.10,
        zorder=2,
    )

    # Optional moving average reference lines.
    if analytics.ma_short is not None:
        ax.axhline(
            y=float(analytics.ma_short),
            color="#D97706",
            linestyle="--",
            linewidth=1.4,
            alpha=0.9,
            label=f"단기 MA ({_format_price_value(analytics.ma_short)})",
            zorder=2,
        )
    if analytics.ma_long is not None:
        ax.axhline(
            y=float(analytics.ma_long),
            color="#64748B",
            linestyle=":",
            linewidth=1.6,
            alpha=0.9,
            label=f"장기 MA ({_format_price_value(analytics.ma_long)})",
            zorder=2,
        )

    # Highlight final point using alert-level color + neat value label.
    last_x = dates[-1]
    last_y = values[-1]
    marker_color = _ALERT_COLORS.get(analytics.alert_level, "#16A34A")
    ax.scatter(
        [last_x],
        [last_y],
        color=marker_color,
        edgecolors="#FFFFFF",
        linewidths=2.0,
        s=75,
        zorder=5,
    )

    y_offset = 10 if last_y <= (y_bottom + (y_top - y_bottom) * 0.80) else -18
    ax.annotate(
        f"{_format_price_value(last_y)} {analytics.unit}",
        xy=(last_x, last_y),
        xytext=(-8, y_offset),
        textcoords="offset points",
        ha="right",
        va="bottom" if y_offset > 0 else "top",
        fontsize=8.5,
        fontweight="bold",
        color="#FFFFFF",
        bbox={
            "boxstyle": "round,pad=0.32",
            "facecolor": marker_color,
            "edgecolor": "none",
            "alpha": 0.95,
        },
        zorder=6,
    )

    # Title and WoW/MoM subtitle.
    title_text = f"{analytics.name} 가격 추이 ({analytics.unit})"
    subtitle_text = (
        f"전주 대비 (WoW): {_format_signed_pct(analytics.wow_pct)}   |   "
        f"전월 대비 (MoM): {_format_signed_pct(analytics.mom_pct)}   |   "
        f"출처: {analytics.source}"
    )
    ax.set_title(
        title_text,
        loc="left",
        fontsize=12.5,
        fontweight="bold",
        color="#0F2942",
        pad=22,
    )
    ax.text(
        0.0,
        1.03,
        subtitle_text,
        transform=ax.transAxes,
        fontsize=8.5,
        color="#475569",
        ha="left",
        va="bottom",
    )

    # Grid, spines, and axes formatting.
    ax.yaxis.grid(True, linestyle="--", linewidth=0.8, color="#CBD5E1", alpha=0.65, zorder=1)
    ax.set_axisbelow(True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#CBD5E1")
    ax.spines["bottom"].set_color("#CBD5E1")

    ax.tick_params(axis="y", colors="#475569", labelsize=8.5)
    ax.tick_params(axis="x", colors="#475569", labelsize=8.5)
    ax.yaxis.set_major_formatter(mticker.StrMethodFormatter("{x:,.0f}" if y_max >= 100 else "{x:,.2f}"))

    if len(dates) == 1:
        ax.set_xticks(dates)
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
    else:
        span_days = (dates[-1] - dates[0]).days
        date_fmt = "%m/%d" if span_days <= 180 else "%y-%m-%d"
        locator = mdates.AutoDateLocator(minticks=4, maxticks=7)
        ax.xaxis.set_major_locator(locator)
        ax.xaxis.set_major_formatter(mdates.DateFormatter(date_fmt))

    ax.legend(
        loc="upper left",
        frameon=True,
        facecolor="#F8FAFC",
        edgecolor="#E2E8F0",
        fontsize=8.0,
        ncol=3,
    )

    fig.tight_layout()
    fig.savefig(out, dpi=160, facecolor="#FFFFFF", bbox_inches="tight")
    plt.close(fig)
    return out
