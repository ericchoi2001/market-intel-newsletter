"""Outlook-compatible HTML newsletter renderer and exporter."""

from __future__ import annotations

import base64
from datetime import datetime
from pathlib import Path
import re
from typing import Any

from jinja2 import Environment, FileSystemLoader

from src.models import AlertLevel, NewsletterPayload, PriceAnalytics

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

_ALERT_STYLES: dict[AlertLevel, dict[str, str]] = {
    "NORMAL": {
        "label": "정상",
        "bg": "#DCFCE7",
        "fg": "#166534",
        "border": "#86EFAC",
    },
    "WARNING": {
        "label": "주의",
        "bg": "#FEF3C7",
        "fg": "#92400E",
        "border": "#FCD34D",
    },
    "CRITICAL": {
        "label": "긴급",
        "bg": "#FEE2E2",
        "fg": "#991B1B",
        "border": "#FCA5A5",
    },
}


def _format_number(value: float | None) -> str:
    if value is None:
        return "N/A"
    if abs(value) >= 100:
        return f"{value:,.2f}"
    if abs(value) >= 10:
        return f"{value:,.2f}"
    return f"{value:,.3f}".rstrip("0").rstrip(".") or "0"


def _format_signed_pct(value: float | None) -> str:
    if value is None:
        return "N/A"
    sign = "+" if value > 0 else ""
    return f"{sign}{value:.2f}%"


def _pct_indicator(value: float | None) -> tuple[str, str]:
    """Return (arrow_prefix, hex_color) for a percentage delta."""
    if value is None:
        return ("", "#64748B")
    if value > 0:
        return ("▲ ", "#DC2626")
    if value < 0:
        return ("▼ ", "#16A34A")
    return ("- ", "#475569")


def _build_kpi_context(analytics: PriceAnalytics | None) -> dict[str, Any]:
    if analytics is None:
        return {}

    wow_arrow, wow_color = _pct_indicator(analytics.wow_pct)
    mom_arrow, mom_color = _pct_indicator(analytics.mom_pct)
    alert_style = _ALERT_STYLES.get(analytics.alert_level, _ALERT_STYLES["NORMAL"])

    return {
        "latest_price": _format_number(analytics.latest_value),
        "wow_text": _format_signed_pct(analytics.wow_pct),
        "wow_arrow": wow_arrow,
        "wow_color": wow_color,
        "mom_text": _format_signed_pct(analytics.mom_pct),
        "mom_arrow": mom_arrow,
        "mom_color": mom_color,
        "alert_label": alert_style["label"],
        "alert_bg": alert_style["bg"],
        "alert_fg": alert_style["fg"],
        "alert_border": alert_style["border"],
        "min_value": _format_number(analytics.min_value),
        "max_value": _format_number(analytics.max_value),
        "ma_short": _format_number(analytics.ma_short) if analytics.ma_short is not None else "",
        "ma_long": _format_number(analytics.ma_long) if analytics.ma_long is not None else "",
    }


def _resolve_chart_src(payload: NewsletterPayload, inline_base64_image: bool) -> str | None:
    if not payload.chart_image_path:
        return None
    chart_path = Path(payload.chart_image_path)
    if not chart_path.is_file():
        return None
    if inline_base64_image:
        encoded = base64.b64encode(chart_path.read_bytes()).decode("ascii")
        return f"data:image/png;base64,{encoded}"
    return f"cid:{payload.chart_cid}"


def _sanitize_keyword(keyword: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", (keyword or "").strip())
    cleaned = cleaned.strip("_")
    return cleaned or "market"


def render_newsletter_html(
    payload: NewsletterPayload,
    inline_base64_image: bool = False,
) -> str:
    """Render an Outlook-compatible card-news HTML string from NewsletterPayload."""
    env = Environment(
        loader=FileSystemLoader(str(_TEMPLATES_DIR)),
        autoescape=True,
    )
    template = env.get_template("card_newsletter.html")

    chart_src = _resolve_chart_src(payload, inline_base64_image=inline_base64_image)
    kpi = _build_kpi_context(payload.price_analytics)

    return template.render(
        title=payload.title,
        subtitle=payload.subtitle,
        issue_date=payload.issue_date,
        keyword=payload.keyword,
        author=payload.author,
        organization=payload.organization,
        analysis=payload.analysis,
        price_analytics=payload.price_analytics,
        chart_src=chart_src,
        kpi=kpi,
        generated_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
    )


def save_newsletter_html(
    html_content: str,
    output_dir: str | Path,
    keyword: str,
) -> Path:
    """Persist rendered HTML to UTF-8 file and return its Path."""
    target_dir = Path(output_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_kw = _sanitize_keyword(keyword)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = target_dir / f"newsletter_{safe_kw}_{timestamp}.html"
    out_path.write_text(html_content, encoding="utf-8")
    return out_path
