# 사내 마켓 인텔리전스 & Outlook 카드뉴스 자동화 파이프라인

키워드 입력만으로 **최신 뉴스 수집 → 주요 뉴스 선별 → 가격 트렌드 분석 → 사내 Copilot Agent 연계(규정/베스트 프랙티스 반영) → Outlook 호환 카드뉴스 생성 및 자동 배포**까지 초보자도 클릭 몇 번으로 수행할 수 있는 사내 업무 자동화 도구입니다.

---

## 핵심 특징

1. **회사 내 웹 크롤링 제한 대응 (크롤링 Zero)**
   - 차단 위험이 높은 브라우저 크롤링 대신 **Google News RSS + Naver 검색 공식 API + 사내 Excel/CSV 업로드** 3단계 수집 구조를 사용합니다.
   - 가격 트렌드는 공개 시세 API(`yfinance`)와 **사내 ERP/구매 단가 Excel 업로드**를 모두 지원하며, 방화벽 환경에서도 오프라인 샘플 모드로 즉시 테스트할 수 있습니다.
2. **Python(확정 계산) + 회사 Copilot Agent Builder(규정/요약) 하이브리드**
   - 전주/전월/전년 대비 변동률(`WoW`, `MoM`, `YoY`), 이동평균, 임계치 경보 등 **정확한 수치 계산은 Python 코드**가 수행합니다.
   - 사내 대외비 규정, 계산 가이드, 베스트 프랙티스는 **회사 M365 테넌트 내부의 Copilot Agent Builder**에만 업로드하여 보안을 완벽히 유지합니다.
3. **Classic / New Outlook 100% 호환 카드뉴스 & 자동 배포**
   - 이메일에서 깨지지 않는 `<table>` + 인라인 CSS 카드뉴스와 고해상도 가격 추이 차트(CID 인라인 이미지)를 생성합니다.
   - Windows 로컬 Outlook과 직접 연동해 **초안 메일 창 자동 열기** 또는 **즉시 발송**을 지원하며, COM 연동이 제한된 PC를 위한 **`.eml` 원클릭 내보내기**도 제공합니다.

---

## 회사 PC에서 시작하기 (GitHub 다운로드 후 3분 세팅)

### 1단계: GitHub에서 다운로드
- GitHub 저장소 우측 상단 **`<> Code` → `Download ZIP`** 클릭 후 압축 해제 (또는 `git clone <저장소 URL>`)

### 2단계: 실행 (초보자 1-Click)
- 폴더 안의 **`실행.bat`** 을 더블클릭합니다.
- 최초 1회 자동으로 가상환경(`.venv`) 생성 및 패키지 설치가 진행되며, 완료 후 자동으로 웹 브라우저가 열립니다.

> **사내 프록시 / Naver API / 사내 이메일 수신자 설정 (선택)**
> - `config/local_settings.example.yaml` 을 복사해 `config/local_settings.yaml` 로 저장한 뒤 사내 수신자 목록·프록시 등을 입력하세요.
> - `.env.example` 을 복사해 `.env` 로 저장하면 API 키와 프록시를 환경변수로 관리할 수 있습니다.
> - `config/local_settings.yaml` 과 `.env` 는 `.gitignore` 에 등록되어 있어 GitHub에 절대 업로드되지 않습니다.

---

## 회사 Microsoft 365 Copilot Agent Builder 연결 방법

이 저장소의 `copilot_agent/` 폴더에 에이전트 구축용 파일이 모두 준비되어 있습니다.

1. 회사 M365 Copilot(또는 Teams Copilot)에서 **에이전트 만들기 (Agent Builder)** 를 엽니다.
2. **지침 (Instructions)** 항목에 `copilot_agent/agent_instructions.md` 내용을 그대로 복사해 붙여넣습니다.
3. **지식 (Knowledge)** 항목에 회사 내부 규정집, 원가/구매 계산 가이드, 베스트 프랙티스 문서를 업로드합니다. (초안 작성이 필요하면 `copilot_agent/knowledge_template.md` 를 양식으로 사용하세요.)
4. 이 프로그램의 **3단계 [Copilot Agent 연계]** 화면에서:
   - `[Copilot 전달용 브리핑 패킷 복사]` 또는 `.md` 다운로드 클릭
   - 사내 Copilot Agent 채팅창에 붙여넣기 (또는 파일 첨부)
   - 에이전트가 생성한 답변을 통째로 복사해 프로그램의 응답 입력창에 붙여넣고 `[응답 파싱 및 카드뉴스 반영]` 클릭!

---

## 사내 계산 로직 / 임계치 수정 (코딩 불필요)

`config/business_rules.yaml` 파일을 메모장으로 열어 숫자만 바꾸면 즉시 반영됩니다.
- `price_thresholds`: 전주(`wow`), 전월(`mom`), 전년(`yoy`) 주의/긴급 변동률(%) 기준
- `moving_averages`: 단기/장기 이동평균 기간 (기본 5일 / 20일)
- `policy_rules`: 가격 변동 시 자동 감지할 사내 규정 규칙 목록
- `news_scoring`: 신뢰 언론사 가중치 및 우선 키워드

---

## 폴더 구조

```text
├── 실행.bat                           # 초보자용 원클릭 실행기
├── app.py                            # Streamlit 4단계 마법사 웹 앱
├── config/
│   ├── settings.yaml                 # 공용 기본 설정 (GitHub 포함)
│   ├── local_settings.example.yaml   # 사내 PC 전용 설정 템플릿
│   └── business_rules.yaml           # 사내 계산 로직 & 임계치 규칙
├── copilot_agent/
│   ├── agent_instructions.md         # Copilot Agent Builder 시스템 지침서
│   ├── knowledge_template.md         # 사내 규정·베스트 프랙티스 지식 템플릿
│   └── output_schema.md              # Agent ↔ Python 입출력 규격서
├── src/
│   ├── models.py                     # 공통 데이터 스키마
│   ├── config_loader.py              # 설정/프록시/.env 로더
│   ├── collectors/                   # 뉴스(RSS/API/파일) & 가격(API/파일) 수집기
│   ├── analytics/                    # 변동률·이동평균·규정 판정 계산 엔진
│   ├── copilot_bridge/               # Copilot 브리핑 패킷 생성기 & 응답 파서
│   ├── renderer/                     # 가격 차트(PNG) & Outlook 카드뉴스 HTML 렌더러
│   └── dispatcher/                   # Outlook COM (초안/발송) & .eml 내보내기
├── sample_data/                      # 오프라인 테스트용 샘플 뉴스/가격 CSV
└── tests/                            # 모듈별 단위 테스트
```

## 개발자 / 테스트 실행

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
