"""OCR-фильтр только для рекламных картинок с предложениями работы на дому."""

from __future__ import annotations

import asyncio
import io
import hashlib
from pathlib import Path
from urllib.request import urlopen
import logging
import re

from typing import Any

logger = logging.getLogger("police.image_job_ad_filter")

# Проверяем только этот конкретный вид рекламы, без расширения на другие категории.
JOB_AD_PATTERNS = (
    re.compile(r"работ[аы]\s+(?:на\s+дому|из\s+дома)"),
    re.compile(r"(?:доход|заработок)[\s\S]{0,35}(?:в\s+день|день)"),
    re.compile(r"пиш(?:ите|и)[\s\S]{0,25}(?:менеджер|полин)"),
)


def normalize_ocr_text(text: str) -> str:
    text = text.lower().replace("ё", "е")
    text = re.sub(r"[^0-9a-zа-я+]+", " ", text)
    return " ".join(text.split())


def looks_like_job_ad_text(text: str) -> bool:
    """Определяет только рекламу работы на дому из примеров пользователя."""
    normalized = normalize_ocr_text(text)
    if not normalized:
        return False

    direct_phrase = any(pattern.search(normalized) for pattern in JOB_AD_PATTERNS)
    if direct_phrase:
        return True

    # OCR иногда искажает отдельные слова, поэтому используем сочетание признаков.
    has_job = any(word in normalized for word in ("работа", "работы", "заработок", "доход"))
    has_remote = any(phrase in normalized for phrase in ("на дому", "из дома"))
    has_daily = "в день" in normalized
    has_contact = "пишите" in normalized and any(word in normalized for word in ("менеджер", "полин"))
    has_adult = "18+" in normalized or "18 +" in normalized

    return (has_job and has_remote) or (has_job and has_daily and has_adult) or (has_job and has_contact)


def _prepare_variants(raw: bytes) -> list[Any]:
    from PIL import Image, ImageEnhance, ImageFilter, ImageOps

    image = Image.open(io.BytesIO(raw))
    if image.width * image.height > 16_000_000:
        raise ValueError("Image exceeds OCR pixel limit")
    image = image.convert("RGB")
    max_side = 1800
    if max(image.size) > max_side:
        image.thumbnail((max_side, max_side))

    gray = ImageOps.grayscale(image)
    contrast = ImageEnhance.Contrast(gray).enhance(2.0)
    sharpened = contrast.filter(ImageFilter.SHARPEN)
    threshold = sharpened.point(lambda px: 255 if px > 155 else 0)
    return [image, sharpened, threshold]


_MODEL_HASH = {
    "rus": "e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225",
    "eng": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
}
_MODEL_DIR = Path(__file__).resolve().parent / ".tessdata"
_ocr_lock = asyncio.Lock()


def _models():
    _MODEL_DIR.mkdir(exist_ok=True)
    for lang, checksum in _MODEL_HASH.items():
        target = _MODEL_DIR / f"{lang}.traineddata"
        if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == checksum:
            continue
        for base in ("https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/",
                     "https://cdn.jsdelivr.net/gh/tesseract-ocr/tessdata_fast@4.1.0/"):
            try:
                with urlopen(base + target.name, timeout=12) as response:
                    raw = response.read(8_000_000)
                if hashlib.sha256(raw).hexdigest() != checksum:
                    raise ValueError("OCR model checksum mismatch")
                tmp = target.with_suffix(".tmp")
                tmp.write_bytes(raw)
                tmp.replace(target)
                break
            except (OSError, ValueError) as error:
                logger.warning("OCR model %s: %s", lang, error)
        else:
            raise RuntimeError(f"Cannot install OCR model {lang}")
    return str(_MODEL_DIR)


def _engine():
    from tesserocr import PyTessBaseAPI
    return PyTessBaseAPI(path=_models(), lang="rus+eng", psm=6)


def check_ocr():
    from PIL import Image, ImageDraw, ImageFont

    with _engine() as api, Image.new("RGB", (350, 90), "white") as sample:
        ImageDraw.Draw(sample).text((10, 10), "12345", font=ImageFont.load_default(size=50), fill="black")
        api.SetImage(sample)
        if api.GetUTF8Text().strip() != "12345":
            raise RuntimeError("OCR sample mismatch")
        logger.info("OCR self-test passed: rus+eng")


def _recognize(raw: bytes) -> str:
    chunks = []
    with _engine() as api:
        for image in _prepare_variants(raw):
            with image:
                api.SetImage(image)
                chunks.append(api.GetUTF8Text())
    return "\n".join(chunks)


async def image_text(bot: Any, message: Any) -> str:
    """Скачивает крупнейшую фотографию, запускает OCR и проверяет нужные фразы."""
    if message.photo:
        image = message.photo[-1]
    elif (message.document and message.document.mime_type in {"image/png", "image/jpeg", "image/webp"}
          and 0 < (message.document.file_size or 0) <= 8_000_000):
        image = message.document
    else:
        return ""

    try:
        buffer = io.BytesIO()
        await bot.download(image, destination=buffer)
        raw = buffer.getvalue()
        if not raw:
            return ""

        async with _ocr_lock:
            return await asyncio.to_thread(_recognize, raw)
    except Exception as error:
        # Ошибка OCR не должна останавливать весь бот.
        logger.exception("Не удалось проверить изображение через OCR: %r", error)
        return ""


async def image_contains_job_ad(bot: Any, message: Any) -> bool:
    return looks_like_job_ad_text(await image_text(bot, message))
