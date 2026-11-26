"""Copilot Agent Bridge for generating briefing packets and parsing responses."""

from .prompt_builder import build_copilot_briefing_packet, save_briefing_packet
from .response_parser import build_fallback_analysis, parse_copilot_response

__all__ = [
    "build_copilot_briefing_packet",
    "save_briefing_packet",
    "parse_copilot_response",
    "build_fallback_analysis",
]
