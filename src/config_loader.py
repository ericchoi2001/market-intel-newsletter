"""Configuration loader supporting GitHub defaults + local corporate overrides + .env."""

from __future__ import annotations

import os
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data if isinstance(data, dict) else {}


def load_settings(root: Path | None = None) -> dict[str, Any]:
    """Load config/settings.yaml merged with optional config/local_settings.yaml and env vars."""
    base_dir = root or PROJECT_ROOT
    if load_dotenv is not None:
        env_path = base_dir / ".env"
        if env_path.exists():
            load_dotenv(env_path, override=False)

    settings = _load_yaml(base_dir / "config" / "settings.yaml")
    local_override = _load_yaml(base_dir / "config" / "local_settings.yaml")
    merged = _deep_merge(settings, local_override)

    # Apply environment variable overrides cleanly
    news_cfg = merged.setdefault("news", {})
    if os.getenv("NAVER_CLIENT_ID"):
        news_cfg["naver_client_id"] = os.getenv("NAVER_CLIENT_ID", "").strip()
    if os.getenv("NAVER_CLIENT_SECRET"):
        news_cfg["naver_client_secret"] = os.getenv("NAVER_CLIENT_SECRET", "").strip()

    net_cfg = merged.setdefault("network", {})
    if os.getenv("HTTP_PROXY"):
        net_cfg["http_proxy"] = os.getenv("HTTP_PROXY", "").strip()
    if os.getenv("HTTPS_PROXY"):
        net_cfg["https_proxy"] = os.getenv("HTTPS_PROXY", "").strip()
    ssl_env = os.getenv("SSL_VERIFY")
    if ssl_env is not None and ssl_env.strip() != "":
        net_cfg["ssl_verify"] = ssl_env.strip().lower() not in {"0", "false", "no"}

    return merged


def load_business_rules(root: Path | None = None) -> dict[str, Any]:
    """Load config/business_rules.yaml."""
    base_dir = root or PROJECT_ROOT
    return _load_yaml(base_dir / "config" / "business_rules.yaml")


def get_requests_kwargs(settings: dict[str, Any]) -> dict[str, Any]:
    """Build standard requests kwargs honoring corporate proxy and SSL settings."""
    net = settings.get("network", {})
    proxies: dict[str, str] = {}
    if net.get("http_proxy"):
        proxies["http"] = net["http_proxy"]
    if net.get("https_proxy"):
        proxies["https"] = net["https_proxy"]

    kwargs: dict[str, Any] = {
        "timeout": int(net.get("timeout_seconds", 12)),
        "verify": bool(net.get("ssl_verify", True)),
        "headers": {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "MarketIntelPipeline/1.0 (Internal Corporate Briefing)"
            )
        },
    }
    if proxies:
        kwargs["proxies"] = proxies
    return kwargs
