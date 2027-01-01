"""The files in tests/files are invented documents, made for these tests."""

import asyncio
import io
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from PIL import Image

from app.extraction import pdf
from app.extraction.pdf import ExtractedText, extract_pdf

FILES = Path(__file__).parent / "files"
BANGLA = ("৬০,০০০", "৩১/১২/২০২৬", "TX-5550001", "BC-5101", "NB-7204", "সালমা বেগম")
ENGLISH = ("60,000", "31 December 2026", "TX-5550001", "BC-5101", "NB-7204")


def read(name: str) -> ExtractedText:
    return asyncio.run(extract_pdf((FILES / name).read_bytes()))


def save(document: pdfium.PdfDocument) -> bytes:
    file = io.BytesIO()
    document.save(file)
    return file.getvalue()


@pytest.mark.parametrize(
    ("name", "method", "facts"),
    [
        ("text_bangla.pdf", "TEXT_LAYER", BANGLA),
        ("photo_bangla.pdf", "OCR", BANGLA),  # tilted, noisy, with a shadow
        ("sideways_english.pdf", "OCR", ENGLISH),
    ],
)
def test_facts_are_found(name: str, method: str, facts: tuple[str, ...]) -> None:
    result = read(name)
    assert (result.method, result.readable) == (method, True)
    assert [fact for fact in facts if fact not in result.text] == []


def test_unreadable_scan_is_called_unreadable() -> None:
    assert read("unreadable.pdf").readable is False


@pytest.mark.parametrize("data", [b"", b"hello", b"%PDF-1.7\n%%EOF", b"\x00" * 5000])
def test_broken_files_are_unreadable_and_raise_nothing(data: bytes) -> None:
    assert asyncio.run(extract_pdf(data)) == ExtractedText("", "TEXT_LAYER", readable=False)


def test_cut_off_file_raises_nothing() -> None:
    data = (FILES / "text_bangla.pdf").read_bytes()
    asyncio.run(extract_pdf(data[: len(data) // 2]))


def test_empty_page_is_unreadable() -> None:
    document = pdfium.PdfDocument.new()
    document.new_page(595, 842)
    assert asyncio.run(extract_pdf(save(document))).readable is False


def test_text_page_and_scanned_page_in_one_file() -> None:
    document = pdfium.PdfDocument.new()
    for name in ("text_bangla.pdf", "sideways_english.pdf"):
        document.import_pages(pdfium.PdfDocument(FILES / name))
    result = asyncio.run(extract_pdf(save(document)))
    assert (result.method, result.readable) == ("OCR", True)
    assert "সালমা বেগম" in result.text and "delivery fee" in result.text


def test_a_picture_with_a_line_of_text_is_still_a_scan() -> None:
    page = pdfium.PdfDocument(FILES / "sideways_english.pdf")[0]
    assert pdf._is_mostly_picture(page)
    assert not pdf._is_mostly_picture(pdfium.PdfDocument(FILES / "text_bangla.pdf")[0])


def test_codes_that_only_a_font_can_show_are_not_text() -> None:
    assert pdf._is_garbled("\ue001\ue002\ue003 60,000")
    assert not pdf._is_garbled("সালমা বেগম ৬০,০০০ টাকা\r\n")


def test_huge_page_is_drawn_small(monkeypatch: pytest.MonkeyPatch) -> None:
    document = pdfium.PdfDocument.new()
    document.new_page(14_000, 14_000)
    picture = pdf._read_pages(save(document))[0]
    assert isinstance(picture, Image.Image) and max(picture.size) <= pdf.LONGEST_SIDE + 1


@pytest.mark.parametrize("error", [FileNotFoundError("tesseract"), TimeoutError()])
def test_problem_with_tesseract_is_unreadable(monkeypatch: pytest.MonkeyPatch, error) -> None:
    def broken(*_, **__):
        raise error

    monkeypatch.setattr(pdf.subprocess, "run", broken)
    assert read("unreadable.pdf").readable is False


def test_without_poppler_the_page_goes_through_ocr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf, "_read_text_layer", lambda data: [])
    result = read("text_bangla.pdf")
    assert (result.method, result.readable) == ("OCR", True)
    assert "সালমা বেগম" in result.text


def test_many_files_at_once() -> None:
    async def many() -> list[ExtractedText]:
        data = (FILES / "text_bangla.pdf").read_bytes()
        return await asyncio.gather(*(extract_pdf(data) for _ in range(20)))

    assert all(result.readable for result in asyncio.run(many()))
