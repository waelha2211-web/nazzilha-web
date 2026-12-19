"""توليد أيقونات «نزّلها» من الأصل النصي assets/icon-512.png.b64.

المستودع لا يحمل ملفات ثنائية: الأيقونة المرجعية محفوظة نصياً
(Base64) وتُولَّد كل المقاسات وfavicon عند البناء
(`python -m app.icons`) أو عند إقلاع الخدمة إن غابت.
"""
from __future__ import annotations

import base64
import io
import logging
from pathlib import Path

log = logging.getLogger("nazzilha.icons")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SOURCE_B64 = PROJECT_ROOT / "assets" / "icon-512.png.b64"
ICONS_DIR = PROJECT_ROOT / "static" / "icons"

# خلفية maskable كحلية مطابقة لهوية «دمشقي ليلي»
MASKABLE_BG = (5, 10, 36)

PNG_SIZES = {
    "icon-512.png": 512,
    "icon-192.png": 192,
    "apple-touch-icon.png": 180,
    "favicon-32.png": 32,
    "favicon-16.png": 16,
}
MASKABLE_SIZES = {
    "maskable-512.png": 512,
    "maskable-192.png": 192,
}
EXPECTED = [*PNG_SIZES, *MASKABLE_SIZES, "favicon.ico"]


def _load_master():
    from PIL import Image

    raw = base64.b64decode(SOURCE_B64.read_text(encoding="utf-8"))
    master = Image.open(io.BytesIO(raw)).convert("RGB")
    if master.size != (512, 512):
        master = master.resize((512, 512), Image.LANCZOS)
    return master


def generate_icons() -> list[Path]:
    """يولّد كل مقاسات الأيقونات وfavicon.ico في static/icons/."""
    from PIL import Image

    master = _load_master()
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    for name, size in PNG_SIZES.items():
        path = ICONS_DIR / name
        master.resize((size, size), Image.LANCZOS).save(path, "PNG", optimize=True)
        written.append(path)

    for name, size in MASKABLE_SIZES.items():
        # منطقة أمان maskable: العمل الفني بـ80% على خلفية كحلية كاملة
        inner = round(size * 0.8)
        canvas = Image.new("RGB", (size, size), MASKABLE_BG)
        art = master.resize((inner, inner), Image.LANCZOS)
        offset = (size - inner) // 2
        canvas.paste(art, (offset, offset))
        path = ICONS_DIR / name
        canvas.save(path, "PNG", optimize=True)
        written.append(path)

    ico_path = ICONS_DIR / "favicon.ico"
    master.save(
        ico_path,
        "ICO",
        sizes=[(16, 16), (32, 32), (48, 48)],
    )
    written.append(ico_path)
    return written


def ensure_icons() -> None:
    """يولّد الأيقونات عند الإقلاع إن غاب أي منها؛ الفشل لا يوقف الخدمة."""
    if all((ICONS_DIR / name).is_file() for name in EXPECTED):
        return
    try:
        generate_icons()
        log.info("generated app icons from assets/icon-512.png.b64")
    except Exception:  # noqa: BLE001 - الأيقونة لا يجب أن توقف الخدمة
        log.exception("could not generate app icons")


if __name__ == "__main__":
    for generated in generate_icons():
        print(generated.relative_to(PROJECT_ROOT))
