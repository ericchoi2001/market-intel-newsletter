"""Phase 3 renderer package: executive price charts and Outlook-compatible HTML newsletters."""

from src.renderer.chart_generator import generate_price_chart
from src.renderer.html_renderer import render_newsletter_html, save_newsletter_html

__all__ = [
    "generate_price_chart",
    "render_newsletter_html",
    "save_newsletter_html",
]
