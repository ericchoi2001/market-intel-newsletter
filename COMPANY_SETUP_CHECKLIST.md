# 회사 PC 세팅 & 실사용 Action List

회사 컴퓨터에서 **최초 1회만 해두면 되는 세팅**과 **평소 업무 시 사용하는 초간단 동선**을 정리한 체크리스트입니다.  
(상세 구조 및 개발자 참고 사항은 [README.md](README.md)를 확인하세요.)

---

## 1. 회사 PC 최초 1회 세팅 (약 5~10분)

- [ ] **① Python 설치 확인**
  - 회사 PC에 Python 3.10 이상이 없다면 설치 ([python.org](https://www.python.org/downloads/) 또는 사내 소프트웨어 센터).
  - 설치 화면 하단의 **`Add Python to PATH`** 옵션을 반드시 체크하세요.
- [ ] **② GitHub에서 최신 버전 다운로드**
  - 저장소 접속: `https://github.com/ericchoi2001/market-intel-newsletter` (GitHub 로그인 필요)
  - 우측 상단 **`<> Code` → `Download ZIP`** 클릭 후 원하는 폴더에 압축 해제.
- [ ] **③ 프로그램 첫 실행 (원클릭 자동 설치)**
  - 압축을 푼 폴더 안의 **`실행.bat`** 을 더블클릭합니다.
  - 최초 1회 필요한 패키지가 자동 설치된 뒤 웹 브라우저 화면이 자동으로 열립니다.
- [ ] **④ Naver 뉴스 검색 API 등록** *(선택 · 국내 경제지/속보 커버리지 강화)*
  - [네이버 개발자센터](https://developers.naver.com) 로그인 → **Application 등록**
  - 사용 API에서 **`검색`** 체크 → 비로그인 오픈 API 환경에 **`WEB 설정`** (`http://localhost` 입력) 후 등록
  - 발급받은 **`Client ID`** 와 **`Client Secret`** 을 앱 왼쪽 사이드바 **`🔑 Naver 뉴스 API 설정`** 에 붙여넣고 **[저장]** 클릭
  - *(키는 내 PC의 `.env` 파일에만 저장되며 `.gitignore`로 보호되어 GitHub에 절대 올라가지 않습니다.)*
- [ ] **⑤ 회사 M365 Copilot Agent Builder 연결 (1회만)**
  - 회사 M365 Copilot(또는 Teams Copilot)에서 **에이전트 만들기 (Agent Builder)** 실행
  - **지침 (Instructions)**: 앱 사이드바 또는 [`copilot_agent/agent_instructions.md`](copilot_agent/agent_instructions.md) 내용을 그대로 복사해 붙여넣기
  - **지식 (Knowledge)**: 사내 규정집, 원가/구매 계산 가이드, 베스트 프랙티스 문서 업로드 *(양식이 필요하면 [`copilot_agent/knowledge_template.md`](copilot_agent/knowledge_template.md) 참고)*
- [ ] **⑥ *(선택)* 사내 수신자 그룹 & 계산 기준 커스터마이징**
  - **수신자 그룹 등록**: [`config/local_settings.example.yaml`](config/local_settings.example.yaml) 을 복사해 `config/local_settings.yaml` 로 저장한 뒤 사내 이메일 주소 입력
  - **가격 경보 기준(%) 수정**: [`config/business_rules.yaml`](config/business_rules.yaml) 을 메모장으로 열어 변동률 주의/긴급 기준 숫자만 회사 기준에 맞게 수정
  - **특수 품목 티커 추가**: [`config/ticker_catalog.yaml`](config/ticker_catalog.yaml) 에 사내 전용 품목 키워드와 티커 추가 가능

---

## 2. 평소 실사용 Action List (매번 1~2분 컷)

### A. 초간단 빠른 발송 (Copilot 없이 급할 때 · 클릭 2번)
1. **`실행.bat`** 더블클릭 → 키워드 입력(예: `알루미늄`) → **`[🔍 수집 실행]`** 클릭
   - *(티커 자동 매핑 + Google/Naver 뉴스 수집 + 가격 차트 + 기본 카드뉴스 초안이 한 번에 완성됩니다.)*
2. **4단계 탭**으로 이동 → 카드뉴스 미리보기 확인 → **`[📧 Outlook 초안 창 열기]`** 클릭 → 최종 확인 후 발송!

### B. 사내 규정 · Copilot 반영 정식 보고 (클릭 4번)
1. **`실행.bat`** 실행 → 키워드 입력 → **`[🔍 수집 실행]`**
2. **2단계 탭**에서 가격 추이/경보 확인 & 카드뉴스에서 제외할 기사만 체크 해제
3. **3단계 탭**에서 브리핑 패킷 복사 → 회사 Copilot Agent 채팅창에 붙여넣기 → 답변 전체를 복사해 앱에 붙여넣고 **`[✨ Copilot 답변 반영]`**
4. **4단계 탭**에서 완성된 카드뉴스 미리보기 확인 → **`[📧 Outlook 초안 창 열기]`** → 최종 확인 후 발송!

---

## 3. 회사 PC 보안/환경 이슈 시 비상 대처 가이드

| 상황 | 해결 방법 |
| :--- | :--- |
| **회사 방화벽으로 외부 뉴스·시세 접속이 차단될 때** | ① 사내 프록시 서버가 있다면 `.env` 파일에 `HTTP_PROXY` / `HTTPS_PROXY` 입력<br>② 외부 접속이 완전히 막힌 경우, 1단계에서 **사내 가격/뉴스 Excel(`.xlsx`/`.csv`)**을 드래그&드롭으로 올려 그대로 차트·카드뉴스 생성 |
| **New Outlook 사용 등으로 `[Outlook 초안 창 열기]`가 동작하지 않을 때** | 4단계의 **`[💾 .eml 파일 저장]`** 클릭 → 생성된 `.eml` 파일을 더블클릭하면 Outlook 새 메일 작성 창으로 바로 열림 |
| **사내 SSL 인증서 오류(`SSLCertVerificationError`)가 발생할 때** | `.env` 파일에 `SSL_VERIFY=false` 를 설정하고 다시 실행 |
| **오프라인에서 먼저 연습해보고 싶을 때** | 앱 왼쪽 사이드바의 **`오프라인 데모 모드 (샘플 데이터만 사용)`** 체크 후 1~4단계 테스트 |
