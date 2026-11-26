# 사내 마켓 인텔리전스 & Outlook 카드뉴스 자동화 파이프라인 (v1.1)

키워드 입력만으로 **티커 자동 매핑 → 최신 뉴스 수집(Google + Naver) → 가격 트렌드 분석 → 사내 Copilot Agent 연계(규정/베스트 프랙티스 반영) → Outlook 호환 카드뉴스 생성 및 배포**까지 초보자도 클릭 몇 번으로 수행할 수 있는 사내 업무 자동화 도구입니다.

---

## 핵심 특징

1. **초보자용 2단 자동 티커 매핑 (키워드만 입력하면 끝)**
   - **"알루미늄"**, **"보리"**, **"설탕"**, **"엔화"**, **"하이트진로"** 등 한국어 키워드만 입력해도 [ticker_catalog.yaml](config/ticker_catalog.yaml)(주요 원자재·환율·지수·경쟁사 25종)에서 표준 티커와 단위를 즉시 매칭합니다.
   - 사전에 없는 키워드는 버튼 한 번으로 **Yahoo Finance 실시간 티커 검색** 후보를 띄워 클릭만으로 선택할 수 있습니다.
2. **회사 내 웹 크롤링 제한 대응 (Google News RSS + Naver 검색 API + 사내 Excel)**
   - **별도 API 키 없이** Google News RSS와 Yahoo Finance만으로 즉시 동작합니다.
   - **Naver 뉴스 검색 API**(무료, 일 25,000건) 키를 발급받아 앱 사이드바에 입력하면 국내 경제지/속보까지 자동으로 함께 수집·중복 제거됩니다.
   - 외부 접속이 엄격히 차단된 PC에서도 **사내 Excel/CSV 업로드** 및 **오프라인 데모 모드**를 지원합니다.
3. **Python(확정 계산) + 회사 Copilot Agent Builder(규정/요약) 하이브리드**
   - 전일/전주/전월/전년 대비 변동률, 이동평균, 임계치 경보는 **Python이 정확히 계산**합니다.
   - 사내 규정, 계산 가이드, 베스트 프랙티스는 **회사 M365 테넌트 내부의 Copilot Agent Builder**에만 업로드해 보안을 완벽히 유지합니다.
4. **원클릭 빠른 흐름 & Classic/New Outlook 완벽 호환**
   - 1단계 **[수집 & 기본 카드뉴스 생성]** 한 번만 누르면 수집·차트·카드뉴스 초안이 동시에 완성되어, 급할 때는 **버튼 2번(수집 → Outlook 열기)**으로 바로 발송할 수 있습니다.
   - `<table>` + 인라인 CSS 카드뉴스와 CID 인라인 PNG 차트로 Outlook 깨짐을 방지하며, COM 연동이 제한된 환경(New Outlook 포함)을 위한 **`.eml` 더블클릭 발송 파일**도 지원합니다.

---

## 회사 PC에서 시작하기 (GitHub 다운로드 후 3분 세팅)

### 1단계: GitHub에서 다운로드
- 저장소 우측 상단 **`<> Code` → `Download ZIP`** 클릭 후 압축 해제 (또는 `git clone`)

### 2단계: 실행 (초보자 1-Click)
- 폴더 안의 **`실행.bat`** 을 더블클릭합니다.
- 최초 1회 `.venv` 자동 생성 및 패키지 설치 후 자동으로 웹 브라우저가 열립니다.

---

## Naver 뉴스 검색 API 등록 방법 (선택 · 국내 뉴스 강화)

Naver API 키를 입력하지 않아도 Google News RSS로 정상 동작하지만, 국내 경제지/속보를 더 풍부하게 모으려면 아래 3단계로 무료 키를 등록하세요.

1. [네이버 개발자센터](https://developers.naver.com) 로그인 → **Application 등록**
2. 사용 API에서 **`검색`** 체크 → 비로그인 오픈 API 서비스 환경에 **`WEB 설정`** (`http://localhost` 입력) 후 등록
3. 발급받은 **`Client ID`** 와 **`Client Secret`** 을 앱 왼쪽 사이드바 **`🔑 Naver 뉴스 API 설정`** 에 붙여넣고 **[.env에 저장]** 클릭!
   - 키는 로컬 `.env` 파일에만 저장되며, `.gitignore`에 등록되어 GitHub에 절대 업로드되지 않습니다.

---

## 회사 Microsoft 365 Copilot Agent Builder 연결 방법

`copilot_agent/` 폴더에 에이전트 구축용 파일이 모두 준비되어 있습니다.

1. 회사 M365 Copilot(또는 Teams Copilot)에서 **에이전트 만들기 (Agent Builder)** 실행
2. **지침 (Instructions)** 란에 `copilot_agent/agent_instructions.md` 내용을 그대로 복사해 붙여넣기 (사이드바에서도 복사 가능)
3. **지식 (Knowledge)** 란에 사내 규정집·업무 매뉴얼·베스트 프랙티스 문서 업로드 (`copilot_agent/knowledge_template.md` 참고)
4. 앱의 **3단계 [회사 Copilot Agent 연계]** 탭에서 패킷 복사 → Copilot에 붙여넣기 → 답변을 다시 붙여넣으면 카드뉴스에 자동 반영됩니다.

---

## 사내 규칙 & 스케줄러(CLI) 활용

- **계산 임계치 / 규정 수정**: `config/business_rules.yaml` (코딩 없이 숫자/문구만 수정)
- **키워드-티커 사전 추가**: `config/ticker_catalog.yaml`
- **사내 전용 수신자·프록시 설정**: `config/local_settings.example.yaml`을 복사해 `config/local_settings.yaml`로 저장
- **명령줄 / Windows 작업 스케줄러 실행 예시**:
  ```powershell
  .\.venv\Scripts\python.exe -m src.pipeline --keyword "알루미늄" --days 7 --export-eml --to "team@company.com"
  ```

---

## 개발자 테스트 실행

```powershell
.\.venv\Scripts\pip.exe install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -v
```
