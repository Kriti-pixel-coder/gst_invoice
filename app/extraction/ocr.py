"""Image / scanned PDF -> text, using Tesseract.

Tesseract is a separate program. Set TESSERACT_CMD in .env if it is not on PATH, e.g.
TESSERACT_CMD=C:\\Program Files\\Tesseract-OCR\\tesseract.exe

Pipeline: resize -> illumination normalization -> denoise -> deskew -> adaptive threshold
-> remove table lines -> Tesseract word boxes -> rebuild text row by row (wide gaps shown as " | ").
"""
import io
import os
import shutil
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from statistics import median

import cv2
import numpy as np
import pymupdf
import pytesseract
from dotenv import load_dotenv
from PIL import Image, ImageOps

load_dotenv()

_WINDOWS_DEFAULT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
TARGET_WIDTH = 2400
LOW_CONF = 60
TESS_CONFIG = "--oem 1 --psm {psm} -c preserve_interword_spaces=1"


class OCRError(Exception):
    """OCR could not run or found no text."""


@dataclass
class OCRResult:
    text: str            # rows rebuilt from word boxes; wide gaps shown as " | "
    mean_conf: float     # 0-100, average over words
    low_conf_words: int  # words below LOW_CONF


@lru_cache(maxsize=1)
def _configure() -> None:
    cmd = os.getenv("TESSERACT_CMD") or shutil.which("tesseract")
    if not cmd and Path(_WINDOWS_DEFAULT).exists():
        cmd = _WINDOWS_DEFAULT
    if not cmd:
        raise OCRError(
            "Tesseract was not found. Install it, or set TESSERACT_CMD in your .env file."
        )
    pytesseract.pytesseract.tesseract_cmd = cmd


# --- preprocessing ---------------------------------------------------------

def _deskew(gray: np.ndarray) -> np.ndarray:
    """Two-stage rotation search on the inner page region to avoid table-border bias."""
    small = cv2.resize(gray, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    inv = 255 - cv2.threshold(small, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    h, w = inv.shape
    crop = inv[int(h * 0.12):int(h * 0.88), int(w * 0.12):int(w * 0.88)]
    ch, cw = crop.shape
    if ch < 20 or cw < 20:
        crop, ch, cw = inv, h, w

    best_angle, best_score = 0.0, -1.0
    for angle in np.arange(-6.0, 6.1, 0.5):
        m = cv2.getRotationMatrix2D((cw / 2, ch / 2), float(angle), 1.0)
        rot = cv2.warpAffine(crop, m, (cw, ch), flags=cv2.INTER_NEAREST)
        score = float(np.var(rot.sum(axis=1)))
        if score > best_score:
            best_angle, best_score = float(angle), score
    for angle in np.arange(best_angle - 0.5, best_angle + 0.51, 0.1):
        m = cv2.getRotationMatrix2D((cw / 2, ch / 2), float(angle), 1.0)
        rot = cv2.warpAffine(crop, m, (cw, ch), flags=cv2.INTER_NEAREST)
        score = float(np.var(rot.sum(axis=1)))
        if score > best_score:
            best_angle, best_score = float(angle), score

    if abs(best_angle) < 0.2:
        return gray
    gh, gw = gray.shape
    m = cv2.getRotationMatrix2D((gw / 2, gh / 2), best_angle, 1.0)
    return cv2.warpAffine(gray, m, (gw, gh), flags=cv2.INTER_CUBIC,
                          borderMode=cv2.BORDER_REPLICATE)


def _remove_table_lines(bw: np.ndarray) -> np.ndarray:
    """bw is black text on white. Paint long horizontal/vertical lines white."""
    inv = 255 - bw
    h, w = inv.shape
    horiz = cv2.morphologyEx(inv, cv2.MORPH_OPEN,
                             cv2.getStructuringElement(cv2.MORPH_RECT, (max(w // 30, 25), 1)))
    vert = cv2.morphologyEx(inv, cv2.MORPH_OPEN,
                            cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(h // 30, 25))))
    mask = cv2.dilate(cv2.bitwise_or(horiz, vert), np.ones((3, 3), np.uint8))
    out = bw.copy()
    out[mask > 0] = 255
    return out


def preprocess(img: Image.Image) -> np.ndarray:
    img = ImageOps.exif_transpose(img).convert("L")
    gray = np.array(img)
    scale = TARGET_WIDTH / gray.shape[1]
    interp = cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA
    gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=interp)
    # Remove uneven lighting gradients and dark photo backgrounds before thresholding
    bg = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (31, 31)))
    norm = cv2.divide(gray, np.maximum(bg, 1), scale=255)
    norm = cv2.fastNlMeansDenoising(norm, h=7)
    norm = _deskew(norm)
    bw = cv2.adaptiveThreshold(norm, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                               cv2.THRESH_BINARY, 41, 13)
    return _remove_table_lines(bw)


# --- row reconstruction ----------------------------------------------------

def _rows_from_words(data: dict) -> tuple[str, float, int]:
    words = []
    for i, txt in enumerate(data["text"]):
        txt, conf = txt.strip(), float(data["conf"][i])
        if txt and conf >= 0:
            words.append((data["left"][i], data["top"][i], data["width"][i],
                          data["height"][i], txt, conf))
    if not words:
        return "", 0.0, 0

    med_h = median(w[3] for w in words)
    words.sort(key=lambda w: w[1] + w[3] / 2)

    rows, current, cy = [], [words[0]], words[0][1] + words[0][3] / 2
    for w in words[1:]:
        c = w[1] + w[3] / 2
        if abs(c - cy) > 0.6 * med_h:
            rows.append(current)
            current, cy = [w], c
        else:
            current.append(w)
            cy = sum(x[1] + x[3] / 2 for x in current) / len(current)
    rows.append(current)

    lines = []
    for row in rows:
        row.sort(key=lambda w: w[0])
        parts = [row[0][4]]
        for prev, cur in zip(row, row[1:]):
            gap = cur[0] - (prev[0] + prev[2])
            parts.append(" | " if gap > 2 * med_h else " ")
            parts.append(cur[4])
        lines.append("".join(parts))

    confs = [w[5] for w in words]
    return "\n".join(lines), sum(confs) / len(confs), sum(c < LOW_CONF for c in confs)


# --- OCR -------------------------------------------------------------------

def ocr_image(img: Image.Image, psm: int = 6) -> OCRResult:
    _configure()
    try:
        data = pytesseract.image_to_data(
            preprocess(img), lang="eng", config=TESS_CONFIG.format(psm=psm),
            output_type=pytesseract.Output.DICT, timeout=60,
        )
    except (pytesseract.TesseractError, RuntimeError) as exc:  # RuntimeError = timeout
        raise OCRError(f"Tesseract failed: {exc}") from exc
    text, mean_conf, low = _rows_from_words(data)
    return OCRResult(text, mean_conf, low)


def _open_image(data: bytes) -> Image.Image:
    try:
        return Image.open(io.BytesIO(data))
    except Exception as exc:
        raise OCRError(f"Could not open this file as an image: {exc}") from exc


def ocr_image_bytes_with_confidence(data: bytes) -> OCRResult:
    return _non_empty(ocr_image(_open_image(data)))


def ocr_pdf_bytes_with_confidence(data: bytes, dpi: int = 300) -> OCRResult:
    """Render every page to an image and OCR it. Confidence = worst page."""
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise OCRError(f"Could not open this file as a PDF: {exc}") from exc
    results = []
    with doc:
        for page in doc:
            pix = page.get_pixmap(dpi=dpi)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            results.append(ocr_image(img))
    if not results:
        raise OCRError("This PDF has no pages.")
    return _non_empty(OCRResult(
        text="\n".join(r.text for r in results),
        mean_conf=min(r.mean_conf for r in results),
        low_conf_words=sum(r.low_conf_words for r in results),
    ))


# Plain-text versions: same signatures as before, so callers keep working.
def ocr_image_bytes(data: bytes) -> str:
    return ocr_image_bytes_with_confidence(data).text


def ocr_pdf_bytes(data: bytes, dpi: int = 300) -> str:
    return ocr_pdf_bytes_with_confidence(data, dpi).text


def _non_empty(result: OCRResult) -> OCRResult:
    result.text = result.text.strip()
    if not result.text:
        raise OCRError("OCR found no text in this file. The image may be too blurry or dark.")
    return result
