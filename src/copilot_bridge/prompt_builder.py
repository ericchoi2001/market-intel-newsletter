"""Prompt/packet builder for Microsoft 365 Copilot Agent Builder."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from src.models import NewsItem, PriceAnalytics


def _fmt_number(value: Optional[float], decimals: int = 2) -> str:
    if value is None:
        return "N/A"
    return f"{value:,.{decimals}f}"


def _fmt_pct(value: Optional[float]) -> str:
    if value is None:
        return "N/A"
    return f"{value:+.2f}%"


def _sanitize_filename_part(text: str, max_len: int = 40) -> str:
    cleaned = re.sub(r"[^\w가-힣-]+", "_", text.strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_-")
    if not cleaned:
        return "briefing"
    return cleaned[:max_len].rstrip("_-") or "briefing"


def _format_price_section(
    price_analytics: Optional[PriceAnalytics],
    business_rules: dict[str, Any] | None,
) -> list[str]:
    lines: list[str] = ["## [확정 수치 데이터 — 임의 재계산 금지]"]

    if price_analytics is None:
        lines.extend(
            [
                "",
                "- 연동된 가격 시계열 데이터가 없습니다. 후보 뉴스 기반의 정성적 시장 동향 및 사내 규정 점검 중심으로 분석해 주세요.",
            ]
        )
        return lines

    unit_currency = f"{price_analytics.unit} ({price_analytics.currency})".strip()
    lines.extend(
        [
            "",
            "> 아래 수치는 Python 정량 엔진에서 사전 계산·검증된 확정값입니다. **절대로 임의로 재계산하거나 수치를 변경하지 말고 그대로 인용하세요.**",
            "",
            "| 항목 | 확정 값 |",
            "|---|---|",
            f"| 지표명 | {price_analytics.name} |",
            f"| 기준일 | {price_analytics.latest_date} |",
            f"| 단위 / 통화 | {unit_currency} |",
            f"| 데이터 출처 | {price_analytics.source} |",
            f"| 최신가 | {_fmt_number(price_analytics.latest_value)} |",
            f"| 직전가 | {_fmt_number(price_analytics.prev_value)} |",
            f"| 전일 대비 (DoD) | {_fmt_pct(price_analytics.dod_pct)} |",
            f"| 전주 대비 (WoW) | {_fmt_pct(price_analytics.wow_pct)} |",
            f"| 전월 대비 (MoM) | {_fmt_pct(price_analytics.mom_pct)} |",
            f"| 전년 대비 (YoY) | {_fmt_pct(price_analytics.yoy_pct)} |",
            f"| 단기 이동평균 (MA Short) | {_fmt_number(price_analytics.ma_short)} |",
            f"| 장기 이동평균 (MA Long) | {_fmt_number(price_analytics.ma_long)} |",
            f"| 기간 최저 / 최고 | {_fmt_number(price_analytics.min_value)} / {_fmt_number(price_analytics.max_value)} |",
            f"| 경보 등급 (Alert Level) | **{price_analytics.alert_level}** |",
            f"| 경보 사유 | {price_analytics.alert_reason} |",
            "",
            "### 자동 감지된 사내 규정/임계치 트리거",
        ]
    )

    if price_analytics.triggered_rules:
        for rule in price_analytics.triggered_rules:
            lines.append(f"- {rule}")
    else:
        lines.append("- 자동 감지된 임계치 초과 항목 없음 (NORMAL)")

    if business_rules:
        thresholds = business_rules.get("price_thresholds", {})
        ma_cfg = business_rules.get("moving_averages", {})
        if thresholds or ma_cfg:
            lines.extend(
                [
                    "",
                    "### 적용된 사내 기준 파라미터 (참고용)",
                    f"- WoW 주의/긴급: ±{thresholds.get('wow_warning_pct', 'N/A')}% / ±{thresholds.get('wow_critical_pct', 'N/A')}%",
                    f"- MoM 주의/긴급: ±{thresholds.get('mom_warning_pct', 'N/A')}% / ±{thresholds.get('mom_critical_pct', 'N/A')}%",
                    f"- YoY 주의/긴급: ±{thresholds.get('yoy_warning_pct', 'N/A')}% / ±{thresholds.get('yoy_critical_pct', 'N/A')}%",
                    f"- 이동평균 윈도우: 단기 {ma_cfg.get('short_window', 'N/A')}일 / 장기 {ma_cfg.get('long_window', 'N/A')}일",
                ]
            )

    return lines


def _format_news_section(news_items: list[NewsItem]) -> list[str]:
    selected_items = [item for item in news_items if item.selected]
    lines: list[str] = [f"## [후보 뉴스 목록] (총 {len(selected_items)}건 선택됨)"]

    if not selected_items:
        lines.extend(["", "- 선택된 후보 뉴스가 없습니다."])
        return lines

    lines.extend(
        [
            "",
            "아래 후보 기사 중 실무 임팩트가 가장 큰 **핵심 뉴스 3~5건**을 선별하고 중복 이슈는 통합해 주세요.",
            "",
        ]
    )

    for idx, item in enumerate(selected_items, start=1):
        summary_text = item.summary.strip() if item.summary and item.summary.strip() else "(요약 없음)"
        lines.extend(
            [
                f"### {idx}. {item.title}",
                f"- **출처**: {item.source} | **게시일**: {item.published_at} | **카테고리**: {item.category}",
                f"- **URL**: {item.url}",
                f"- **요약**: {summary_text}",
                "",
            ]
        )

    return lines


def _format_output_instruction_section() -> list[str]:
    return [
        "## [필수 출력 형식 안내]",
        "",
        "1. 업로드된 **사내 규정/지식 문서(Knowledge)**를 우선 참조하여 규정 준수 여부와 실무 권고사항을 도출하세요.",
        "2. 위 `[확정 수치 데이터]`는 임의로 재계산하거나 변형하지 말고, 제공된 수치와 경보 등급을 그대로 반영하세요.",
        "3. 최종 응답은 Python 파이프라인 자동 파싱을 위해 반드시 아래 구분자(`---COPILOT_JSON_START---` ~ `---COPILOT_JSON_END---`) 안에 유효한 **JSON 객체**로 출력하세요.",
        "",
        "```text",
        "---COPILOT_JSON_START---",
        "{",
        '  "executive_summary": "임원 보고용 핵심 요약 (3~5문장, 확정 수치와 주요 이슈 종합)",',
        '  "market_outlook": "단기·중기 시장 전망 및 주요 리스크 요인 (2~4문장)",',
        '  "top_news": [',
        "    {",
        '      "title": "선별된 기사 제목",',
        '      "source": "언론사/출처",',
        '      "url": "원문 URL 그대로 유지",',
        '      "published_at": "게시일",',
        '      "key_point": "핵심 사실 1~2문장 요약",',
        '      "business_impact": "사내 원가·구매·SCM 관점 시사점",',
        '      "tag": "급등락 | 수급 | 정책 | 환율 | 핵심"',
        "    }",
        "  ],",
        '  "policy_checks": [',
        '    "[규정ID/구분] 사내 규정 대조 결과 및 승인/보고 필요 여부"',
        "  ],",
        '  "action_items": [',
        '    "[담당부서/기한] 구체적 실행 권고사항"',
        "  ]",
        "}",
        "---COPILOT_JSON_END---",
        "```",
        "",
        "※ 만약 JSON 출력이 불가능한 환경이라면 아래 마크다운 제목 구조를 그대로 사용해 작성해 주세요:",
        "`## 핵심 요약` / `## 시장 전망` / `## 주요 뉴스` / `## 사내 규정 점검` / `## 액션 아이템`",
    ]


def build_copilot_briefing_packet(
    keyword: str,
    news_items: list[NewsItem],
    price_analytics: Optional[PriceAnalytics] = None,
    business_rules: dict[str, Any] | None = None,
    custom_instruction: str = "",
) -> str:
    """Build a structured Korean Markdown briefing packet for M365 Copilot Agent Builder."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    selected_count = sum(1 for item in news_items if item.selected)
    extra_note = custom_instruction.strip() if custom_instruction and custom_instruction.strip() else "없음"

    sections: list[str] = [
        "# 사내 마켓 인텔리전스 브리핑 요청 패킷",
        "",
        "## 요청 메타정보",
        f"- **분석 키워드**: {keyword}",
        f"- **패킷 생성일시**: {now_str}",
        f"- **선택된 후보 뉴스**: {selected_count}건 (전체 입력 {len(news_items)}건)",
        f"- **추가 요청사항**: {extra_note}",
        "",
    ]

    sections.extend(_format_price_section(price_analytics, business_rules))
    sections.append("")
    sections.extend(_format_news_section(news_items))
    sections.extend(_format_output_instruction_section())

    return "\n".join(sections).strip() + "\n"


def save_briefing_packet(
    packet_text: str,
    output_dir: str | Path,
    keyword: str,
) -> Path:
    """Save the Copilot briefing packet as a UTF-8 Markdown file with a safe filename."""
    target_dir = Path(output_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    safe_keyword = _sanitize_filename_part(keyword)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"copilot_packet_{safe_keyword}_{timestamp}.md"
    output_path = target_dir / filename
    output_path.write_text(packet_text, encoding="utf-8")
    return output_path
