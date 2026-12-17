"""
logos.py — the event-logo library (<project>/logos/).

Logos are uploaded once in the web app and picked by file name afterwards, so
every track of an event reuses the same artwork. Accepted: PNG, JPEG, WebP,
GIF and SVG. SVG is only ever rasterised here (PyMuPDF), never served as a
live document with scripts.
"""
import re
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from roadbook.config import DATA_DIR

LOGO_DIR = DATA_DIR / "logos"
EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}
MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 40_000_000
RENDER_H_PX = 900  # SVG / oversized rasters are brought to at most this height


class LogoError(ValueError):
    pass


def clean_name(filename: str) -> str:
    """A safe file name for the library: no path parts, plain characters."""
    stem = re.sub(r"[^\w .()-]+", "_", Path(filename or "logo").stem).strip(" .") or "logo"
    return stem[:60] + Path(filename or "").suffix.lower()


def list_logos():
    if not LOGO_DIR.is_dir():
        return []
    return sorted(p.name for p in LOGO_DIR.iterdir() if p.is_file() and p.suffix.lower() in EXTENSIONS)


def resolve(name):
    """Library file for a client-supplied name, or None (unknown / unsafe)."""
    if not name or Path(name).name != name:
        return None
    p = LOGO_DIR / name
    return p if p.is_file() and p.suffix.lower() in EXTENSIONS else None


def load_rgba(path) -> np.ndarray:
    """The logo as a uint8 RGBA array (transparency kept)."""
    path = Path(path)
    if path.suffix.lower() == ".svg":
        import pymupdf as fitz
        try:
            doc = fitz.open(str(path))
            page = doc[0]
            zoom = RENDER_H_PX / max(page.rect.height, 1.0)
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=True)
        except Exception as e:  # malformed SVG
            raise LogoError(f"Unreadable SVG: {e}")
        return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 4).copy()
    try:
        img = Image.open(path)
        if img.width * img.height > MAX_PIXELS:
            raise LogoError("Image too large")
        img = ImageOps.exif_transpose(img).convert("RGBA")
    except LogoError:
        raise
    except Exception as e:
        raise LogoError(f"Unreadable image: {e}")
    if img.height > RENDER_H_PX * 2:
        img = img.resize((round(img.width * RENDER_H_PX * 2 / img.height), RENDER_H_PX * 2), Image.LANCZOS)
    return np.asarray(img)


def save_upload(filename: str, data: bytes) -> str:
    """Validate (extension, size, actually decodable) and store; returns the name."""
    name = clean_name(filename)
    if Path(name).suffix not in EXTENSIONS:
        raise LogoError("Logo must be PNG, JPEG, WebP, GIF or SVG")
    if len(data) > MAX_BYTES:
        raise LogoError("Logo file is over 8 MB")
    LOGO_DIR.mkdir(parents=True, exist_ok=True)
    dest = LOGO_DIR / name
    tmp = LOGO_DIR / f".upload-{name}"
    tmp.write_bytes(data)
    try:
        arr = load_rgba(tmp)
        if arr.shape[0] < 2 or arr.shape[1] < 2:
            raise LogoError("Logo is empty")
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(dest)
    return name
