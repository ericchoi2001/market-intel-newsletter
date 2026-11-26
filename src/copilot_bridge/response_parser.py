"""Robust 3-tier parser for Copilot Agent responses and deterministic offline fallback."""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from src.models import CopilotAnalysisResult, CuratedNewsSummary, NewsItem, PriceAnalytics

_JSON_DELIMITER_RE = re.compile(
    r"---COPILOT_JSON_START---\s*(.*?)\s*---COPILOT_JSON_END---",
    re.DOTALL | re.IGNORECASE,
)
_FENCED_JSON_RE = re.compile(
    r"```(?:json)?\s*(.*?)\s*```",
    re.DOTALL | re.IGNORECASE,
)
_EXPECTED_KEYS = {
    "executive_summary",
    "market_outlook",
    "top_news",
    "policy_checks",
    "action_items",
}


def _normalize_title(title: str) -> str:
    return re.sub(r"[\W_]+", "", title.lower())


def _match_fallback_news(
    title: str,
    fallback_news: list[NewsItem] | None,
) -> Optional[NewsItem]:
    if not title or not fallback_news:
        return None

    target_norm = _normalize_title(title)
    if not target_norm:
        return None

    for item in fallback_news:
        if _normalize_title(item.title) == target_norm:
            return item

    for item in fallback_news:
        cand_norm = _normalize_title(item.title)
        if cand_norm and (target_norm in cand_norm or cand_norm in target_norm):
            return item

    return None


def _coerce_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return "\n".join(str(v).strip() for v in value if v is not None and str(v).strip())
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()


def _coerce_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        result: list[str] = []
        for entry in value:
            if entry is None:
                continue
            if isinstance(entry, dict):
                parts = [f"{k}: {v}" for k, v in entry.items() if v not in (None, "")]
                text = " | ".join(parts)
            else:
                text = str(entry).strip()
            text = re.sub(r"^[-*•]\s+", "", text).strip()
            if text:
                result.append(text)
        return result
    if isinstance(value, str):
        lines = [
            re.sub(r"^(?:[-*•]|\d+[.)])\s*", "", line).strip()
            for line in value.splitlines()
        ]
        return [line for line in lines if line]
    return [str(value).strip()]


def _to_curated_news_list(
    raw_items: Any,
    fallback_news: list[NewsItem] | None,
) -> list[CuratedNewsSummary]:
    if not isinstance(raw_items, list):
        return []

    curated: list[CuratedNewsSummary] = []
    for entry in raw_items:
        if isinstance(entry, dict):
            title = _coerce_str(entry.get("title") or entry.get("headline") or "")
            if not title:
                continue
            matched = _match_fallback_news(title, fallback_news)
            source = _coerce_str(entry.get("source")) or (matched.source if matched else "미상")
            url = _coerce_str(entry.get("url")) or (matched.url if matched else "")
            published_at = _coerce_str(entry.get("published_at") or entry.get("date")) or (
                matched.published_at if matched else ""
            )
            key_point = _coerce_str(entry.get("key_point") or entry.get("summary"))
            business_impact = _coerce_str(
                entry.get("business_impact") or entry.get("impact")
            )
            tag = _coerce_str(entry.get("tag")) or (matched.category if matched else "핵심")
            curated.append(
                CuratedNewsSummary(
                    title=title,
                    source=source,
                    url=url,
                    published_at=published_at,
                    key_point=key_point,
                    business_impact=business_impact,
                    tag=tag,
                )
            )
        elif isinstance(entry, str) and entry.strip():
            title = entry.strip()
            matched = _match_fallback_news(title, fallback_news)
            curated.append(
                CuratedNewsSummary(
                    title=title,
                    source=matched.source if matched else "Copilot 요약",
                    url=matched.url if matched else "",
                    published_at=matched.published_at if matched else "",
                    key_point="",
                    business_impact="",
                    tag=matched.category if matched else "핵심",
                )
            )
    return curated


def _fallback_top_news(
    fallback_news: list[NewsItem] | None,
    limit: int = 5,
) -> list[CuratedNewsSummary]:
    if not fallback_news:
        return []
    selected = [item for item in fallback_news if item.selected]
    pool = selected if selected else list(fallback_news)
    result: list[CuratedNewsSummary] = []
    for item in pool[:limit]:
        result.append(
            CuratedNewsSummary(
                title=item.title,
                source=item.source,
                url=item.url,
                published_at=item.published_at,
                key_point=item.summary.strip() if item.summary else item.title,
                business_impact="관련 시장 수급 및 원가 영향 모니터링 필요",
                tag=item.category or "핵심",
            )
        )
    return result


def _try_parse_json_dict(candidate: str) -> Optional[dict[str, Any]]:
    text = candidate.strip()
    if not text:
        return None

    attempts = [text, re.sub(r",\s*([}\]])", r"\1", text)]
    for attempt in attempts:
        try:
            parsed = json.loads(attempt)
            if isinstance(parsed, dict) and (_EXPECTED_KEYS & set(parsed.keys())):
                return parsed
        except json.JSONDecodeError:
            continue
    return None


def _extract_json_payload(raw_text: str) -> Optional[dict[str, Any]]:
    # 1a. Explicit Copilot delimiter block
    delim_match = _JSON_DELIMITER_RE.search(raw_text)
    if delim_match:
        inner = delim_match.group(1).strip()
        fenced_inner = _FENCED_JSON_RE.search(inner)
        if fenced_inner:
            parsed = _try_parse_json_dict(fenced_inner.group(1))
            if parsed is not None:
                return parsed
        parsed = _try_parse_json_dict(inner)
        if parsed is not None:
            return parsed

    # 1b. Markdown fenced code blocks
    for fence_match in _FENCED_JSON_RE.finditer(raw_text):
        parsed = _try_parse_json_dict(fence_match.group(1))
        if parsed is not None:
            return parsed

    # 1c. Raw JSON object or outermost {...} substring
    parsed = _try_parse_json_dict(raw_text)
    if parsed is not None:
        return parsed

    first_brace = raw_text.find("{")
    last_brace = raw_text.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        return _try_parse_json_dict(raw_text[first_brace : last_brace + 1])

    return None


def _classify_markdown_heading(heading_text: str) -> Optional[str]:
    norm = re.sub(r"[\s*_`:#-]+", "", heading_text.lower())
    if any(k in norm for k in ("핵심요약", "executivesummary", "종합요약", "요약")):
        return "executive_summary"
    if any(k in norm for k in ("시장전망", "marketoutlook", "향후전망", "전망")):
        return "market_outlook"
    if any(k in norm for k in ("주요뉴스", "핵심뉴스", "topnews", "뉴스큐레이션", "큐레이션")):
        return "top_news"
    if any(k in norm for k in ("사내규정", "규정점검", "policy", "리스크점검", "규정")):
        return "policy_checks"
    if any(k in norm for k in ("액션아이템", "actionitems", "권고사항", "권고", "대응방안", "실행과제")):
        return "action_items"
    return None


def _parse_markdown_news_lines(
    body: str,
    fallback_news: list[NewsItem] | None,
) -> list[CuratedNewsSummary]:
    items: list[CuratedNewsSummary] = []
    current_lines: list[str] = []

    def _flush(block_lines: list[str]) -> None:
        if not block_lines:
            return
        first_line = block_lines[0]
        first_clean = re.sub(r"^(?:[-*•]|\d+[.)])\s*", "", first_line).strip()
        if not first_clean:
            return

        url = ""
        md_link = re.search(r"\[([^\]]+)\]\((https?://[^)]+)\)", first_clean)
        if md_link:
            title = md_link.group(1).strip()
            url = md_link.group(2).strip()
        else:
            raw_url = re.search(r"(https?://\S+)", first_clean)
            if raw_url:
                url = raw_url.group(1).rstrip(").,;")
            title = re.sub(r"\*\*([^*]+)\*\*", r"\1", first_clean)
            title = re.sub(r"\s*\(?(?:https?://\S+)\)?", "", title).strip(" -|:")

        source = ""
        source_match = re.search(r"\[([^\]]+)\]\s*$", title)
        if source_match and not url:
            source = source_match.group(1).strip()
            title = title[: source_match.start()].strip()

        rest_text = " ".join(
            re.sub(r"^[-*•]\s*", "", ln).strip() for ln in block_lines[1:] if ln.strip()
        )
        if not url and rest_text:
            url_match = re.search(r"(https?://\S+)", rest_text)
            if url_match:
                url = url_match.group(1).rstrip(").,;")

        impact = ""
        key_point = rest_text
        if "시사점:" in rest_text or "영향:" in rest_text:
            parts = re.split(r"(?:시사점|영향)\s*:\s*", rest_text, maxsplit=1)
            key_point = parts[0].strip(" |;/")
            impact = parts[1].strip() if len(parts) > 1 else ""

        matched = _match_fallback_news(title, fallback_news)
        if not url and matched:
            url = matched.url
        if not source:
            source = matched.source if matched else "Copilot 요약"

        items.append(
            CuratedNewsSummary(
                title=title,
                source=source,
                url=url,
                published_at=matched.published_at if matched else "",
                key_point=key_point,
                business_impact=impact,
                tag=matched.category if matched else "핵심",
            )
        )

    for raw_line in body.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        is_top_item = bool(re.match(r"^(?:\d+[.)]|[-*•])\s+", stripped)) and not raw_line.startswith("  ")
        if is_top_item:
            _flush(current_lines)
            current_lines = [stripped]
        else:
            current_lines.append(stripped)
    _flush(current_lines)
    return items


def _try_parse_markdown_sections(
    raw_text: str,
    fallback_news: list[NewsItem] | None,
    price_analytics: Optional[PriceAnalytics],
) -> Optional[CopilotAnalysisResult]:
    sections: dict[str, list[str]] = {}
    current_key: Optional[str] = None

    heading_re = re.compile(r"^\s*(?:#{1,4}\s+(.+?)|\*\*([^*]+)\*\*\s*:?)\s*$")
    for line in raw_text.splitlines():
        match = heading_re.match(line)
        if match:
            heading_label = (match.group(1) or match.group(2) or "").strip()
            section_key = _classify_markdown_heading(heading_label)
            if section_key is not None:
                current_key = section_key
                sections.setdefault(current_key, [])
                continue
        if current_key is not None:
            sections[current_key].append(line)

    if not sections:
        return None

    exec_summary = "\n".join(sections.get("executive_summary", [])).strip()
    outlook = "\n".join(sections.get("market_outlook", [])).strip()
    news_body = "\n".join(sections.get("top_news", [])).strip()
    policy_body = "\n".join(sections.get("policy_checks", [])).strip()
    action_body = "\n".join(sections.get("action_items", [])).strip()

    top_news = _parse_markdown_news_lines(news_body, fallback_news) if news_body else []
    if not top_news and fallback_news:
        top_news = _fallback_top_news(fallback_news, limit=5)

    policy_checks = _coerce_str_list(policy_body)
    if not policy_checks and price_analytics and price_analytics.triggered_rules:
        policy_checks = list(price_analytics.triggered_rules)

    action_items = _coerce_str_list(action_body)

    if not exec_summary:
        exec_summary = outlook or raw_text.strip()[:500]

    return CopilotAnalysisResult(
        executive_summary=exec_summary,
        market_outlook=outlook,
        top_news=top_news,
        policy_checks=policy_checks,
        action_items=action_items,
        raw_text=raw_text,
        is_fallback=False,
    )


def parse_copilot_response(
    raw_text: str,
    fallback_news: list[NewsItem] | None = None,
    price_analytics: Optional[PriceAnalytics] = None,
) -> CopilotAnalysisResult:
    """Parse M365 Copilot Agent response using a resilient 3-tier strategy."""
    if not raw_text or not raw_text.strip():
        inferred_keyword = (
            price_analytics.name
            if price_analytics
            else (
                fallback_news[0].keyword
                if fallback_news and fallback_news[0].keyword
                else "시장 동향"
            )
        )
        return build_fallback_analysis(
            keyword=inferred_keyword,
            news_items=fallback_news or [],
            price_analytics=price_analytics,
        )

    # Tier 1: JSON extraction (delimited, fenced, or raw JSON)
    payload = _extract_json_payload(raw_text)
    if payload is not None:
        exec_summary = _coerce_str(payload.get("executive_summary"))
        market_outlook = _coerce_str(payload.get("market_outlook"))
        top_news = _to_curated_news_list(payload.get("top_news"), fallback_news)
        if not top_news and fallback_news:
            top_news = _fallback_top_news(fallback_news, limit=5)

        policy_checks = _coerce_str_list(payload.get("policy_checks"))
        if not policy_checks and price_analytics and price_analytics.triggered_rules:
            policy_checks = list(price_analytics.triggered_rules)

        action_items = _coerce_str_list(payload.get("action_items"))

        if not exec_summary:
            exec_summary = market_outlook or "Copilot Agent 응답 요약을 확인해 주세요."

        return CopilotAnalysisResult(
            executive_summary=exec_summary,
            market_outlook=market_outlook,
            top_news=top_news,
            policy_checks=policy_checks,
            action_items=action_items,
            raw_text=raw_text,
            is_fallback=False,
        )

    # Tier 2: Structured Markdown sections
    md_result = _try_parse_markdown_sections(raw_text, fallback_news, price_analytics)
    if md_result is not None:
        return md_result

    # Tier 3: Unstructured plain text fallback (never crashes)
    cleaned_text = re.sub(r"\n{3,}", "\n\n", raw_text).strip()
    policy_checks = (
        list(price_analytics.triggered_rules)
        if price_analytics and price_analytics.triggered_rules
        else []
    )
    return CopilotAnalysisResult(
        executive_summary=cleaned_text,
        market_outlook="",
        top_news=_fallback_top_news(fallback_news, limit=5),
        policy_checks=policy_checks,
        action_items=[],
        raw_text=raw_text,
        is_fallback=False,
    )


def build_fallback_analysis(
    keyword: str,
    news_items: list[NewsItem],
    price_analytics: Optional[PriceAnalytics] = None,
) -> CopilotAnalysisResult:
    """Deterministic Korean summary builder for offline testing or skipping Copilot."""
    selected = [item for item in news_items if item.selected]
    pool = selected if selected else list(news_items)
    ranked = sorted(pool, key=lambda item: item.score, reverse=True)
    top_items = ranked[:5]

    curated_news = [
        CuratedNewsSummary(
            title=item.title,
            source=item.source,
            url=item.url,
            published_at=item.published_at,
            key_point=item.summary.strip() if item.summary and item.summary.strip() else item.title,
            business_impact=f"{item.category or '시장동향'} 관련 수급 및 조달 비용 변동성 점검 필요",
            tag=item.category or "핵심",
        )
        for item in top_items
    ]

    if price_analytics is not None:
        wow_txt = f"{price_analytics.wow_pct:+.2f}%" if price_analytics.wow_pct is not None else "N/A"
        mom_txt = f"{price_analytics.mom_pct:+.2f}%" if price_analytics.mom_pct is not None else "N/A"
        executive_summary = (
            f"[{keyword}] 기준일({price_analytics.latest_date}) {price_analytics.name} 가격은 "
            f"{price_analytics.latest_value:,.2f} {price_analytics.unit}로 전주 대비 {wow_txt}, "
            f"전월 대비 {mom_txt} 변동했습니다. 현재 경보 등급은 '{price_analytics.alert_level}'이며 "
            f"({price_analytics.alert_reason}), 선별된 주요 뉴스 {len(curated_news)}건 기준 관련 수급 및 원가 변동성 모니터링이 필요합니다."
        )

        trend_note = "이동평균 데이터 없음"
        if price_analytics.ma_long is not None:
            if price_analytics.latest_value > price_analytics.ma_long:
                trend_note = f"장기 이동평균({price_analytics.ma_long:,.2f})을 상회하는 강세 추세"
            elif price_analytics.latest_value < price_analytics.ma_long:
                trend_note = f"장기 이동평균({price_analytics.ma_long:,.2f})을 하회하는 약세/조정 구간"
            else:
                trend_note = f"장기 이동평균({price_analytics.ma_long:,.2f}) 부근 보합세"

        market_outlook = (
            f"단기·중기 관점에서 {price_analytics.name} 지표는 {trend_note}를 보이고 있습니다. "
            f"기간 내 변동폭({price_analytics.min_value:,.2f} ~ {price_analytics.max_value:,.2f})과 "
            f"최근 뉴스 흐름을 고려할 때 추가 변동성 확대 여부에 대한 선제적 대응이 권장됩니다."
        )

        if price_analytics.triggered_rules:
            policy_checks = list(price_analytics.triggered_rules)
        else:
            policy_checks = [
                f"[정상] '{price_analytics.alert_level}' 등급으로 자동 감지된 사내 규정 임계치 초과 항목이 없습니다."
            ]

        if price_analytics.alert_level == "CRITICAL":
            action_items = [
                "[구매/리스크팀] 금주 내 긴급 현황 보고 및 주요 공급사 계약·단가 조건 재점검",
                "[재무/원가팀] 변동성 시나리오별 월간 원가 영향도 및 헤징 비율 즉시 재산정",
                "[유관부서] 주요 뉴스 원문 확인 후 주간 경영진 브리핑 자료 반영",
            ]
        elif price_analytics.alert_level == "WARNING":
            action_items = [
                "[구매팀] 전월·전주 변동 추이 기반 분할 매입 및 안전재고 수준 검토",
                "[재무/원가팀] 현행 헤징 커버리지 점검 및 임계치 추가 도달 시 대응안 사전 준비",
                "[실무 담당자] 선별된 주요 뉴스 핵심 이슈 추적 및 차주 모니터링 지속",
            ]
        else:
            action_items = [
                "[구매/SCM팀] 현행 조달 계획 및 정상 재고 밴드 유지",
                "[실무 담당자] 주요 뉴스 내 정책·공급망 이슈 후속 보도 정기 모니터링",
            ]
    else:
        executive_summary = (
            f"[{keyword}] 관련 선별 뉴스 {len(curated_news)}건 기준, 시장 내 주요 수급·정책·원가 변수가 확인되었습니다. "
            f"정량 가격 지표가 미연동 상태이므로 뉴스 기반 정성 리스크 점검 결과를 중심으로 브리핑합니다."
        )
        market_outlook = (
            f"'{keyword}' 관련 보도 흐름상 단기 공급망 및 비용 변동 요인이 혼재되어 있어, "
            f"실제 시세 데이터 연계 확인 후 구매·재무 대응 강도를 조정하는 것이 바람직합니다."
        )
        policy_checks = [
            "[안내] 가격 시계열 데이터 미연동으로 정량 임계치 기반 사내 규정 자동 점검은 생략되었습니다."
        ]
        action_items = [
            "[실무 담당자] 관련 원자재/환율 가격 데이터 연동 후 정량 경보 등급 확인",
            "[구매/SCM팀] 선별된 주요 뉴스 기반 공급사 리스크 및 납기 영향도 점검",
        ]

    return CopilotAnalysisResult(
        executive_summary=executive_summary,
        market_outlook=market_outlook,
        top_news=curated_news,
        policy_checks=policy_checks,
        action_items=action_items,
        raw_text="",
        is_fallback=True,
    )
