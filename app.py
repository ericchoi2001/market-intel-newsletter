"""Beginner-friendly 4-Step Streamlit Web UI for Corporate Market Intelligence & Card News."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from src.collectors.ticker_resolver import match_catalog_tickers, search_yahoo_tickers
from src.config_loader import PROJECT_ROOT, load_business_rules, load_settings
from src.copilot_bridge import (
    build_copilot_briefing_packet,
    build_fallback_analysis,
    parse_copilot_response,
    save_briefing_packet,
)
from src.dispatcher import (
    dispatch_via_outlook_com,
    export_as_eml,
    is_outlook_com_available,
    parse_recipients,
)
from src.models import (
    CopilotAnalysisResult,
    DispatchResult,
    NewsItem,
    NewsletterPayload,
    PriceAnalytics,
)
from src.pipeline import run_briefing_pipeline
from src.renderer import render_newsletter_html
from src.utils import (
    format_number,
    format_signed_pct,
    now_kst,
    sanitize_filename_slug,
    save_env_values,
)

st.set_page_config(
    page_title="사내 마켓 인텔리전스 & 카드뉴스",
    page_icon="📊",
    layout="wide",
)

CUSTOM_PRESET_LABEL = "직접 입력 (Custom)"
CUSTOM_RECIPIENT_LABEL = "직접 입력"
PRICE_MODE_AUTO = "자동 시세 조회 (API + 샘플 폴백)"
PRICE_MODE_UPLOAD = "사내 가격 Excel/CSV 업로드"
PRICE_MODE_NONE = "가격 데이터 제외 (뉴스만)"
_PRICE_MODE_TO_PIPELINE = {
    PRICE_MODE_AUTO: "auto",
    PRICE_MODE_UPLOAD: "upload",
    PRICE_MODE_NONE: "none",
}

_APP_CSS = """
<style>
    .block-container { padding-top: 1.5rem; padding-bottom: 2.5rem; }
    .corp-banner {
        background: linear-gradient(135deg, #0F2942 0%, #1E3A5F 100%);
        border-top: 4px solid #E5A00D;
        border-radius: 10px;
        padding: 1.15rem 1.45rem;
        margin-bottom: 1.1rem;
        color: #FFFFFF;
    }
    .corp-banner-org {
        font-size: 0.78rem; font-weight: 700; letter-spacing: 0.06em;
        color: #FCD34D; text-transform: uppercase; margin-bottom: 0.25rem;
    }
    .corp-banner-title { font-size: 1.45rem; font-weight: 700; margin: 0; color: #FFFFFF; }
    .corp-banner-sub { font-size: 0.9rem; color: #CBD5E1; margin-top: 0.35rem; margin-bottom: 0; }
    .step-header {
        display: flex; align-items: center; gap: 0.6rem;
        margin-top: 0.25rem; margin-bottom: 0.75rem; padding-bottom: 0.45rem;
        border-bottom: 2px solid #E2E8F0;
    }
    .step-badge {
        display: inline-block; background-color: #0F2942; color: #FCD34D;
        font-size: 0.76rem; font-weight: 700; padding: 0.2rem 0.6rem; border-radius: 999px;
    }
    .step-title { font-size: 1.15rem; font-weight: 700; color: #0F2942; }
    .guide-card {
        background-color: #F8FAFC; border: 1px solid #E2E8F0;
        border-left: 4px solid #0F2942; border-radius: 8px;
        padding: 0.9rem 1rem; height: 100%;
    }
    .guide-card-num { font-size: 0.78rem; font-weight: 700; color: #B45309; margin-bottom: 0.25rem; }
    .guide-card-title { font-size: 0.98rem; font-weight: 700; color: #0F2942; margin-bottom: 0.3rem; }
    .guide-card-body { font-size: 0.86rem; color: #475569; line-height: 1.45; }
    .status-pill {
        display: inline-block; padding: 0.2rem 0.65rem; border-radius: 999px;
        font-size: 0.8rem; font-weight: 600; margin-bottom: 0.5rem;
    }
    .pill-ok { background-color: #DCFCE7; color: #166534; border: 1px solid #86EFAC; }
    .pill-warn { background-color: #FEF3C7; color: #92400E; border: 1px solid #FCD34D; }
</style>
"""


def _format_subject(template: str, keyword: str, issue_date: str) -> str:
    kw = (keyword or "마켓 브리핑").strip()
    try:
        return template.format(keyword=kw, issue_date=issue_date)
    except Exception:
        return f"[마켓 브리핑] {kw} 주요 뉴스 & 가격 트렌드 ({issue_date})"


def _render_step_header(badge: str, title: str) -> None:
    st.markdown(
        f'<div class="step-header">'
        f'<span class="step-badge">{badge}</span>'
        f'<span class="step-title">{title}</span>'
        f"</div>",
        unsafe_allow_html=True,
    )


def _load_agent_instructions() -> str:
    inst_path = PROJECT_ROOT / "copilot_agent" / "agent_instructions.md"
    if inst_path.is_file():
        return inst_path.read_text(encoding="utf-8")
    return "copilot_agent/agent_instructions.md 파일을 찾을 수 없습니다."


def _apply_pending_updates() -> None:
    """Apply queued widget-key updates before any Streamlit widgets are instantiated."""
    pending = st.session_state.get("_pending_updates")
    if isinstance(pending, dict) and pending:
        for key, value in pending.items():
            st.session_state[key] = value
        st.session_state["_pending_updates"] = {}


def _queue_updates(updates: dict[str, Any]) -> None:
    pending = st.session_state.get("_pending_updates")
    if not isinstance(pending, dict):
        pending = {}
    pending.update(updates)
    st.session_state["_pending_updates"] = pending


def _queue_editor_updates(analysis: CopilotAnalysisResult) -> None:
    _queue_updates(
        {
            "edit_exec_summary": analysis.executive_summary,
            "edit_market_outlook": analysis.market_outlook,
            "edit_policy_checks": "\n".join(analysis.policy_checks),
            "edit_action_items": "\n".join(analysis.action_items),
        }
    )


def _sync_analysis_from_editor() -> CopilotAnalysisResult | None:
    analysis: CopilotAnalysisResult | None = st.session_state.get("analysis_result")
    if analysis is None:
        return None

    if "edit_exec_summary" in st.session_state:
        analysis.executive_summary = str(st.session_state["edit_exec_summary"]).strip()
    if "edit_market_outlook" in st.session_state:
        analysis.market_outlook = str(st.session_state["edit_market_outlook"]).strip()
    if "edit_policy_checks" in st.session_state:
        analysis.policy_checks = [
            line.strip()
            for line in str(st.session_state["edit_policy_checks"]).splitlines()
            if line.strip()
        ]
    if "edit_action_items" in st.session_state:
        analysis.action_items = [
            line.strip()
            for line in str(st.session_state["edit_action_items"]).splitlines()
            if line.strip()
        ]
    st.session_state["analysis_result"] = analysis
    return analysis


def _refresh_copilot_packet(rules: dict[str, Any]) -> str:
    packet = build_copilot_briefing_packet(
        keyword=st.session_state.get("keyword", "") or "시장 동향",
        news_items=st.session_state.get("news_items", []),
        price_analytics=st.session_state.get("price_analytics"),
        business_rules=rules,
        custom_instruction=st.session_state.get("custom_instruction", ""),
    )
    st.session_state["copilot_packet"] = packet
    return packet


def _on_news_selection_updated(news_items: list[NewsItem], rules: dict[str, Any]) -> None:
    st.session_state["news_items"] = news_items
    _refresh_copilot_packet(rules)
    current_analysis: CopilotAnalysisResult | None = st.session_state.get("analysis_result")
    if current_analysis is not None and current_analysis.is_fallback:
        refreshed = build_fallback_analysis(
            keyword=st.session_state.get("keyword", "") or "시장 동향",
            news_items=news_items,
            price_analytics=st.session_state.get("price_analytics"),
        )
        st.session_state["analysis_result"] = refreshed
        _queue_editor_updates(refreshed)


def _init_session_state(settings: dict[str, Any]) -> None:
    presets: list[dict[str, Any]] = settings.get("presets", [])
    first_preset = presets[0] if presets else {}
    default_keyword = str(first_preset.get("keyword", "알루미늄 가격 캔 원자재"))

    news_cfg = settings.get("news", {})
    outlook_cfg = settings.get("outlook", {})
    subject_tpl = str(
        outlook_cfg.get(
            "default_subject_template",
            "[마켓 브리핑] {keyword} 주요 뉴스 & 가격 트렌드 ({issue_date})",
        )
    )
    recipient_groups: dict[str, dict[str, list[str]]] = outlook_cfg.get("recipient_groups", {})
    first_group = next(iter(recipient_groups.keys()), CUSTOM_RECIPIENT_LABEL)
    first_group_cfg = recipient_groups.get(first_group, {})
    today_str = now_kst().strftime("%Y-%m-%d")

    default_days = int(news_cfg.get("default_days", 7))
    if default_days not in (3, 7, 14, 30):
        default_days = 7

    defaults: dict[str, Any] = {
        "_pending_updates": {},
        "_copilot_flash": None,
        "keyword": default_keyword,
        "news_items": [],
        "news_notices": [],
        "price_analytics": None,
        "price_notices": [],
        "chart_path": None,
        "copilot_packet": "",
        "copilot_raw_input": "",
        "analysis_result": None,
        "last_dispatch_result": None,
        "yahoo_candidates": [],
        "selected_preset": str(first_preset.get("name", CUSTOM_PRESET_LABEL)),
        "offline_demo_mode": False,
        "naver_cid_input": str(news_cfg.get("naver_client_id", "") or "").strip(),
        "naver_csec_input": str(news_cfg.get("naver_client_secret", "") or "").strip(),
        "days": default_days,
        "price_source_mode": PRICE_MODE_AUTO,
        "price_name": str(first_preset.get("price_name", "알루미늄 선물 (LME/COMEX Proxy)")),
        "price_ticker": str(first_preset.get("ticker", "ALI=F")),
        "price_unit": str(first_preset.get("unit", "USD/ton")),
        "price_currency": str(first_preset.get("currency", "USD")),
        "sample_csv": str(first_preset.get("sample_csv", "sample_data/sample_price_aluminum.csv")),
        "custom_instruction": "",
        "newsletter_subject": _format_subject(subject_tpl, default_keyword, today_str),
        "newsletter_subtitle": f"{default_keyword} 주간·수시 마켓 인텔리전스 브리핑",
        "newsletter_author": str(settings.get("app", {}).get("default_author", "실무 담당자")),
        "recipient_group": first_group,
        "to_input": "; ".join(first_group_cfg.get("to", [])),
        "cc_input": "; ".join(first_group_cfg.get("cc", [])),
        "confirm_immediate_send": False,
        "eml_bytes": None,
        "eml_filename": "",
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _apply_preset_selection(
    preset_map: dict[str, dict[str, Any]],
    subject_tpl: str,
) -> None:
    chosen = st.session_state.get("selected_preset", CUSTOM_PRESET_LABEL)
    if chosen == CUSTOM_PRESET_LABEL or chosen not in preset_map:
        return

    preset = preset_map[chosen]
    kw = str(preset.get("keyword", "")).strip()
    today_str = now_kst().strftime("%Y-%m-%d")

    st.session_state["keyword"] = kw
    st.session_state["price_name"] = str(preset.get("price_name", ""))
    st.session_state["price_ticker"] = str(preset.get("ticker", ""))
    st.session_state["price_unit"] = str(preset.get("unit", ""))
    st.session_state["price_currency"] = str(preset.get("currency", ""))
    st.session_state["sample_csv"] = str(preset.get("sample_csv", ""))
    st.session_state["yahoo_candidates"] = []
    st.session_state["newsletter_subject"] = _format_subject(subject_tpl, kw, today_str)
    st.session_state["newsletter_subtitle"] = f"{kw} 주간·수시 마켓 인텔리전스 브리핑"


def _apply_recipient_group(recipient_groups: dict[str, dict[str, list[str]]]) -> None:
    group_name = st.session_state.get("recipient_group", CUSTOM_RECIPIENT_LABEL)
    if group_name == CUSTOM_RECIPIENT_LABEL or group_name not in recipient_groups:
        return
    grp = recipient_groups[group_name]
    st.session_state["to_input"] = "; ".join(grp.get("to", []))
    st.session_state["cc_input"] = "; ".join(grp.get("cc", []))


def _render_sidebar(settings: dict[str, Any]) -> None:
    app_cfg = settings.get("app", {})
    news_cfg = settings.get("news", {})
    app_title = str(app_cfg.get("title", "사내 마켓 인텔리전스 & 카드뉴스"))
    org_name = str(app_cfg.get("organization", "Market Intelligence Team"))

    presets: list[dict[str, Any]] = settings.get("presets", [])
    preset_map = {str(p["name"]): p for p in presets if "name" in p}
    preset_options = [*preset_map.keys(), CUSTOM_PRESET_LABEL]
    subject_tpl = str(
        settings.get("outlook", {}).get(
            "default_subject_template",
            "[마켓 브리핑] {keyword} 주요 뉴스 & 가격 트렌드 ({issue_date})",
        )
    )

    with st.sidebar:
        st.markdown(f"### 📊 {app_title}")
        st.caption(f"소속 조직: **{org_name}**")
        st.divider()

        st.selectbox(
            "🎯 분석 주제 프리셋",
            options=preset_options,
            key="selected_preset",
            on_change=_apply_preset_selection,
            args=(preset_map, subject_tpl),
            help="자주 확인하는 원자재/환율 프리셋을 고르면 키워드와 시세 지표가 자동 입력됩니다.",
        )

        st.checkbox(
            "오프라인 데모 모드 (샘플 데이터만 사용)",
            key="offline_demo_mode",
            help="사내 방화벽으로 외부 뉴스·시세 접속이 차단되었거나 빠른 테스트가 필요할 때 체크하세요.",
        )
        if st.session_state.get("offline_demo_mode"):
            st.info("🛡️ **오프라인 데모 모드 활성화됨**\n외부 네트워크 호출 없이 `sample_data/`의 샘플 파일만 사용합니다.")

        has_naver = bool(
            str(news_cfg.get("naver_client_id", "") or "").strip()
            and str(news_cfg.get("naver_client_secret", "") or "").strip()
        )
        if has_naver:
            st.caption("✅ Naver 뉴스 API 연동됨")
        else:
            st.caption("⚪ Naver API 미설정 — Google 뉴스만 사용 중")

        with st.expander("🔑 Naver 뉴스 API 설정 (선택)", expanded=False):
            st.markdown(
                "1. `developers.naver.com` 로그인 → Application 등록 → **검색** 선택\n"
                "2. WEB 환경 `http://localhost` 입력\n"
                "3. 발급받은 Client ID / Secret을 아래에 입력 후 저장"
            )
            st.text_input("Naver Client ID", key="naver_cid_input")
            st.text_input("Naver Client Secret", type="password", key="naver_csec_input")
            if st.button("💾 .env 파일에 저장", use_container_width=True):
                cid = (st.session_state.get("naver_cid_input") or "").strip()
                csec = (st.session_state.get("naver_csec_input") or "").strip()
                save_env_values(
                    PROJECT_ROOT / ".env",
                    {"NAVER_CLIENT_ID": cid, "NAVER_CLIENT_SECRET": csec},
                )
                os.environ["NAVER_CLIENT_ID"] = cid
                os.environ["NAVER_CLIENT_SECRET"] = csec
                st.success("저장 완료! .env 파일은 GitHub에 업로드되지 않으며 다음 수집부터 Naver 뉴스가 함께 수집됩니다.")

        st.divider()

        with st.expander("📖 처음 사용하시나요? (4단계 요약)", expanded=False):
            st.markdown(
                """
1. **1️⃣ 키워드 & 데이터 수집**: 프리셋을 고르거나 키워드를 입력한 뒤 **[수집 & 기본 카드뉴스 한 번에 만들기]** 버튼을 누르세요.
2. **2️⃣ 뉴스 선별 & 가격 Trend**: 가격 차트·경보 등급을 확인하고 카드뉴스에 담을 기사만 체크하세요.
3. **3️⃣ 회사 Copilot Agent 연계**: (선택) 브리핑 패킷을 사내 Copilot Agent에 붙여넣어 사내 규정 기반 심층 요약으로 고도화하세요.
4. **4️⃣ 카드뉴스 미리보기 & Outlook 배포**: 완성된 카드뉴스를 확인한 뒤 **Outlook 초안 열기** 또는 **.eml 저장**으로 공유하세요.
                """.strip()
            )

        with st.expander("🤖 Copilot Agent 지침서 보기", expanded=False):
            st.caption("M365 Copilot Agent Builder의 **Instructions(지침)** 항목에 아래 내용을 그대로 복사해 등록하세요.")
            st.code(_load_agent_instructions(), language="markdown")


def _render_auto_price_controls(settings: dict[str, Any]) -> None:
    c1, c2, c3, c4 = st.columns([2, 1.2, 1.2, 0.9])
    with c1:
        st.text_input("가격 지표명", key="price_name", placeholder="예: 알루미늄 선물")
    with c2:
        st.text_input("시세 티커 (Yahoo)", key="price_ticker", placeholder="예: ALI=F")
    with c3:
        st.text_input("단위", key="price_unit", placeholder="예: USD/ton")
    with c4:
        st.text_input("통화", key="price_currency", placeholder="예: USD")

    keyword_now = (st.session_state.get("keyword") or "").strip()
    current_ticker = (st.session_state.get("price_ticker") or "").strip()
    catalog_matches = match_catalog_tickers(keyword_now)
    if catalog_matches:
        cand = catalog_matches[0]
        if cand.ticker != current_ticker:
            rec_col1, rec_col2 = st.columns([3.2, 1])
            with rec_col1:
                st.info(f"🎯 키워드 자동 추천: {cand.name} ({cand.ticker} · {cand.unit})")
            with rec_col2:
                if st.button("✨ 추천 티커 적용", key="apply_catalog_ticker_btn", use_container_width=True):
                    _queue_updates(
                        {
                            "price_ticker": cand.ticker,
                            "price_name": cand.name,
                            "price_unit": cand.unit,
                            "price_currency": cand.currency,
                            "sample_csv": cand.sample_csv,
                        }
                    )
                    st.rerun()

    offline_mode = bool(st.session_state.get("offline_demo_mode", False))
    if st.button(
        "🔎 Yahoo 실시간 티커 검색",
        key="yahoo_search_btn",
        disabled=offline_mode,
        help="키워드로 Yahoo Finance 종목·원자재 티커를 실시간 검색합니다 (오프라인 모드에서는 비활성화).",
    ):
        if not keyword_now:
            st.warning("검색할 키워드를 먼저 입력해 주세요.")
        else:
            found = search_yahoo_tickers(keyword_now, settings=settings)
            st.session_state["yahoo_candidates"] = found
            st.session_state.pop("yahoo_candidate_idx", None)
            if not found:
                st.info("Yahoo Finance에서 일치하는 티커를 찾지 못했습니다. 영문 키워드(예: Copper, Corn)로 다시 검색해 보세요.")

    yahoo_candidates = st.session_state.get("yahoo_candidates") or []
    if yahoo_candidates:
        y_col1, y_col2 = st.columns([3.2, 1])
        with y_col1:
            selected_idx = st.selectbox(
                "Yahoo 실시간 검색 결과",
                options=list(range(len(yahoo_candidates))),
                key="yahoo_candidate_idx",
                format_func=lambda idx: (
                    f"{yahoo_candidates[idx].name} ({yahoo_candidates[idx].ticker} · {yahoo_candidates[idx].currency})"
                ),
            )
        with y_col2:
            st.markdown("<div style='height:1.75rem;'></div>", unsafe_allow_html=True)
            if st.button("선택 티커 적용", key="apply_yahoo_ticker_btn", use_container_width=True):
                chosen = yahoo_candidates[int(selected_idx)]
                _queue_updates(
                    {
                        "price_ticker": chosen.ticker,
                        "price_name": chosen.name,
                        "price_unit": chosen.unit,
                        "price_currency": chosen.currency,
                        "sample_csv": chosen.sample_csv,
                    }
                )
                st.rerun()

    sample_hint = st.session_state.get("sample_csv") or "미지정"
    st.caption(
        f"💡 티커를 비워두고 수집을 눌러도 키워드 기반으로 자동 매칭을 시도합니다. "
        f"(폴백 샘플: `{sample_hint}`)"
    )


def _render_tab_collect(settings: dict[str, Any], rules: dict[str, Any]) -> None:
    _render_step_header("STEP 1", "키워드 & 데이터 수집")
    st.caption("왼쪽 사이드바에서 프리셋을 선택하거나 직접 키워드·가격 데이터를 설정한 뒤 한 번에 카드뉴스 초안을 생성하세요.")

    col_kw, col_days = st.columns([3, 1])
    with col_kw:
        st.text_input("분석 키워드", key="keyword", placeholder="예: 알루미늄 가격 캔 원자재")
    with col_days:
        st.selectbox(
            "뉴스 수집 기간",
            options=[3, 7, 14, 30],
            key="days",
            format_func=lambda d: f"최근 {d}일",
        )

    st.markdown("##### 📈 가격 트렌드 데이터 소스")
    price_mode = st.radio(
        "가격 데이터 소스 선택",
        options=[PRICE_MODE_AUTO, PRICE_MODE_UPLOAD, PRICE_MODE_NONE],
        key="price_source_mode",
        horizontal=True,
        label_visibility="collapsed",
    )

    uploaded_price_file = None
    if price_mode == PRICE_MODE_AUTO:
        _render_auto_price_controls(settings)
    elif price_mode == PRICE_MODE_UPLOAD:
        uploaded_price_file = st.file_uploader(
            "사내 가격 Excel 또는 CSV 파일 업로드 (날짜/가격 컬럼 자동 인식)",
            type=["csv", "xlsx"],
            key="uploaded_price_file",
        )
        c1, c2, c3 = st.columns([2, 1, 1])
        with c1:
            st.text_input("가격 지표명", key="price_name", placeholder="예: 사내 매입 단가")
        with c2:
            st.text_input("단위", key="price_unit", placeholder="예: KRW/kg")
        with c3:
            st.text_input("통화", key="price_currency", placeholder="예: KRW")
    else:
        st.info("가격 데이터 없이 수집된 뉴스 기사만으로 시장 동향 브리핑을 생성합니다.")

    with st.expander("📁 사내 뉴스 Excel/CSV 업로드 (웹 접속 차단 시)", expanded=False):
        st.caption("필수 컬럼: `제목(title)` / 권장 컬럼: `언론사(source)`, `날짜(published_at)`, `링크(url)`, `요약(summary)`")
        uploaded_news_file = st.file_uploader(
            "사내 뉴스 파일 선택 (.csv, .xlsx)",
            type=["csv", "xlsx"],
            key="uploaded_news_file",
        )

    st.markdown("")
    if st.button("🚀 수집 & 기본 카드뉴스 한 번에 만들기", type="primary", use_container_width=True):
        try:
            with st.spinner("최신 뉴스·가격 데이터를 수집하고 기본 카드뉴스 초안을 생성하고 있습니다..."):
                typed_ticker = (st.session_state.get("price_ticker") or "").strip()
                result = run_briefing_pipeline(
                    keyword=st.session_state.get("keyword", ""),
                    days=int(st.session_state.get("days", 7)),
                    price_mode=_PRICE_MODE_TO_PIPELINE.get(price_mode, "auto"),
                    ticker=typed_ticker,
                    price_name=(st.session_state.get("price_name") or "").strip(),
                    price_unit=(st.session_state.get("price_unit") or "").strip(),
                    price_currency=(st.session_state.get("price_currency") or "").strip() or "USD",
                    sample_csv=(st.session_state.get("sample_csv") or "").strip(),
                    uploaded_news_file=uploaded_news_file,
                    uploaded_price_file=uploaded_price_file,
                    offline_demo_mode=bool(st.session_state.get("offline_demo_mode", False)),
                    custom_instruction=st.session_state.get("custom_instruction", ""),
                    settings=settings,
                    rules=rules,
                )

            st.session_state["collected_keyword"] = result.keyword
            st.session_state["news_items"] = result.news_items
            st.session_state["news_notices"] = result.news_notices
            st.session_state["price_analytics"] = result.price_analytics
            st.session_state["price_notices"] = result.price_notices
            st.session_state["chart_path"] = result.chart_path
            st.session_state["copilot_packet"] = result.copilot_packet
            st.session_state["analysis_result"] = result.analysis_result
            st.session_state["last_dispatch_result"] = None
            st.session_state["eml_bytes"] = None
            st.session_state["eml_filename"] = ""

            today_str = now_kst().strftime("%Y-%m-%d")
            subject_tpl = str(
                settings.get("outlook", {}).get(
                    "default_subject_template",
                    "[마켓 브리핑] {keyword} 주요 뉴스 & 가격 트렌드 ({issue_date})",
                )
            )
            pending: dict[str, Any] = {
                "newsletter_subject": _format_subject(subject_tpl, result.keyword, today_str),
                "newsletter_subtitle": f"{result.keyword} 주간·수시 마켓 인텔리전스 브리핑",
                "edit_exec_summary": result.analysis_result.executive_summary,
                "edit_market_outlook": result.analysis_result.market_outlook,
                "edit_policy_checks": "\n".join(result.analysis_result.policy_checks),
                "edit_action_items": "\n".join(result.analysis_result.action_items),
            }
            if not typed_ticker and result.resolved_ticker:
                pending.update(
                    {
                        "price_ticker": result.resolved_ticker,
                        "price_name": result.resolved_price_name,
                        "price_unit": result.resolved_unit,
                        "price_currency": result.resolved_currency,
                    }
                )
            _queue_updates(pending)
            st.rerun()
        except Exception as exc:
            st.error(f"데이터 수집 중 오류가 발생했습니다: {exc}")

    news_items: list[NewsItem] = st.session_state.get("news_items", [])
    news_notices: list[str] = st.session_state.get("news_notices", [])
    price_notices: list[str] = st.session_state.get("price_notices", [])
    price_analytics: PriceAnalytics | None = st.session_state.get("price_analytics")

    if news_notices or price_notices:
        if news_items or price_analytics is not None:
            price_summary = (
                f", **{price_analytics.name}** 가격 분석 및 차트 생성이 완료되었습니다."
                if price_analytics is not None
                else ", 가격 데이터는 제외되었습니다."
            )
            st.success(
                f"✅ 뉴스 **{len(news_items)}건** 수집{price_summary}\n\n"
                "수집·차트·기본 카드뉴스 초안이 모두 준비되었습니다! 바로 `4️⃣ 카드뉴스 미리보기 & Outlook 배포` 탭에서 "
                "확인/발송하거나, `3️⃣ 회사 Copilot Agent 연계` 탭에서 사내 규정 기반 심층 요약으로 고도화할 수 있습니다."
            )
        else:
            st.warning("수집된 데이터가 없습니다. 아래 안내 메시지를 확인해 주세요.")

        n_col1, n_col2 = st.columns(2)
        with n_col1:
            if news_notices:
                st.markdown("**📰 뉴스 수집 로그**")
                for msg in news_notices:
                    st.info(msg)
        with n_col2:
            if price_notices:
                st.markdown("**📈 가격 수집 로그**")
                for msg in price_notices:
                    st.info(msg)


def _render_tab_curate(rules: dict[str, Any]) -> None:
    _render_step_header("STEP 2", "뉴스 선별 & 가격 Trend 확인")

    analytics: PriceAnalytics | None = st.session_state.get("price_analytics")
    chart_path = st.session_state.get("chart_path")

    if analytics is not None:
        st.markdown(f"##### 📈 {analytics.name} 주요 지표 ({analytics.latest_date} 기준)")
        k1, k2, k3, k4 = st.columns(4)
        dod_delta = format_signed_pct(analytics.dod_pct) if analytics.dod_pct is not None else None
        with k1:
            st.metric(
                label=f"최신 가격 ({analytics.unit})",
                value=format_number(analytics.latest_value),
                delta=f"전일 대비 {dod_delta}" if dod_delta else None,
            )
        with k2:
            st.metric(label="전주 대비 (WoW)", value=format_signed_pct(analytics.wow_pct))
        with k3:
            st.metric(label="전월 대비 (MoM)", value=format_signed_pct(analytics.mom_pct))
        with k4:
            alert_badge_map = {
                "NORMAL": "🟢 정상 (NORMAL)",
                "WARNING": "🟡 주의 (WARNING)",
                "CRITICAL": "🔴 긴급 (CRITICAL)",
            }
            st.metric(
                label="리스크 경보 상태",
                value=alert_badge_map.get(analytics.alert_level, analytics.alert_level),
            )

        if analytics.alert_level == "CRITICAL":
            st.error(f"🚨 **긴급 경보 (CRITICAL)**: {analytics.alert_reason}")
        elif analytics.alert_level == "WARNING":
            st.warning(f"⚠️ **주의 경보 (WARNING)**: {analytics.alert_reason}")
        else:
            st.success(f"✅ **정상 범위 (NORMAL)**: {analytics.alert_reason}")

        if analytics.triggered_rules:
            with st.expander(f"📋 자동 감지된 사내 규정/임계치 트리거 ({len(analytics.triggered_rules)}건)", expanded=True):
                for rule_msg in analytics.triggered_rules:
                    st.markdown(f"- {rule_msg}")

        if chart_path and Path(chart_path).is_file():
            st.image(
                str(chart_path),
                caption=f"{analytics.name} 가격 추세 차트 (출처: {analytics.source})",
                use_container_width=True,
            )
        st.divider()
    else:
        st.info("ℹ️ 연동된 가격 데이터가 없습니다. 가격 추세 차트를 포함하려면 `1️⃣ 키워드 & 데이터 수집` 탭에서 가격 소스를 선택해 수집하세요.")

    st.markdown("##### 📰 후보 뉴스 선별 (체크한 기사만 Copilot 패킷 및 기본 카드뉴스에 포함됩니다)")
    news_items: list[NewsItem] = st.session_state.get("news_items", [])
    if not news_items:
        st.info("수집된 뉴스가 없습니다. 먼저 `1️⃣ 키워드 & 데이터 수집` 탭에서 데이터를 수집해 주세요.")
        return

    selected_count = sum(1 for item in news_items if item.selected)
    b1, b2, b3, b4 = st.columns([1, 1, 1, 3])
    with b1:
        if st.button("✅ 전체 선택", use_container_width=True):
            for item in news_items:
                item.selected = True
            _on_news_selection_updated(news_items, rules)
            st.rerun()
    with b2:
        if st.button("⭐ 상위 5건만 선택", use_container_width=True):
            for idx, item in enumerate(news_items):
                item.selected = idx < 5
            _on_news_selection_updated(news_items, rules)
            st.rerun()
    with b3:
        if st.button("⬜ 전체 해제", use_container_width=True):
            for item in news_items:
                item.selected = False
            _on_news_selection_updated(news_items, rules)
            st.rerun()
    with b4:
        st.markdown(
            f"<div style='padding-top:0.45rem; color:#475569; font-size:0.9rem;'>"
            f"현재 <strong>{selected_count}건</strong> / 전체 {len(news_items)}건 선택됨</div>",
            unsafe_allow_html=True,
        )

    df = pd.DataFrame(
        [
            {
                "selected": bool(item.selected),
                "title": item.title,
                "source": item.source,
                "published_at": item.published_at,
                "score": round(float(item.score), 1),
                "url": item.url,
            }
            for item in news_items
        ]
    )

    edited_df = st.data_editor(
        df,
        use_container_width=True,
        hide_index=True,
        key="news_curation_editor",
        disabled=["title", "source", "published_at", "score", "url"],
        column_config={
            "selected": st.column_config.CheckboxColumn("포함", default=True, width="small"),
            "title": st.column_config.TextColumn("기사 제목", width="large"),
            "source": st.column_config.TextColumn("언론사/출처", width="small"),
            "published_at": st.column_config.TextColumn("게시일", width="medium"),
            "score": st.column_config.NumberColumn("중요도", format="%.1f", width="small"),
            "url": st.column_config.LinkColumn("원문", display_text="기사 열기", width="small"),
        },
    )

    new_flags = [bool(v) for v in edited_df["selected"].tolist()]
    old_flags = [bool(item.selected) for item in news_items]
    if new_flags != old_flags:
        for item, flag in zip(news_items, new_flags):
            item.selected = flag
        _on_news_selection_updated(news_items, rules)
        st.rerun()


def _render_tab_copilot(settings: dict[str, Any], rules: dict[str, Any]) -> None:
    _render_step_header("STEP 3", "회사 Copilot Agent 연계")
    st.info(
        "💡 1단계에서 이미 **기본 카드뉴스 초안**이 자동 생성되었습니다. "
        "이 단계는 회사 Copilot Agent Builder를 통해 사내 규정·모범 사례 기반 심층 요약으로 고도화할 때 활용하세요."
    )

    g1, g2, g3 = st.columns(3)
    with g1:
        st.markdown(
            '<div class="guide-card">'
            '<div class="guide-card-num">1단계 · 패킷 복사</div>'
            '<div class="guide-card-title">확정 수치 & 뉴스 패킷 복사</div>'
            '<div class="guide-card-body">아래 마크다운 박스 오른쪽 위의 <b>복사 아이콘</b>을 클릭해 브리핑 패킷을 복사하세요.</div>'
            "</div>",
            unsafe_allow_html=True,
        )
    with g2:
        st.markdown(
            '<div class="guide-card">'
            '<div class="guide-card-num">2단계 · 사내 Copilot 실행</div>'
            '<div class="guide-card-title">사내 규정 기반 분석 요청</div>'
            '<div class="guide-card-body">M365 Copilot Agent 채팅창에 붙여넣어 사내 Knowledge 기준 요약과 액션 아이템을 받으세요.</div>'
            "</div>",
            unsafe_allow_html=True,
        )
    with g3:
        st.markdown(
            '<div class="guide-card">'
            '<div class="guide-card-num">3단계 · 답변 붙여넣기</div>'
            '<div class="guide-card-title">카드뉴스 자동 반영</div>'
            '<div class="guide-card-body">Copilot 답변 전체를 아래 입력창에 붙여넣고 <b>[Copilot 답변 반영하기]</b>를 누르세요.</div>'
            "</div>",
            unsafe_allow_html=True,
        )

    st.markdown("")
    st.text_input(
        "추가 요청사항 (선택)",
        key="custom_instruction",
        placeholder="예: 임원 주간 보고용으로 리스크 중심으로 간결하게 요약해 주세요",
    )

    packet = st.session_state.get("copilot_packet", "")
    if not packet:
        packet = _refresh_copilot_packet(rules)

    keyword = st.session_state.get("keyword", "") or "시장 동향"
    output_dir = PROJECT_ROOT / str(settings.get("app", {}).get("output_dir", "output"))
    slug = sanitize_filename_slug(keyword)

    btn1, btn2, btn3 = st.columns(3)
    with btn1:
        if st.button("🔄 브리핑 패킷 새로고침", use_container_width=True):
            packet = _refresh_copilot_packet(rules)
            st.success("최신 선별 뉴스·추가 지시사항을 반영해 브리핑 패킷을 갱신했습니다.")
    with btn2:
        st.download_button(
            "⬇️ 패킷 마크다운 (.md) 다운로드",
            data=packet.encode("utf-8"),
            file_name=f"copilot_packet_{slug}.md",
            mime="text/markdown",
            use_container_width=True,
        )
    with btn3:
        if st.button("💾 output/ 폴더에 패킷 저장", use_container_width=True):
            try:
                saved_path = save_briefing_packet(packet, output_dir=output_dir, keyword=keyword)
                st.success(f"패킷을 저장했습니다: `{saved_path.name}`")
            except Exception as exc:
                st.error(f"패킷 저장 중 오류가 발생했습니다: {exc}")

    with st.expander("📋 Copilot Agent에 붙여넣을 브리핑 패킷 (우측 상단 복사 버튼 클릭)", expanded=True):
        st.code(packet, language="markdown")

    st.divider()
    st.markdown("##### 📥 Copilot Agent 답변 입력 & 반영")
    st.text_area(
        "회사 Copilot Agent의 답변을 여기에 붙여넣으세요",
        key="copilot_raw_input",
        height=210,
        placeholder="---COPILOT_JSON_START--- ... ---COPILOT_JSON_END--- 또는 일반 마크다운/텍스트 답변을 그대로 붙여넣으세요.",
    )

    act1, act2 = st.columns(2)
    news_items: list[NewsItem] = st.session_state.get("news_items", [])
    price_analytics: PriceAnalytics | None = st.session_state.get("price_analytics")

    with act1:
        if st.button("✨ Copilot 답변 반영하기", type="primary", use_container_width=True):
            raw_input = (st.session_state.get("copilot_raw_input") or "").strip()
            if not raw_input:
                st.warning("붙여넣은 Copilot 답변이 비어 있습니다. 답변을 입력하거나 우측의 '기본 요약 자동 생성'을 이용해 주세요.")
            else:
                try:
                    parsed = parse_copilot_response(
                        raw_text=raw_input,
                        fallback_news=news_items,
                        price_analytics=price_analytics,
                    )
                    st.session_state["analysis_result"] = parsed
                    _queue_editor_updates(parsed)
                    st.session_state["_copilot_flash"] = (
                        "success",
                        f"Copilot 답변을 반영했습니다! (선별 뉴스 {len(parsed.top_news)}건) "
                        "아래에서 내용을 검토·수정한 뒤 `4️⃣ 카드뉴스 미리보기 & Outlook 배포` 탭으로 이동하세요.",
                    )
                    st.rerun()
                except Exception as exc:
                    st.error(f"Copilot 답변 파싱 중 오류가 발생했습니다: {exc}")

    with act2:
        if st.button("⚡ Copilot 없이 기본 요약 자동 생성", use_container_width=True):
            try:
                fallback = build_fallback_analysis(
                    keyword=keyword,
                    news_items=news_items,
                    price_analytics=price_analytics,
                )
                st.session_state["analysis_result"] = fallback
                _queue_editor_updates(fallback)
                st.session_state["_copilot_flash"] = (
                    "info",
                    f"로컬 기본 요약을 자동 생성했습니다! (선별 뉴스 {len(fallback.top_news)}건) "
                    "필요시 아래에서 문구를 다듬고 `4️⃣ 카드뉴스 미리보기 & Outlook 배포` 탭으로 이동하세요.",
                )
                st.rerun()
            except Exception as exc:
                st.error(f"기본 요약 생성 중 오류가 발생했습니다: {exc}")

    flash = st.session_state.pop("_copilot_flash", None)
    if isinstance(flash, tuple) and len(flash) == 2:
        level, msg = flash
        if level == "success":
            st.success(msg)
        else:
            st.info(msg)

    analysis: CopilotAnalysisResult | None = st.session_state.get("analysis_result")
    if analysis is not None:
        st.divider()
        mode_label = "로컬 기본 요약 모드" if analysis.is_fallback else "Copilot Agent 응답 반영됨"
        st.markdown(f"##### ✏️ 카드뉴스 반영 내용 검토 및 수정 (`{mode_label}` · 핵심 뉴스 {len(analysis.top_news)}건)")

        st.text_area("핵심 요약 (Executive Summary)", key="edit_exec_summary", height=115)
        st.text_area("시장 전망 (Market Outlook)", key="edit_market_outlook", height=95)

        e1, e2 = st.columns(2)
        with e1:
            st.text_area("사내 규정 점검 (한 줄에 1항목)", key="edit_policy_checks", height=115)
        with e2:
            st.text_area("액션 아이템 (한 줄에 1항목)", key="edit_action_items", height=115)

        st.caption("위 텍스트를 수정하면 4단계 카드뉴스 미리보기에 즉시 자동 반영됩니다.")

        if analysis.top_news:
            with st.expander(f"📰 카드뉴스에 포함될 핵심 뉴스 ({len(analysis.top_news)}건)", expanded=False):
                for idx, item in enumerate(analysis.top_news, start=1):
                    st.markdown(
                        f"**{idx}. [{item.tag}] {item.title}** ({item.source}"
                        + (f" · {item.published_at}" if item.published_at else "")
                        + ")"
                    )
                    if item.key_point:
                        st.caption(f"요약: {item.key_point}")
                    if item.business_impact:
                        st.caption(f"실무 시사점: {item.business_impact}")


def _render_tab_preview_dispatch(settings: dict[str, Any]) -> None:
    _render_step_header("STEP 4", "카드뉴스 미리보기 & Outlook 배포")

    analysis = _sync_analysis_from_editor()
    keyword = st.session_state.get("keyword", "") or "시장 동향"
    news_items: list[NewsItem] = st.session_state.get("news_items", [])
    price_analytics: PriceAnalytics | None = st.session_state.get("price_analytics")

    if analysis is None:
        st.warning(
            "아직 카드뉴스에 들어갈 분석 요약이 없습니다. "
            "`1️⃣ 키워드 & 데이터 수집` 탭에서 원클릭 수집을 실행하거나 아래 버튼으로 기본 요약을 바로 생성해 주세요."
        )
        if st.button("⚡ 기본 요약 자동 생성 후 미리보기", type="primary"):
            fallback = build_fallback_analysis(
                keyword=keyword,
                news_items=news_items,
                price_analytics=price_analytics,
            )
            st.session_state["analysis_result"] = fallback
            _queue_editor_updates(fallback)
            st.rerun()
        return

    app_cfg = settings.get("app", {})
    outlook_cfg = settings.get("outlook", {})
    recipient_groups: dict[str, dict[str, list[str]]] = outlook_cfg.get("recipient_groups", {})
    group_options = [*recipient_groups.keys(), CUSTOM_RECIPIENT_LABEL]
    output_dir = PROJECT_ROOT / str(app_cfg.get("output_dir", "output"))
    org_name = str(app_cfg.get("organization", "Market Intelligence Team"))

    m1, m2, m3 = st.columns([2.2, 1.8, 1])
    with m1:
        st.text_input("이메일 제목 / 카드뉴스 타이틀", key="newsletter_subject")
    with m2:
        st.text_input("부제목", key="newsletter_subtitle")
    with m3:
        st.text_input("작성자", key="newsletter_author")

    r1, r2, r3 = st.columns([1.2, 1.9, 1.9])
    with r1:
        st.selectbox(
            "수신자 그룹",
            options=group_options,
            key="recipient_group",
            on_change=_apply_recipient_group,
            args=(recipient_groups,),
        )
    with r2:
        st.text_input("받는 사람 (To)", key="to_input", placeholder="user1@company.com; user2@company.com")
    with r3:
        st.text_input("참조 (CC)", key="cc_input", placeholder="manager@company.com")
    st.caption("여러 수신자는 세미콜론(;) 또는 쉼표(,)로 구분하여 입력할 수 있습니다.")

    raw_chart_path = st.session_state.get("chart_path")
    valid_chart_path = (
        str(raw_chart_path) if raw_chart_path and Path(raw_chart_path).is_file() else None
    )
    issue_date = now_kst().strftime("%Y-%m-%d")

    payload = NewsletterPayload(
        title=(st.session_state.get("newsletter_subject") or "").strip() or f"[마켓 브리핑] {keyword}",
        subtitle=(st.session_state.get("newsletter_subtitle") or "").strip(),
        issue_date=issue_date,
        keyword=keyword,
        author=(st.session_state.get("newsletter_author") or "").strip() or "실무 담당자",
        organization=org_name,
        analysis=analysis,
        price_analytics=price_analytics,
        chart_image_path=valid_chart_path,
        chart_cid="price_trend_chart",
    )

    try:
        preview_html = render_newsletter_html(payload, inline_base64_image=True)
        email_html = render_newsletter_html(payload, inline_base64_image=False)
    except Exception as exc:
        st.error(f"카드뉴스 HTML 렌더링 중 오류가 발생했습니다: {exc}")
        return

    st.markdown("##### 📰 카드뉴스 미리보기 (브라우저 프리뷰)")
    components.html(preview_html, height=820, scrolling=True)

    st.divider()
    st.markdown("##### 📤 Outlook 배포 및 파일 내보내기")

    if is_outlook_com_available():
        st.markdown('<span class="status-pill pill-ok">✅ Windows Outlook COM 연동 사용 가능</span>', unsafe_allow_html=True)
    else:
        st.markdown(
            '<span class="status-pill pill-warn">ℹ️ 현재 환경에서 Outlook COM 미지원 — 아래 .eml 저장 또는 HTML 다운로드를 이용하세요</span>',
            unsafe_allow_html=True,
        )

    to_list = parse_recipients(st.session_state.get("to_input", ""))
    cc_list = parse_recipients(st.session_state.get("cc_input", ""))
    slug = sanitize_filename_slug(keyword)

    d1, d2, d3, d4 = st.columns(4)
    with d1:
        if st.button("📧 Outlook 초안 창 열기 (권장)", type="primary", use_container_width=True):
            st.session_state["last_dispatch_result"] = dispatch_via_outlook_com(
                subject=payload.title,
                html_body=email_html,
                to_list=to_list,
                cc_list=cc_list,
                chart_image_path=valid_chart_path,
                chart_cid=payload.chart_cid,
                send_immediately=False,
            )

    with d2:
        confirmed = st.checkbox("즉시 발송을 확인합니다", key="confirm_immediate_send")
        if st.button("🚀 Outlook 즉시 발송", disabled=not confirmed, use_container_width=True):
            st.session_state["last_dispatch_result"] = dispatch_via_outlook_com(
                subject=payload.title,
                html_body=email_html,
                to_list=to_list,
                cc_list=cc_list,
                chart_image_path=valid_chart_path,
                chart_cid=payload.chart_cid,
                send_immediately=True,
            )

    with d3:
        if st.button("💾 .eml 파일 저장 (더블클릭 발송용)", use_container_width=True):
            result = export_as_eml(
                subject=payload.title,
                html_body=email_html,
                to_list=to_list,
                cc_list=cc_list,
                chart_image_path=valid_chart_path,
                chart_cid=payload.chart_cid,
                output_dir=output_dir,
            )
            st.session_state["last_dispatch_result"] = result
            if result.success and result.output_path and Path(result.output_path).is_file():
                eml_path = Path(result.output_path)
                st.session_state["eml_bytes"] = eml_path.read_bytes()
                st.session_state["eml_filename"] = eml_path.name

        if st.session_state.get("eml_bytes"):
            st.download_button(
                "⬇️ 생성된 .eml 파일 다운로드",
                data=st.session_state["eml_bytes"],
                file_name=st.session_state.get("eml_filename") or f"briefing_{slug}.eml",
                mime="message/rfc822",
                use_container_width=True,
            )

    with d4:
        st.download_button(
            "🌐 카드뉴스 HTML 다운로드",
            data=preview_html.encode("utf-8"),
            file_name=f"card_newsletter_{slug}_{issue_date}.html",
            mime="text/html",
            use_container_width=True,
        )

    last_result: DispatchResult | None = st.session_state.get("last_dispatch_result")
    if last_result is not None:
        if last_result.success:
            st.success(f"✅ {last_result.message}")
        else:
            st.error(f"❌ {last_result.message}")


def main() -> None:
    st.markdown(_APP_CSS, unsafe_allow_html=True)

    try:
        settings = load_settings()
        rules = load_business_rules()
    except Exception as exc:
        st.error(f"설정 파일을 불러오는 중 오류가 발생했습니다: {exc}")
        return

    _init_session_state(settings)
    _apply_pending_updates()
    _render_sidebar(settings)

    app_cfg = settings.get("app", {})
    app_title = str(app_cfg.get("title", "사내 마켓 인텔리전스 & 카드뉴스 자동화"))
    org_name = str(app_cfg.get("organization", "Market Intelligence Team"))

    st.markdown(
        f'<div class="corp-banner">'
        f'<div class="corp-banner-org">{org_name} · CORPORATE MARKET INTELLIGENCE</div>'
        f'<h1 class="corp-banner-title">📊 {app_title}</h1>'
        f'<p class="corp-banner-sub">뉴스 수집 → 정량 가격 분석 → (선택) 사내 Copilot Agent 연계 → Outlook 카드뉴스 배포를 간편하게 진행합니다.</p>'
        f"</div>",
        unsafe_allow_html=True,
    )

    tab1, tab2, tab3, tab4 = st.tabs(
        [
            "1️⃣ 키워드 & 데이터 수집",
            "2️⃣ 뉴스 선별 & 가격 Trend",
            "3️⃣ 회사 Copilot Agent 연계",
            "4️⃣ 카드뉴스 미리보기 & Outlook 배포",
        ]
    )

    with tab1:
        _render_tab_collect(settings=settings, rules=rules)
    with tab2:
        _render_tab_curate(rules=rules)
    with tab3:
        _render_tab_copilot(settings=settings, rules=rules)
    with tab4:
        _render_tab_preview_dispatch(settings=settings)


if __name__ == "__main__":
    main()
