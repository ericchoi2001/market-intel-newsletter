"""Outlook and EML dispatching utilities for market intelligence newsletters."""

from src.dispatcher.outlook_sender import (
    dispatch_via_outlook_com,
    export_as_eml,
    is_outlook_com_available,
    parse_recipients,
)

__all__ = [
    "dispatch_via_outlook_com",
    "export_as_eml",
    "is_outlook_com_available",
    "parse_recipients",
]
