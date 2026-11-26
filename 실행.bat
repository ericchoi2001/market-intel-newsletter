@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

echo ============================================================================
echo   사내 마켓 인텔리전스 ^& Outlook 카드뉴스 자동화 도구
echo ============================================================================
echo.

cd /d "%~dp0"

REM 1. Python 설치 여부 확인
where python >nul 2>nul
if %ERRORLEVEL% NEQ 0 (
    echo [오류] Python이 설치되어 있지 않거나 PATH에 등록되지 않았습니다.
    echo        https://www.python.org/downloads/ 에서 Python 3.10 이상을 설치하고
    echo        설치 화면 하단의 "Add Python to PATH" 옵션을 체크해 주세요.
    echo.
    pause
    exit /b 1
)

REM 2. 가상환경(.venv) 자동 생성 및 패키지 설치 (최초 1회)
if not exist ".venv\Scripts\python.exe" (
    echo [안내] 최초 실행입니다. 전용 실행 환경(.venv)을 준비하고 있습니다...
    python -m venv .venv
    if %ERRORLEVEL% NEQ 0 (
        echo [오류] 가상환경 생성에 실패했습니다.
        pause
        exit /b 1
    )
    echo [안내] 필요한 라이브러리를 설치합니다 (약 1~2분 소요)...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\pip.exe" install -r requirements.txt
    if %ERRORLEVEL% NEQ 0 (
        echo.
        echo [오류] 패키지 설치 중 오류가 발생했습니다.
        echo        사내 프록시/방화벽 환경이라면 .env 파일에 HTTP_PROXY / HTTPS_PROXY를
        echo        설정하거나 IT 담당자에게 PyPI 접근 허용을 확인해 주세요.
        pause
        exit /b 1
    )
)

REM 3. Streamlit 웹 UI 실행
echo [안내] 웹 화면을 실행합니다. 잠시 후 브라우저가 자동으로 열립니다.
echo        종료하려면 이 검은 창을 닫아 주세요.
echo.
".venv\Scripts\python.exe" -m streamlit run app.py --server.headless false

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [오류] 프로그램 실행 중 문제가 발생했습니다.
    pause
)
endlocal
