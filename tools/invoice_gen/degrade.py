"""Turn a clean PDF into a scan (image-only PDF) or a phone-photo style JPEG."""

import random

import numpy as np
import pymupdf
from PIL import Image, ImageFilter

BICUBIC = getattr(Image, "Resampling", Image).BICUBIC
PERSPECTIVE = getattr(Image, "Transform", Image).PERSPECTIVE


def rasterize(pdf_path: str, dpi: int) -> Image.Image:
    page = pymupdf.open(pdf_path)[0]
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(dpi / 72, dpi / 72), alpha=False)
    return Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)


def _noise(img: Image.Image, sigma: float, rng: random.Random) -> Image.Image:
    array = np.asarray(img, dtype=np.float32)
    generator = np.random.default_rng(rng.randint(0, 2**31))
    noise = generator.normal(0, sigma, array.shape[:2])
    if array.ndim == 3:
        noise = noise[..., None]
    return Image.fromarray(np.clip(array + noise, 0, 255).astype(np.uint8))


def _perspective_coeffs(output_corners, input_corners):
    rows = []
    for (x, y), (u, v) in zip(output_corners, input_corners):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y])
    return np.linalg.solve(np.array(rows, dtype=float), np.array(input_corners, dtype=float).reshape(8))


def make_scan_pdf(pdf_path: str, out_path: str, rng: random.Random) -> None:
    """A flatbed-scanner look: slight tilt, grey tint, soft noise. Saved as an image-only PDF."""
    img = rasterize(pdf_path, 200)
    img = img.rotate(rng.uniform(-1.2, 1.2), resample=BICUBIC, fillcolor=(250, 250, 250))
    img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.2, 0.5)))
    img = _noise(img.convert("L"), rng.uniform(2, 5), rng)
    img.save(out_path, "PDF", resolution=200)


def make_photo_jpg(pdf_path: str, out_path: str, rng: random.Random) -> None:
    """A phone-photo look: paper on a table, perspective, uneven light, blur, noise, JPEG artefacts."""
    page = rasterize(pdf_path, 200)
    w, h = page.size
    pad = int(0.09 * max(w, h))
    tone = rng.randint(70, 150)
    table = Image.new("RGB", (w + 2 * pad, h + 2 * pad), (tone, int(tone * 0.92), int(tone * 0.82)))
    table.paste(page, (pad, pad))
    big_w, big_h = table.size

    jitter = 0.03 * min(big_w, big_h)
    corners = [(0, 0), (big_w, 0), (big_w, big_h), (0, big_h)]
    moved = [(x + rng.uniform(-jitter, jitter), y + rng.uniform(-jitter, jitter)) for x, y in corners]
    coeffs = _perspective_coeffs(moved, corners)
    img = table.transform(table.size, PERSPECTIVE, tuple(coeffs), resample=BICUBIC, fillcolor=(tone,) * 3)
    img = img.rotate(rng.uniform(-3, 3), resample=BICUBIC, fillcolor=(tone,) * 3)

    # uneven lighting: a soft gradient across the picture
    ys, xs = np.mgrid[0:img.size[1], 0:img.size[0]].astype(np.float32)
    angle = rng.uniform(0, 2 * np.pi)
    ramp = (xs * np.cos(angle) + ys * np.sin(angle))
    ramp = (ramp - ramp.min()) / (ramp.max() - ramp.min())
    light = rng.uniform(0.78, 0.9) + ramp * rng.uniform(0.15, 0.3)
    img = Image.fromarray(np.clip(np.asarray(img, dtype=np.float32) * light[..., None], 0, 255).astype(np.uint8))

    img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.3, 0.8)))
    img = _noise(img, rng.uniform(2, 5), rng)
    long_edge = rng.choice([1800, 2100, 2400])
    scale = long_edge / max(img.size)
    img = img.resize((int(img.size[0] * scale), int(img.size[1] * scale)), BICUBIC)
    img.save(out_path, "JPEG", quality=rng.randint(60, 85))
