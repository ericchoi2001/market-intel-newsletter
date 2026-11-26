"""Outlook COM and .eml file dispatchers for rendered HTML newsletters."""

from __future__ import annotations

from datetime import datetime
from email.header import Header
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
import re
import sys

from src.models import DispatchResult

PR_ATTACH_CONTENT_ID = "http://schemas.microsoft.com/mapi/proptag/0x3712001F"
PR_ATTACH_HIDDEN = "http://schemas.microsoft.com/mapi/proptag/0x7FFE000B"

_IMAGE_SUBTYPE_MAP = {
    "jpg": "jpeg",
    "jpeg": "jpeg",
    "png": "png",
    "gif": "gif",
    "bmp": "bmp",
    "webp": "webp",
}


def parse_recipients(raw: str | list[str]) -> list[str]:
    """Split semicolon/comma/newline-separated emails into a deduplicated list."""
    if not raw:
        return []

    chunks = [raw] if isinstance(raw, str) else list(raw)
    seen: set[str] = set()
    recipients: list[str] = []

    for chunk in chunks:
        if not chunk:
            continue
        for token in re.split(r"[;,\r\n]+", str(chunk)):
            addr = token.strip()
            if not addr:
                continue
            key = addr.lower()
            if key not in seen:
                seen.add(key)
                recipients.append(addr)

    return recipients


def is_outlook_com_available() -> bool:
    """Return True only on Windows when pywin32 COM modules import cleanly."""
    if sys.platform != "win32":
        return False
    try:
        import pythoncom  # noqa: F401
        import win32com.client  # noqa: F401

        return True
    except Exception:
        return False


def dispatch_via_outlook_com(
    subject: str,
    html_body: str,
    to_list: list[str],
    cc_list: list[str] | None = None,
    chart_image_path: str | Path | None = None,
    chart_cid: str = "price_trend_chart",
    send_immediately: bool = False,
) -> DispatchResult:
    """Create an Outlook draft window or send immediately via Windows COM."""
    mode = "outlook_send" if send_immediately else "outlook_draft"

    clean_subject = (subject or "").strip()
    if not clean_subject:
        return DispatchResult(
            success=False,
            mode=mode,
            message=(
                "메일 제목이 비어 있어 Outlook 발송을 진행할 수 없습니다. "
                "제목을 입력하거나 .eml 파일 내보내기를 이용해 주세요."
            ),
        )

    clean_to = parse_recipients(to_list or [])
    clean_cc = parse_recipients(cc_list or [])

    if send_immediately and not clean_to:
        return DispatchResult(
            success=False,
            mode=mode,
            message=(
                "즉시 발송을 위해서는 수신자(To) 이메일 주소를 1개 이상 입력해야 합니다. "
                "수신자를 확인하거나 임시보관함 초안 열기 / .eml 내보내기를 이용해 주세요."
            ),
        )

    try:
        import pythoncom
        import win32com.client
    except Exception as exc:
        return DispatchResult(
            success=False,
            mode=mode,
            message=(
                f"현재 환경에서 Outlook COM(pywin32)을 사용할 수 없습니다 ({exc}). "
                "Windows 데스크톱 Outlook 및 pywin32 설치 여부를 확인하시거나, "
                "대안으로 '.eml 파일 내보내기'를 사용해 Outlook에서 바로 열어 발송해 주세요."
            ),
        )

    co_initialized = False
    try:
        # Streamlit runs callbacks on worker threads where COM must be initialized per thread.
        pythoncom.CoInitialize()
        co_initialized = True

        outlook = win32com.client.Dispatch("Outlook.Application")
        mail = outlook.CreateItem(0)
        mail.To = "; ".join(clean_to)
        mail.CC = "; ".join(clean_cc)
        mail.Subject = clean_subject

        if chart_image_path is not None:
            chart_path = Path(chart_image_path)
            if chart_path.is_file():
                attachment = mail.Attachments.Add(str(chart_path.resolve()))
                attachment.PropertyAccessor.SetProperty(PR_ATTACH_CONTENT_ID, chart_cid)
                attachment.PropertyAccessor.SetProperty(PR_ATTACH_HIDDEN, True)

        mail.HTMLBody = html_body

        if send_immediately:
            mail.Send()
            return DispatchResult(
                success=True,
                mode="outlook_send",
                message=f"Outlook을 통해 메일을 발송했습니다 (수신: {len(clean_to)}명).",
            )

        mail.Display(False)
        return DispatchResult(
            success=True,
            mode="outlook_draft",
            message="Outlook 작성 창을 열었습니다. 내용을 검토한 뒤 발송해 주세요.",
        )
    except Exception as exc:
        return DispatchResult(
            success=False,
            mode=mode,
            message=(
                f"Outlook COM 연동 중 오류가 발생했습니다: {exc}. "
                "사내 Outlook 데스크톱 앱 실행 및 로그인 상태를 확인하시거나, "
                "대안으로 '.eml 파일 내보내기'를 사용해 생성된 파일을 더블클릭하여 발송해 주세요."
            ),
        )
    finally:
        if co_initialized:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass


def export_as_eml(
    subject: str,
    html_body: str,
    to_list: list[str],
    cc_list: list[str] | None = None,
    chart_image_path: str | Path | None = None,
    chart_cid: str = "price_trend_chart",
    output_dir: str | Path = "output",
    sender: str = "",
) -> DispatchResult:
    """Export the newsletter as an Outlook-ready unsent .eml draft with inline chart."""
    clean_subject = (subject or "").strip()
    if not clean_subject:
        return DispatchResult(
            success=False,
            mode="eml_export",
            message="메일 제목이 비어 있어 .eml 파일을 생성할 수 없습니다.",
        )

    clean_to = parse_recipients(to_list or [])
    clean_cc = parse_recipients(cc_list or [])

    try:
        msg = MIMEMultipart("related")
        msg["Subject"] = Header(clean_subject, "utf-8")
        msg["X-Unsent"] = "1"

        if sender and sender.strip():
            msg["From"] = sender.strip()
        if clean_to:
            msg["To"] = ", ".join(clean_to)
        if clean_cc:
            msg["Cc"] = ", ".join(clean_cc)

        html_part = MIMEText(html_body or "", "html", "utf-8")
        msg.attach(html_part)

        if chart_image_path is not None:
            chart_path = Path(chart_image_path)
            if chart_path.is_file():
                ext = chart_path.suffix.lstrip(".").lower()
                subtype = _IMAGE_SUBTYPE_MAP.get(ext, "png")
                img_part = MIMEImage(
                    chart_path.read_bytes(),
                    _subtype=subtype,
                    name=chart_path.name,
                )
                img_part.add_header("Content-ID", f"<{chart_cid}>")
                img_part.add_header(
                    "Content-Disposition",
                    "inline",
                    filename=chart_path.name,
                )
                msg.attach(img_part)

        target_dir = Path(output_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_filename = re.sub(r"[^A-Za-z0-9_.-]", "_", f"briefing_{timestamp}.eml")
        out_path = target_dir / safe_filename
        out_path.write_bytes(msg.as_bytes())

        return DispatchResult(
            success=True,
            mode="eml_export",
            message=(
                f".eml 초안 파일을 저장했습니다 ({out_path.name}). "
                "파일을 더블클릭하면 Outlook 작성 창으로 바로 열립니다."
            ),
            output_path=str(out_path),
        )
    except Exception as exc:
        return DispatchResult(
            success=False,
            mode="eml_export",
            message=f".eml 파일 저장 중 오류가 발생했습니다: {exc}",
        )
