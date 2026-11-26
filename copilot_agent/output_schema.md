# Copilot Agent ↔ Python 파이프라인 입출력 스키마 정의

이 문서는 **Microsoft 365 Copilot Agent Builder**와 Python 파이프라인(`src/copilot_bridge`) 간 데이터 교환 규격을 정의합니다.

---

## 1. JSON 출력 스키마 (1순위 표준 규격)

Copilot Agent는 최종 응답을 반드시 아래 구분자(`---COPILOT_JSON_START---`, `---COPILOT_JSON_END---`) 내부에 유효한 JSON 객체로 출력해야 합니다.

### 구분자
- 시작: `---COPILOT_JSON_START---`
- 종료: `---COPILOT_JSON_END---`

### 최상위 객체 (`CopilotAnalysisResult` 대응)

| 필드명 | 타입 | 필수 여부 | 설명 |
|---|---|---|---|
| `executive_summary` | `string` | 필수 | 임원 보고용 핵심 요약 (3~5문장, Python 확정 수치 및 핵심 이슈 포함) |
| `market_outlook` | `string` | 권장 | 단기·중기 시장 전망 및 주요 리스크 요인 |
| `top_news` | `array<CuratedNewsSummary>` | 필수 | Copilot이 선별한 핵심 뉴스 3~5건 |
| `policy_checks` | `array<string>` | 권장 | 사내 규정·임계치 대조 및 보고/승인 필요 여부 목록 |
| `action_items` | `array<string>` | 권장 | `[담당부서/기한] 조치사항` 형식의 실행 권고 목록 |

### `top_news` 배열 원소 (`CuratedNewsSummary` 대응)

| 필드명 | 타입 | 필수 여부 | 설명 |
|---|---|---|---|
| `title` | `string` | 필수 | 선별된 기사 제목 |
| `source` | `string` | 필수 | 언론사/출처 (누락 시 Python 파서가 `fallback_news`에서 자동 복원 시도) |
| `url` | `string` | 권장 | 원문 URL (생략되더라도 제목 유사도 매칭으로 `fallback_news`에서 복원 시도) |
| `published_at` | `string` | 선택 | 게시일 (`YYYY-MM-DD` 등) |
| `key_point` | `string` | 필수 | 기사 핵심 사실 1~2문장 요약 |
| `business_impact` | `string` | 권장 | 사내 원가·구매·SCM 관점 시사점 |
| `tag` | `string` | 선택 | 분류 태그 (예: `급등락`, `수급`, `정책`, `환율`, `핵심`) |

### JSON 예시

```json
{
  "executive_summary": "원/달러 환율이 전주 대비 +1.85% 상승한 1,412.50 KRW를 기록하며...",
  "market_outlook": "단기적으로 20일 이동평균을 상회하는 강달러 기조가 이어질 전망입니다.",
  "top_news": [
    {
      "title": "미 연준 금리 동결 시사에 원달러 환율 1,410원대 안착",
      "source": "연합뉴스",
      "url": "https://example.com/fx/1",
      "published_at": "2026-11-25",
      "key_point": "달러 강세 압력이 이어지며 원/달러 환율이 상승 마감했습니다.",
      "business_impact": "수입 원자재 결제 환차손 방어를 위한 단기 환헤지 점검이 필요합니다.",
      "tag": "환율"
    }
  ],
  "policy_checks": [
    "[RULE-03] 20일 이동평균 상회 -> 분할 결제 및 선물환 헤지 비율 점검 권고"
  ],
  "action_items": [
    "[자금/구매팀] 금주 만기 도래 수입 결제 물량에 대한 환헤지 커버리지 점검"
  ]
}
```

---

## 2. 마크다운 출력 스키마 (2순위 폴백 규격)

JSON 출력이 불가한 경우 파서는 아래 마크다운 헤딩(`##`)을 자동 인식하여 동일 모델로 매핑합니다.

```markdown
## 핵심 요약
(3~5문장 요약)

## 시장 전망
(단기·중기 전망)

## 주요 뉴스
1. [기사 제목](https://example.com/news/1)
   - 핵심: ...
   - 시사점: ...

## 사내 규정 점검
- [RULE-01] ...

## 액션 아이템
- [구매팀] ...
```

---

## 3. 파서 복원 동작 (`parse_copilot_response` 3단계 전략)

1. **Tier 1 (JSON 파싱)**: `---COPILOT_JSON_START--- ... ---COPILOT_JSON_END---` -> ```` ```json ... ``` ```` 코드블록 -> 순수 JSON 객체 순으로 추출합니다. 누락된 `url`/`source`/`published_at`은 `fallback_news` 제목 매칭으로 자동 보완합니다.
2. **Tier 2 (Markdown 섹션 파싱)**: JSON 추출 실패 시 한국어/영문 섹션 제목을 파싱합니다.
3. **Tier 3 (일반 텍스트 폴백)**: 비정형 텍스트가 입력되어도 예외를 발생시키지 않고 원문을 `executive_summary`에 보존하며, `fallback_news[:5]`와 `price_analytics.triggered_rules`를 자동 결합합니다. 빈 문자열 입력 시에는 `build_fallback_analysis()`로 결정론적 요약을 생성합니다.
