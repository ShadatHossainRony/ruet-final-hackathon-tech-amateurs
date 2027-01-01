"""Reads the text of a PDF. Pages without text, such as scans and photos, go through OCR."""

import asyncio
import io
import logging
import os
import subprocess
import threading
import unicodedata
from dataclasses import dataclass
from typing import Literal

import pypdfium2 as pdfium
from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat

log = logging.getLogger(__name__)

MOST_PAGES = 30
DOTS_PER_INCH = 300
LONGEST_SIDE = 4000  # a page of ten metres must not fill our memory
SECONDS_PER_PAGE = 30
LEAST_LETTERS = 20
LEAST_CONFIDENCE = 50  # of 100, the average over all words that Tesseract found
GOOD_CONFIDENCE = 80  # enough to stop trying
FOOTER_LETTERS = 100  # scanner apps write a line of text under their picture

_at_most_two = asyncio.Semaphore(2)
_pdfium_lock = threading.Lock()  # PDFium doesn't work in two threads at once


@dataclass(frozen=True)
class ExtractedText:
    text: str
    method: Literal["TEXT_LAYER", "OCR", "VISION"]
    readable: bool  # False: treat the file as not read, and say so


async def extract_pdf(data: bytes) -> ExtractedText:
    """Never raises because of a bad file. OCR takes a few seconds for each page."""
    async with _at_most_two:
        return await asyncio.to_thread(_extract, data)


def _extract(data: bytes) -> ExtractedText:
    try:
        pages = _read_pages(data)
    except pdfium.PdfiumError as error:
        log.warning("A PDF could not be opened: %s", error)
        return ExtractedText("", "TEXT_LAYER", readable=False)

    texts, confident = [], True
    for page in pages:
        if isinstance(page, str):
            texts.append(page)
        else:
            text, confidence = _read_picture(page)
            texts.append(text)
            confident = confident and confidence >= LEAST_CONFIDENCE
    text = unicodedata.normalize("NFC", "\n\n".join(texts)).strip()
    has_scan = any(not isinstance(page, str) for page in pages)
    return ExtractedText(
        text=text,
        method="OCR" if has_scan else "TEXT_LAYER",
        readable=confident and _count_letters(text) >= LEAST_LETTERS,
    )


def _read_pages(data: bytes) -> list[str | Image.Image]:
    """The text of each page, or its picture if it has no usable text."""
    texts = _read_text_layer(data)
    with _pdfium_lock:
        pdf = pdfium.PdfDocument(data)
        try:
            if len(pdf) > MOST_PAGES:
                log.warning("Reading only %s of %s pages", MOST_PAGES, len(pdf))
            texts += [""] * len(pdf)
            return [_read_page(pdf[n], texts[n]) for n in range(min(len(pdf), MOST_PAGES))]
        finally:
            pdf.close()


def _read_text_layer(data: bytes) -> list[str]:
    """One text for each page. Poppler does this, because PDFium puts spaces into Bangla words."""
    command = ["pdftotext", "-layout", "-enc", "UTF-8", "-l", str(MOST_PAGES), "-", "-"]
    try:
        result = subprocess.run(
            command, input=data, capture_output=True, timeout=SECONDS_PER_PAGE, check=True
        )
    except (subprocess.SubprocessError, OSError) as error:
        log.warning("Could not read the text of a PDF, trying OCR: %s", type(error).__name__)
        return []
    return result.stdout.decode(errors="replace").split("\f")


def _read_page(page: pdfium.PdfPage, text: str) -> str | Image.Image:
    needed = FOOTER_LETTERS if _is_mostly_picture(page) else LEAST_LETTERS
    if _count_letters(text) >= needed and not _is_garbled(text):
        return text
    scale = min(DOTS_PER_INCH / 72, LONGEST_SIDE / max(page.get_size()))
    return page.render(scale=scale, grayscale=True).to_pil()


def _is_mostly_picture(page: pdfium.PdfPage) -> bool:
    width, height = page.get_size()
    for picture in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]):
        left, bottom, right, top = picture.get_bounds()
        if (right - left) * (top - bottom) > width * height / 2:
            return True
    return False


def _count_letters(text: str) -> int:
    return sum(character.isalnum() for character in text)


def _is_garbled(text: str) -> bool:
    """Some PDFs, often in Bangla, contain codes that only their own font can show."""
    strange = sum(unicodedata.category(c) in ("Co", "Cn", "Cc") and not c.isspace() for c in text)
    return strange + text.count("\ufffd") > len(text) * 0.02


def _read_picture(page: Image.Image) -> tuple[str, float]:
    """Returns the best text we can get and how sure Tesseract is, from 0 to 100."""
    page = page.convert("L")
    best = ("", 0.0)
    # Most pages are good at the first try. The others are very noisy or lie on their side.
    for blur, turn in ((1.5, 0), (2.5, 0), (1.5, 90), (1.5, 270)):
        attempt = _recognise(_straighten(_clean(page.rotate(turn, expand=True), blur)))
        best = max(best, attempt, key=lambda result: result[1])
        if best[1] >= GOOD_CONFIDENCE:
            break
    return best


def _clean(page: Image.Image, blur: float) -> Image.Image:
    """Removes noise and shadows: black text on an evenly white page."""
    page = page.filter(ImageFilter.GaussianBlur(blur))
    small = page.resize((max(1, page.width // 8), max(1, page.height // 8)))
    paper = small.filter(ImageFilter.MedianFilter(9)).filter(ImageFilter.GaussianBlur(6))
    ink = ImageChops.subtract(paper.resize(page.size), page)
    return ImageOps.autocontrast(ImageOps.invert(ink), cutoff=(1, 40))


def _straighten(page: Image.Image) -> Image.Image:
    """Tesseract loses long lines on a tilted page."""
    small = ImageOps.invert(page)
    small.thumbnail((800, 800))

    def contrast_of_rows(angle: float) -> float:
        # If the lines are level, rows full of ink and empty rows take turns.
        turned = small.rotate(angle, resample=Image.Resampling.BILINEAR)
        return ImageStat.Stat(turned.resize((1, turned.height), Image.Resampling.BOX)).var[0]

    angle = max((step / 2 for step in range(-14, 15)), key=contrast_of_rows)
    return page.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)


def _recognise(image: Image.Image) -> tuple[str, float]:
    picture = io.BytesIO()
    image.save(picture, "PNG")
    try:
        result = subprocess.run(
            # --psm 1 also turns pages that lie on their side.
            ["tesseract", "stdin", "stdout", "-l", "ben+eng", "--psm", "1", "--dpi", "300", "tsv"],
            input=picture.getvalue(),
            capture_output=True,
            timeout=SECONDS_PER_PAGE,
            check=True,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        )
    except (subprocess.SubprocessError, OSError) as error:
        log.warning("OCR failed: %s", type(error).__name__)
        return "", 0
    return _join_words(result.stdout.decode())


def _join_words(table: str) -> tuple[str, float]:
    lines: dict[tuple[str, ...], list[str]] = {}
    letters = total = 0.0
    for row in table.splitlines()[1:]:
        cells = row.split("\t")
        confidence, word = float(cells[10]), cells[11].strip()
        if confidence < 0 or not word:
            continue
        lines.setdefault(tuple(cells[1:5]), []).append(word)
        letters += len(word)
        total += confidence * len(word)
    text = "\n".join(" ".join(words) for words in lines.values())
    return text, total / letters if letters else 0
