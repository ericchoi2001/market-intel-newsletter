"""Shared data models (interface contracts) across all pipeline modules."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal, Optional

AlertLevel = Literal["NORMAL", "WARNING", "CRITICAL"]


@dataclass
class NewsItem:
    """Single collected news article."""

    id: str
    title: str
    source: str
    published_at: str  # ISO-8601 string or YYYY-MM-DD HH:MM
    url: str
    summary: str = ""
    keyword: str = ""
    score: float = 0.0
    selected: bool = True
    category: str = "시장동향"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PricePoint:
    """Single historical price observation."""

    date: str  # YYYY-MM-DD
    value: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TickerCandidate:
    """Resolved market ticker candidate for a user keyword."""

    ticker: str
    name: str
    unit: str = ""
    currency: str = "USD"
    category: str = "원자재/지수"
    match_type: str = "catalog"  # "catalog" | "yahoo_search"
    note: str = ""
    sample_csv: str = ""
    suggested_news_query: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PriceSeries:
    """Raw price time series returned by a collector."""

    name: str
    unit: str
    currency: str
    source: str
    ticker: str = ""
    points: list[PricePoint] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PriceAnalytics:
    """Deterministic analytics & policy triggers computed from a PriceSeries."""

    name: str
    unit: str
    currency: str
    source: str
    latest_date: str
    latest_value: float
    prev_value: Optional[float] = None
    dod_pct: Optional[float] = None
    wow_pct: Optional[float] = None
    mom_pct: Optional[float] = None
    yoy_pct: Optional[float] = None
    ma_short: Optional[float] = None
    ma_long: Optional[float] = None
    min_value: float = 0.0
    max_value: float = 0.0
    alert_level: AlertLevel = "NORMAL"
    alert_reason: str = "정상 범위 내 변동"
    triggered_rules: list[str] = field(default_factory=list)
    points: list[PricePoint] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CuratedNewsSummary:
    """News highlight curated by Copilot Agent (or fallback summarizer)."""

    title: str
    source: str
    url: str = ""
    published_at: str = ""
    key_point: str = ""
    business_impact: str = ""
    tag: str = "핵심"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CopilotAnalysisResult:
    """Structured analysis parsed from Copilot Agent response (or local fallback)."""

    executive_summary: str
    market_outlook: str = ""
    top_news: list[CuratedNewsSummary] = field(default_factory=list)
    policy_checks: list[str] = field(default_factory=list)
    action_items: list[str] = field(default_factory=list)
    raw_text: str = ""
    is_fallback: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class NewsletterPayload:
    """Complete input required to render an Outlook-compatible card newsletter."""

    title: str
    subtitle: str
    issue_date: str  # YYYY-MM-DD
    keyword: str
    author: str
    organization: str
    analysis: CopilotAnalysisResult
    price_analytics: Optional[PriceAnalytics] = None
    chart_image_path: Optional[str] = None
    chart_cid: str = "price_trend_chart"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DispatchResult:
    """Result returned by the Outlook dispatcher."""

    success: bool
    mode: str  # "outlook_draft" | "outlook_send" | "eml_export" | "html_export"
    message: str
    output_path: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
