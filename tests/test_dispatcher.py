"""Unit tests for the Outlook and EML dispatcher module."""

from __future__ import annotations

from email import message_from_bytes
from email.header import decode_header
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

from src.dispatcher import (
    dispatch_via_outlook_com,
    export_as_eml,
    is_outlook_com_available,
    parse_recipients,
)
from src.dispatcher.outlook_sender import PR_ATTACH_CONTENT_ID, PR_ATTACH_HIDDEN

# Minimal valid 1x1 transparent PNG bytes
_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00"
    b"\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _decode_mime_header(value: str) -> str:
    parts = decode_header(value)
    decoded: list[str] = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            decoded.append(chunk.decode(charset or "utf-8"))
        else:
            decoded.append(chunk)
    return "".join(decoded)


class TestParseRecipients:
    def test_splits_semicolon_comma_newline_and_deduplicates(self) -> None:
        raw = " alice@ob.co.kr ; bob@ob.co.kr,\nALICE@ob.co.kr\r\n; carol@ob.co.kr ; ; "
        assert parse_recipients(raw) == [
            "alice@ob.co.kr",
            "bob@ob.co.kr",
            "carol@ob.co.kr",
        ]

    def test_accepts_list_input(self) -> None:
        raw = ["a@ob.co.kr; b@ob.co.kr", "B@ob.co.kr", "  c@ob.co.kr  ", ""]
        assert parse_recipients(raw) == ["a@ob.co.kr", "b@ob.co.kr", "c@ob.co.kr"]

    def test_empty_input_returns_empty_list(self) -> None:
        assert parse_recipients("") == []
        assert parse_recipients([]) == []


class TestIsOutlookComAvailable:
    def test_returns_false_on_non_windows(self, monkeypatch) -> None:
        monkeypatch.setattr(sys, "platform", "linux")
        assert is_outlook_com_available() is False

    def test_returns_true_on_windows_when_modules_importable(self, monkeypatch) -> None:
        monkeypatch.setattr(sys, "platform", "win32")
        fake_pythoncom = MagicMock()
        fake_win32com = SimpleNamespace(client=MagicMock())
        monkeypatch.setitem(sys.modules, "pythoncom", fake_pythoncom)
        monkeypatch.setitem(sys.modules, "win32com", fake_win32com)
        monkeypatch.setitem(sys.modules, "win32com.client", fake_win32com.client)

        assert is_outlook_com_available() is True
        fake_win32com.client.Dispatch.assert_not_called()


class TestExportAsEml:
    def test_creates_unsent_eml_with_html_and_inline_chart(self, tmp_path: Path) -> None:
        chart_file = tmp_path / "trend.png"
        chart_file.write_bytes(_TINY_PNG)
        out_dir = tmp_path / "out"

        subject = "[OB맥주] 주간 원부자재 시장 브리핑"
        html_body = '<html><body><h1>브리핑</h1><img src="cid:price_trend_chart"></body></html>'

        result = export_as_eml(
            subject=subject,
            html_body=html_body,
            to_list=["lead@ob.co.kr", "team@ob.co.kr"],
            cc_list=["manager@ob.co.kr"],
            chart_image_path=chart_file,
            chart_cid="price_trend_chart",
            output_dir=out_dir,
            sender="intel@ob.co.kr",
        )

        assert result.success is True
        assert result.mode == "eml_export"
        assert result.output_path is not None

        eml_path = Path(result.output_path)
        assert eml_path.is_file()
        assert eml_path.parent == out_dir
        assert re.match(r"^briefing_\d{8}_\d{6}\.eml$", eml_path.name)

        parsed = message_from_bytes(eml_path.read_bytes())
        assert parsed["X-Unsent"] == "1"
        assert _decode_mime_header(parsed["Subject"]) == subject
        assert parsed["From"] == "intel@ob.co.kr"
        assert parsed["To"] == "lead@ob.co.kr, team@ob.co.kr"
        assert parsed["Cc"] == "manager@ob.co.kr"

        parts = parsed.get_payload()
        assert isinstance(parts, list)
        assert len(parts) == 2

        html_part, image_part = parts
        assert html_part.get_content_type() == "text/html"
        assert html_part.get_payload(decode=True).decode("utf-8") == html_body

        assert image_part.get_content_type() == "image/png"
        assert image_part["Content-ID"] == "<price_trend_chart>"
        assert "inline" in image_part["Content-Disposition"]
        assert image_part.get_payload(decode=True) == _TINY_PNG

    def test_exports_without_chart_and_rejects_empty_subject(self, tmp_path: Path) -> None:
        bad = export_as_eml(
            subject="   ",
            html_body="<p>hi</p>",
            to_list=["a@ob.co.kr"],
            output_dir=tmp_path,
        )
        assert bad.success is False
        assert bad.mode == "eml_export"

        ok = export_as_eml(
            subject="No Chart Briefing",
            html_body="<p>본문</p>",
            to_list=[],
            chart_image_path=tmp_path / "missing.png",
            output_dir=tmp_path,
        )
        assert ok.success is True
        assert ok.output_path is not None
        parsed = message_from_bytes(Path(ok.output_path).read_bytes())
        assert parsed["X-Unsent"] == "1"
        assert len(parsed.get_payload()) == 1


class TestDispatchViaOutlookCom:
    @staticmethod
    def _install_mock_com(monkeypatch):
        mock_pythoncom = MagicMock()
        mock_attachment = MagicMock()
        mock_mail = MagicMock()
        mock_mail.Attachments.Add.return_value = mock_attachment

        mock_outlook = MagicMock()
        mock_outlook.CreateItem.return_value = mock_mail

        mock_client = MagicMock()
        mock_client.Dispatch.return_value = mock_outlook
        fake_win32com = SimpleNamespace(client=mock_client)

        monkeypatch.setitem(sys.modules, "pythoncom", mock_pythoncom)
        monkeypatch.setitem(sys.modules, "win32com", fake_win32com)
        monkeypatch.setitem(sys.modules, "win32com.client", mock_client)

        return mock_pythoncom, mock_client, mock_outlook, mock_mail, mock_attachment

    def test_draft_mode_displays_and_embeds_chart(self, monkeypatch, tmp_path: Path) -> None:
        mock_pythoncom, mock_client, mock_outlook, mock_mail, mock_attachment = (
            self._install_mock_com(monkeypatch)
        )
        chart_file = tmp_path / "chart.png"
        chart_file.write_bytes(_TINY_PNG)

        result = dispatch_via_outlook_com(
            subject="주간 시장 브리핑",
            html_body="<html><body>내용</body></html>",
            to_list=["a@ob.co.kr", "b@ob.co.kr"],
            cc_list=["cc@ob.co.kr"],
            chart_image_path=chart_file,
            chart_cid="price_trend_chart",
            send_immediately=False,
        )

        assert result.success is True
        assert result.mode == "outlook_draft"

        mock_pythoncom.CoInitialize.assert_called_once()
        mock_pythoncom.CoUninitialize.assert_called_once()
        mock_client.Dispatch.assert_called_once_with("Outlook.Application")
        mock_outlook.CreateItem.assert_called_once_with(0)

        assert mock_mail.To == "a@ob.co.kr; b@ob.co.kr"
        assert mock_mail.CC == "cc@ob.co.kr"
        assert mock_mail.Subject == "주간 시장 브리핑"
        assert mock_mail.HTMLBody == "<html><body>내용</body></html>"

        mock_mail.Attachments.Add.assert_called_once_with(str(chart_file.resolve()))
        mock_attachment.PropertyAccessor.SetProperty.assert_any_call(
            PR_ATTACH_CONTENT_ID, "price_trend_chart"
        )
        mock_attachment.PropertyAccessor.SetProperty.assert_any_call(
            PR_ATTACH_HIDDEN, True
        )

        mock_mail.Display.assert_called_once_with(False)
        mock_mail.Send.assert_not_called()

    def test_send_mode_calls_send_and_requires_recipients(self, monkeypatch) -> None:
        mock_pythoncom, _, _, mock_mail, _ = self._install_mock_com(monkeypatch)

        missing_to = dispatch_via_outlook_com(
            subject="제목",
            html_body="<p>본문</p>",
            to_list=[],
            send_immediately=True,
        )
        assert missing_to.success is False
        assert missing_to.mode == "outlook_send"
        mock_pythoncom.CoInitialize.assert_not_called()

        ok = dispatch_via_outlook_com(
            subject="제목",
            html_body="<p>본문</p>",
            to_list=["to@ob.co.kr"],
            send_immediately=True,
        )
        assert ok.success is True
        assert ok.mode == "outlook_send"
        mock_mail.Send.assert_called_once()
        mock_mail.Display.assert_not_called()
        mock_pythoncom.CoUninitialize.assert_called_once()

    def test_graceful_error_handling_when_com_fails(self, monkeypatch) -> None:
        mock_pythoncom, mock_client, _, _, _ = self._install_mock_com(monkeypatch)
        mock_client.Dispatch.side_effect = RuntimeError("COM server unavailable")

        result = dispatch_via_outlook_com(
            subject="제목",
            html_body="<p>본문</p>",
            to_list=["to@ob.co.kr"],
            send_immediately=False,
        )

        assert result.success is False
        assert result.mode == "outlook_draft"
        assert ".eml" in result.message
        mock_pythoncom.CoInitialize.assert_called_once()
        mock_pythoncom.CoUninitialize.assert_called_once()

    def test_graceful_error_when_subject_empty(self) -> None:
        result = dispatch_via_outlook_com(
            subject="",
            html_body="<p>본문</p>",
            to_list=["to@ob.co.kr"],
        )
        assert result.success is False
        assert ".eml" in result.message
