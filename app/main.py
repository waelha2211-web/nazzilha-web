"""خدمة «نزّلها» ويب — خلفية FastAPI.

عقد API ثابت للواجهة في static/:
  GET  /healthz
  POST /api/preview            {"url"} -> بيانات معاينة أو {"error": عربي}
  POST /api/jobs               {"url","quality"} -> {"id"}
  GET  /api/jobs/{id}          -> حالة/تقدم/رسالة/اسم ملف
  POST /api/jobs/{id}/cancel   -> {"ok": true}
  GET  /api/jobs/{id}/file     -> تنزيل الملف ثم حذفه
  GET  /                       -> static/index.html

لا تخزين دائم: المهام في الذاكرة والملفات في مجلد مؤقت يُنظَّف تلقائياً،
ولا روابط CDN موقعة في الردود أو السجلات.
"""
from __future__ import annotations

import logging
import mimetypes
import shutil
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from . import engine, native, parsers
from .icons import ensure_icons
from .config import SETTINGS
from .security import (
    CanceledError,
    DefinitiveError,
    RateLimiter,
    UserError,
    clean_filename,
    client_ip,
    strip_urls,
    validate_public_url,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("nazzilha")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = PROJECT_ROOT / "static"

# الأيقونات تُولَّد من الأصل النصي assets/icon-512.png.b64 (لا ثنائيات في المستودع)
ensure_icons()

preview_limiter = RateLimiter(SETTINGS.rate_limit_previews_per_hour)
job_limiter = RateLimiter(SETTINGS.rate_limit_jobs_per_hour)
executor = ThreadPoolExecutor(
    max_workers=SETTINGS.max_concurrent_jobs, thread_name_prefix="nazzilha-job"
)


# --------------------------------------------------------------------- jobs

@dataclass
class Job:
    id: str
    url: str
    quality: str
    status: str = "queued"  # queued|running|done|error|canceled
    progress: float = 0.0
    message: str = "في قائمة الانتظار…"
    filename: str | None = None
    size: int | None = None
    kind: str = "video"  # video|image|gallery (للسجل والواجهة)
    count: int = 1
    error: str | None = None
    file_path: Path | None = None
    dir_path: Path | None = None
    created_at: float = field(default_factory=time.monotonic)
    finished_at: float | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)


_jobs: dict[str, Job] = {}
_jobs_lock = threading.Lock()


def _get_job(job_id: str) -> Job | None:
    with _jobs_lock:
        return _jobs.get(job_id)


def _delete_job(job_id: str) -> None:
    with _jobs_lock:
        job = _jobs.pop(job_id, None)
    if job and job.dir_path:
        shutil.rmtree(job.dir_path, ignore_errors=True)


def _cleanup_loop() -> None:
    """حذف المهام المنتهية وملفاتها بعد انتهاء الصلاحية القصيرة."""
    while True:
        time.sleep(30)
        now = time.monotonic()
        with _jobs_lock:
            expired = [
                job.id for job in _jobs.values()
                if job.finished_at is not None
                and now - job.finished_at > SETTINGS.file_ttl_seconds
            ]
        for job_id in expired:
            _delete_job(job_id)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    SETTINGS.tmp_dir.mkdir(parents=True, exist_ok=True)
    # بقايا تشغيل سابق (مهام في الذاكرة ضاعت أصلاً) تُحذف عند الإقلاع
    for child in SETTINGS.tmp_dir.iterdir():
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)
    threading.Thread(target=_cleanup_loop, daemon=True, name="nazzilha-cleanup").start()
    log.info("nazzilha-web ready (ffmpeg=%s)", bool(engine.ffmpeg_exe()))
    yield


app = FastAPI(title="نزّلها", docs_url=None, redoc_url=None, lifespan=lifespan)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


@app.exception_handler(UserError)
async def user_error_handler(_request: Request, exc: UserError):
    # definitive: لا تنفع طريقة بديلة (ستوري مقفل بتسجيل الدخول مثلاً)
    # فتعرض الواجهة الرسالة كما هي دون «فيك تكمل التحميل عادي»
    return JSONResponse(
        {"error": exc.message,
         "definitive": isinstance(exc, DefinitiveError)},
        status_code=exc.status_code,
    )


@app.exception_handler(RequestValidationError)
async def validation_handler(_request: Request, _exc: RequestValidationError):
    return JSONResponse(
        {"error": "بيانات غير صالحة؛ تأكد من الرابط والجودة المطلوبة."},
        status_code=422,
    )


# --------------------------------------------------------------- job runner

def _set_progress(job: Job, percent: float, message: str) -> None:
    job.progress = max(0.0, min(100.0, percent))
    if message:
        job.message = message


def _finish(job: Job, status: str, message: str, error: str | None = None) -> None:
    job.status = status
    job.message = message
    job.error = error
    job.finished_at = time.monotonic()
    job.url = ""  # لا نحتفظ بالرابط بعد انتهاء المهمة


def _process_watermark(
    job: Job, platform: str, source: Path, deadline: float,
    username: str | None = None,
) -> tuple[Path, str]:
    """معالجة علامة سناب/لايكي الموقوتة؛ يعيد (الملف، ملاحظة عربية).

    فشل المعالجة لا يُفشل التحميل أبداً: يُسلَّم الأصلي مع تنبيه صريح.
    MP3 لا يمر هنا أصلاً (يُستخرج من الصوت الأصلي دون قص أو معالجة).
    """
    assert job.dir_path is not None
    if platform not in ("سناب شات", "لايكي") or job.quality == "mp3":
        return source, ""
    _set_progress(job, 95, f"عم عالج علامة {platform}…")
    processed = job.dir_path / "media-processed.mp4"
    if processed == source:
        processed = job.dir_path / "media-processed-2.mp4"
    try:
        if platform == "سناب شات":
            engine.blur_snapchat_watermark(
                source, processed, job.cancel_event.is_set, deadline,
                target_tier=engine.QUALITY_TIERS.get(job.quality, 0),
                username=username,
            )
        else:
            engine.process_likee_watermark(
                source, processed, job.cancel_event.is_set, deadline,
                target_tier=engine.QUALITY_TIERS.get(job.quality, 0),
                username=username,
            )
    except CanceledError:
        raise
    except UserError:
        processed.unlink(missing_ok=True)
        return source, (
            f"تعذرت معالجة علامة {platform} هذه المرة، "
            "فالملف هو الأصلي بعلامته."
        )
    if source != processed:
        source.unlink(missing_ok=True)
    return processed, ""


def _native_download(job: Job, resolved: native.Resolved, deadline: float) -> tuple[Path, str, str]:
    """تنزيل ملف CDN مباشر + MP3/معالجة علامة سناب أو لايكي. يعيد (ملف، اسم، ملاحظة)."""
    assert job.dir_path is not None
    cand = resolved.candidate
    assert cand is not None
    if cand.width and cand.height:
        _set_progress(job, 2, f"لقيت الفيديو ({cand.width}×{cand.height}). جارٍ التحميل…")
    else:
        _set_progress(job, 2, "لقيت الفيديو. جارٍ التحميل…")
    raw = job.dir_path / "media.mp4"
    native.download_direct(
        cand, resolved.referer, raw, resolved.platform,
        lambda p, m: _set_progress(job, p, m),
        job.cancel_event.is_set, deadline,
    )
    _, _, duration = engine.probe_media(raw)
    if duration and duration > SETTINGS.max_duration_seconds:
        raise UserError(
            f"مدة الفيديو أطول من الحد المسموح "
            f"({SETTINGS.max_duration_seconds // 60} دقيقة)."
        )
    if job.quality == "mp3":
        _set_progress(job, 99, "جارٍ استخراج الصوت…")
        mp3 = job.dir_path / "media.mp3"
        engine.extract_mp3(raw, mp3, job.cancel_event.is_set, deadline)
        raw.unlink(missing_ok=True)
        return mp3, clean_filename(resolved.stem, "mp3"), resolved.note

    output, note = _process_watermark(
        job, resolved.platform, raw, deadline, resolved.username)
    return output, clean_filename(resolved.stem, "mp4"), \
        " ".join(part for part in (note, resolved.note) if part)


def _convert_image(source: Path, dest: Path) -> tuple[Path, str]:
    """تحويل صورة إلى JPEG إن أمكن بأمان؛ GIF المتحرك يبقى كما هو.

    يعيد (الملف، الامتداد). فشل التحويل يسلّم الأصلي بامتداده الحقيقي
    من فحص المحتوى لا من الرابط، فلا ملف باسم مضلّل.
    """
    from PIL import Image

    try:
        with Image.open(source) as img:
            fmt = (img.format or "").lower()
            if fmt == "gif":
                return source, "gif"
            if fmt == "jpeg":
                return source, "jpg"  # الأصل كما هو، بلا إعادة ترميز
            if fmt not in ("jpeg", "png", "webp"):
                raise UserError("صيغة صورة غير مدعومة.")
            img.load()
            if img.mode in ("RGBA", "LA", "P"):
                background = Image.new("RGB", img.size, (255, 255, 255))
                rgba = img.convert("RGBA")
                background.paste(rgba, mask=rgba.split()[3])
                img = background
            elif img.mode != "RGB":
                img = img.convert("RGB")
            img.save(dest, "JPEG", quality=92)
        if dest.is_file() and dest.stat().st_size > 0:
            return dest, "jpg"
    except UserError:
        raise
    except Exception:  # noqa: BLE001 - أصل غير قابل للتحويل يُسلَّم كما هو
        pass
    # الأصلي كما هو بامتداده من ترويسة المحتوى
    try:
        with Image.open(source) as img:
            fmt = (img.format or "").lower()
    except Exception:  # noqa: BLE001
        raise UserError("الملف الواصل ليس صورة صالحة، حاول مرة أخرى.") from None
    ext = {"jpeg": "jpg", "png": "png", "webp": "webp", "gif": "gif"}.get(fmt)
    if not ext:
        raise UserError("الملف الواصل ليس صورة مدعومة، حاول مرة أخرى.")
    return source, ext


def _image_download(
    job: Job, resolved: native.Resolved, deadline: float,
) -> tuple[Path, str, str]:
    """صورة مفردة بأعلى دقة، أو ألبوم كامل ZIP واحد بأسماء مرقمة.

    كل عناصر الكاروسيل/المعرض بالترتيب (قرار وائل: كل الصور)، ولو
    مختلطة صوراً وفيديو كما في التطبيق: الصورة بأعلى دقة، والفيديو
    بالجودة المختارة (MP3 يستخرج صوت الفيديو وتبقى الصور كما هي).
    فشل عنصر لا يُسقط الباقي: يُسلَّم ما نجح مع ملاحظة صريحة بالعدد.
    الإلغاء بين العناصر فعلي، ومجموع الحجم بسقف الملف الواحد نفسه.
    """
    assert job.dir_path is not None
    items = resolved.items or [
        {"kind": "image", "candidate": cand} for cand in resolved.images
    ]
    if not items:
        raise UserError("ما لقيت عناصر قابلة للتحميل في هذا المنشور.")
    job.kind = "gallery" if len(items) > 1 else "image"
    job.count = len(items)
    if len(items) == 1 and items[0]["kind"] == "image":
        cand = items[0]["candidate"]
        dims = f" ({cand.width}×{cand.height})" if cand.width and cand.height else ""
        _set_progress(job, 2, f"لقيت الصورة{dims} بأعلى دقة. جارٍ التحميل…")
        raw = job.dir_path / "image-raw"
        native.download_image(
            cand, resolved.referer, raw, resolved.platform,
            lambda p, m: _set_progress(job, p, m),
            job.cancel_event.is_set, deadline,
        )
        _set_progress(job, 99, "جارٍ تجهيز الصورة…")
        output, ext = _convert_image(raw, job.dir_path / "image.jpg")
        return output, clean_filename(resolved.stem, ext, "nazzilha-image"), resolved.note

    image_total = sum(1 for i in items if i["kind"] == "image")
    video_total = len(items) - image_total
    noun = "صور" if not video_total else "عناصر"
    _set_progress(
        job, 2,
        f"لقيت ألبوماً من {len(items)} {noun}. جارٍ تحميلها كلها…")
    converted: list[tuple[int, Path, str]] = []
    failed = 0
    total_bytes = 0
    for index, item in enumerate(items, start=1):
        if job.cancel_event.is_set():
            raise CanceledError()
        cand = item["candidate"]
        base = (index - 1) * 100.0 / len(items)
        span = 100.0 / len(items)
        label = "الصورة" if item["kind"] == "image" else "الفيديو"
        _set_progress(
            job, base, f"جارٍ تحميل {label} {index} من {len(items)}…")
        raw = job.dir_path / f"item-{index}-raw"
        try:
            if item["kind"] == "image":
                native.download_image(
                    cand, resolved.referer, raw, resolved.platform,
                    lambda p, m, b=base, sp=span: _set_progress(
                        job, b + sp * p / 100.0, m),
                    job.cancel_event.is_set, deadline,
                )
                output, ext = _convert_image(
                    raw, job.dir_path / f"item-{index}.jpg")
            else:
                native.download_direct(
                    cand, resolved.referer, raw, resolved.platform,
                    lambda p, m, b=base, sp=span: _set_progress(
                        job, b + sp * p / 100.0, m),
                    job.cancel_event.is_set, deadline,
                )
                _, _, duration = engine.probe_media(raw)
                if duration and duration > SETTINGS.max_duration_seconds:
                    raise UserError(
                        "مدة فيديو في الألبوم أطول من الحد المسموح "
                        f"({SETTINGS.max_duration_seconds // 60} دقيقة).")
                if job.quality == "mp3":
                    output = engine.extract_mp3(
                        raw, job.dir_path / f"item-{index}.mp3",
                        job.cancel_event.is_set, deadline)
                    ext = "mp3"
                    raw.unlink(missing_ok=True)
                else:
                    output, ext = raw, "mp4"
        except CanceledError:
            raise
        except UserError:
            failed += 1
            raw.unlink(missing_ok=True)
            continue
        total_bytes += output.stat().st_size
        if total_bytes > SETTINGS.max_file_bytes:
            raise UserError(
                "حجم الألبوم أكبر من الحد المسموح "
                f"({SETTINGS.max_file_bytes // (1024 * 1024)}MB)، "
                "جرّب جودة أدنى.")
        # ترقيم ZIP بالموضع الأصلي إن عُرف (ستوري/هايلايت): فشل عنصر
        # وسطي أو غيابه لا يزحزح أرقام الباقي عن ترتيبها الحقيقي
        converted.append((item.get("position") or index, output, ext))
    if not converted:
        raise UserError(
            f"تعذر تحميل عناصر الألبوم من {resolved.platform}، "
            "حاول مرة أخرى بعد قليل.")
    if job.cancel_event.is_set():
        raise CanceledError()
    _set_progress(job, 99, "جارٍ ضغط الألبوم في ملف ZIP واحد…")
    archive = job.dir_path / "album.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED) as zf:
        for index, path, ext in converted:
            zf.write(path, arcname=f"{resolved.stem}-{index}.{ext}")
    job.count = len(converted)
    note = resolved.note
    if job.quality == "mp3" and video_total and image_total:
        note = (f"{note} اخترت MP3: فيديوهات المنشور صارت MP3 "
                "والصور بقيت بأعلى دقة كما هي.").strip()
    elif job.quality == "mp3" and not video_total:
        note = (f"{note} اخترت MP3 لكن المنشور صور، فحُفظت الصور "
                "بأعلى دقة كما هي.").strip()
    if failed:
        partial = (f"نزّلنا {len(converted)} من {len(items)} {noun}؛ "
                   f"{failed} تعذر تحميلها هذه المرة.")
        note = f"{note} {partial}".strip()
    elif not note:
        note = (f"تم تحميل الألبوم كاملاً: {len(converted)} {noun} "
                "في ملف ZIP واحد.")
    return archive, clean_filename(resolved.stem, "zip", "nazzilha-album"), note


def _resolved_download(
    job: Job, resolved: native.Resolved, deadline: float,
) -> tuple[Path, str, str]:
    """توجيه نتيجة أصلية بحسب نوعها: صورة/ألبوم أو HLS أو MP4 مباشر."""
    if resolved.kind in ("image", "gallery"):
        return _image_download(job, resolved, deadline)
    if resolved.hls_url:
        return _hls_download(job, resolved, deadline)
    return _native_download(job, resolved, deadline)


def _hls_download(
    job: Job, resolved: native.Resolved, deadline: float,
) -> tuple[Path, str, str]:
    """تنزيل قائمة HLS رئيسية (فيميو/ديلي موشن) عبر yt-dlp بترويسات المشغّل.

    درجات الجودة تختار متغير HLS المناسب، وMP3 من الصوت. فشل 403 من
    CDN (حجب مركز بيانات) يُقال صراحة باسم المنصة، لا فشلاً صامتاً.
    """
    assert job.dir_path is not None and resolved.hls_url is not None
    if resolved.duration and resolved.duration > SETTINGS.max_duration_seconds:
        raise UserError(
            f"مدة الفيديو أطول من الحد المسموح "
            f"({SETTINGS.max_duration_seconds // 60} دقيقة)."
        )
    _set_progress(job, 2, "لقيت الفيديو. جارٍ التحميل…")
    try:
        output, _title = engine.ytdlp_download(
            resolved.hls_url, job.quality, job.dir_path,
            lambda p, m: _set_progress(job, p, m),
            job.cancel_event.is_set, deadline,
            http_headers=resolved.http_headers,
            impersonate=True, platform=resolved.platform,
        )
    except (CanceledError, DefinitiveError):
        raise
    except UserError as exc:
        if "403" in exc.message:
            raise UserError(
                f"{resolved.platform} أعطى بيانات الفيديو لكن خادم "
                "ملفاته رفض التحميل من خادمنا (HTTP 403)؛ المنصة تحجب "
                "خوادم مراكز البيانات غالباً. جرّب مرة أخرى بعد قليل."
            ) from None
        raise
    _, _, duration = engine.probe_media(output)
    if duration and duration > SETTINGS.max_duration_seconds:
        raise UserError(
            f"مدة الفيديو أطول من الحد المسموح "
            f"({SETTINGS.max_duration_seconds // 60} دقيقة)."
        )
    return output, clean_filename(
        resolved.stem, output.suffix.lstrip(".") or "mp4"), ""


def _fallback_ytdlp(
    job: Job, url: str, deadline: float, error_message: str, stem: str,
) -> tuple[Path, str, str]:
    """محاولة yt-dlp على الرابط الأصلي بعد فشل أصلي غير حاسم.

    عند فشلها أيضاً تُعرض رسالة المنصة الصريحة (تسمي السبب الحقيقي
    من المسار الأصلي) لا خطأ yt-dlp الخام.
    """
    assert job.dir_path is not None
    _set_progress(job, 2, "عم جرّب طريقة تانية…")
    for child in job.dir_path.iterdir():
        if child.is_file():
            child.unlink(missing_ok=True)
    try:
        output, title = engine.ytdlp_download(
            url, job.quality, job.dir_path,
            lambda p, m: _set_progress(job, p, m),
            job.cancel_event.is_set, deadline,
        )
    except (CanceledError, DefinitiveError):
        raise
    except UserError:
        raise UserError(error_message) from None
    return output, clean_filename(
        title or stem, output.suffix.lstrip(".") or "mp4"), ""


_BLOCKED_MESSAGES = {
    "imdb": (
        "آي إم دي بي يمنع التحميل من خادم الويب حالياً (حماية ضد "
        "الروبوتات)، فما قدرنا ننزّل هالمقطع من الويب. جرّبه بتطبيق "
        "«نزّلها» على هاتفك، أو رابطاً من منصة أخرى."
    ),
    "pexels": (
        "بيكسلز يحجب خوادم التحميل حالياً (حماية ضد الروبوتات)، فما "
        "قدرنا ننزّل هالمحتوى من الويب. نزّله مباشرة من موقع بيكسلز "
        "على هاتفك، أو جرّب تطبيق «نزّلها»."
    ),
    "unsplash": (
        "أنسبلاش يحجب خوادم التحميل حالياً (حماية ضد الروبوتات)، فما "
        "قدرنا ننزّل هالصورة من الويب. نزّلها مباشرة من موقع أنسبلاش "
        "على هاتفك، أو جرّب تطبيق «نزّلها»."
    ),
    "veoh": (
        "فيوه ما عاد يعرض فيديوهات عامة قابلة للتحميل (صفحاته "
        "مدفوعة/غير موجودة)، فلا يمكن تحميل هالرابط. جرّب رابط "
        "فيديو عاماً من منصة أخرى."
    ),
}


def _platform_definitive(url: str) -> str | None:
    """رسالة حاسمة سريعة لأشكال روابط معروفة غير قابلة للتحميل، أو None."""
    blocked = parsers.blocked_platform(url)
    if blocked:
        return _BLOCKED_MESSAGES[blocked]
    if parsers.is_bilibili_host(_hostname(url)):
        return native.bilibili_definitive(url)
    if parsers.is_tumblr_host(_hostname(url)) and not parsers.is_tumblr_url(url):
        return (
            "روابط تمبلر المدعومة هي منشورات الفيديو العامة "
            "(مثل tumblr.com/<blog>/<id>)، لا الحسابات أو الخلاصات."
        )
    ted = parsers.ted_kind(url)
    if ted in ("series", "playlist"):
        return (
            "هذا رابط سلسلة/قائمة TED؛ «نزّلها» تنزّل محاضرة واحدة كل "
            "مرة. الصق رابط المحاضرة نفسها (ted.com/talks/…)."
        )
    if ted == "other":
        return (
            "روابط TED المدعومة هي المحاضرات العامة "
            "(مثل ted.com/talks/…)، لا الصفحات العامة."
        )
    linkedin = parsers.linkedin_kind(url)
    if linkedin == "learning":
        return (
            "دورات لينكدإن التعليمية مدفوعة/بتسجيل دخول، فلا يمكن "
            "تحميلها مباشرة. الصق رابط منشور فيديو عام على لينكدإن."
        )
    if linkedin in ("event", "other"):
        return (
            "روابط لينكدإن المدعومة هي منشورات الفيديو العامة فقط، "
            "لا الحسابات أو الشركات أو الفعاليات. إن كان المنشور "
            "خاصاً أو يحتاج تسجيل دخول فلن يعمل أيضاً."
        )
    if parsers.is_9gag_host(_hostname(url)) and not parsers.is_9gag_url(url):
        return (
            "روابط 9GAG المدعومة هي روابط المنشورات "
            "(مثل 9gag.com/gag/…)، لا الحسابات أو الأقسام."
        )
    return None


def _run_job(job: Job) -> None:
    if job.cancel_event.is_set():
        _finish(job, "canceled", "تم إلغاء التحميل.")
        if job.dir_path:
            shutil.rmtree(job.dir_path, ignore_errors=True)
        return
    job.status = "running"
    job.message = "جارٍ جلب معلومات الفيديو…"
    deadline = time.monotonic() + SETTINGS.job_timeout_seconds
    url, quality = job.url, job.quality
    try:
        assert job.dir_path is not None
        job.dir_path.mkdir(parents=True, exist_ok=True)
        note = ""
        definitive = _platform_definitive(url)
        if definitive:
            raise DefinitiveError(definitive)
        if parsers.is_bilibili_url(url):
            try:
                resolved = native.resolve_bilibili(
                    url, quality, job.cancel_event.is_set)
                output, filename, note = _native_download(
                    job, resolved, deadline)
            except (CanceledError, DefinitiveError):
                raise
            except UserError as exc:
                # فشل واجهة غير حاسم: yt-dlp احتياطاً (قد ينجح من شبكة
                # أخرى)، وإلا رسالة بيليبيلي الصريحة نفسها دون تعليق.
                canonical = parsers.bilibili_canonical_url(url) or url
                output, filename, note = _fallback_ytdlp(
                    job, canonical, deadline, exc.message,
                    "Bilibili-video",
                )
        elif parsers.is_tumblr_url(url):
            try:
                resolved = native.resolve_tumblr(url, job.cancel_event.is_set)
                output, filename, note = _native_download(
                    job, resolved, deadline)
            except (CanceledError, DefinitiveError):
                raise
            except UserError as exc:
                output, filename, note = _fallback_ytdlp(
                    job, url, deadline, exc.message, "Tumblr-video",
                )
        elif parsers.is_threads_url(url):
            resolved = native.resolve_threads(url, quality, job.cancel_event.is_set)
            output, filename, note = _native_download(job, resolved, deadline)
        elif parsers.is_instagram_url(url):
            try:
                resolved = native.resolve_instagram(url, quality, job.cancel_event.is_set)
            except native.InstagramBlocked:
                resolved = None
            except DefinitiveError:
                # يشمل الستوري/الهايلايت المقفل بتسجيل الدخول: رسالة
                # صريحة، ولا محاولة yt-dlp بعده أبداً
                raise
            except UserError:
                if not parsers.instagram_is_video_kind(parsers.instagram_kind(url)):
                    # /p/ والستوري/الهايلايت: لا yt-dlp احتياطاً
                    raise
                resolved = None  # ريلز رفضه الزاحف: جرّب yt-dlp قبل إعلان الحجب
            if resolved is not None:
                output, filename, note = _resolved_download(job, resolved, deadline)
            else:
                _set_progress(job, 2, "عم جرّب طريقة تانية…")
                try:
                    output, title = engine.ytdlp_download(
                        url, quality, job.dir_path,
                        lambda p, m: _set_progress(job, p, m),
                        job.cancel_event.is_set, deadline,
                    )
                except (CanceledError, DefinitiveError):
                    raise
                except UserError:
                    what = "هالريلز" if parsers.instagram_kind(url) == "reel" else "هالفيديو"
                    raise UserError(
                        f"إنستغرام حاجب {what} عن التحميل المباشر حالياً؛ بعض "
                        "الريلز والفيديوهات تحتاج تسجيل دخول أو إعدادات صاحبها "
                        "تمنع التحميل. جرّب رابطاً آخر."
                    ) from None
                filename = clean_filename(
                    title or f"Instagram-{parsers.instagram_code(url) or 'video'}",
                    output.suffix.lstrip(".") or "mp4",
                )
        elif parsers.is_snapchat_url(url):
            if parsers.snapchat_is_account_url(url):
                raise DefinitiveError(
                    "هذا رابط حساب سناب شات للإضافة أو المتابعة، وليس رابط "
                    "فيديو. الصق رابط فيديو Spotlight عام."
                )
            if not parsers.snapchat_is_video_url(url):
                raise DefinitiveError(
                    "روابط سناب شات المدعومة هي فيديوهات Spotlight العامة "
                    "فقط. الستوري أو المحتوى الخاص/المنتهي لا يمكن تحميله."
                )
            try:
                resolved = native.resolve_snapchat(url, job.cancel_event.is_set)
            except DefinitiveError:
                raise
            except UserError:
                resolved = None  # فشل جلب غير حاسم: جرّب yt-dlp
            if resolved is not None:
                try:
                    output, filename, note = _native_download(job, resolved, deadline)
                except (CanceledError, DefinitiveError):
                    raise
                except UserError:
                    # فشل تنزيل مباشر غير حاسم (CDN/شبكة): جرّب yt-dlp
                    resolved = None
                    for child in job.dir_path.iterdir():
                        if child.is_file():
                            child.unlink(missing_ok=True)
            if resolved is None:
                _set_progress(job, 2, "عم جرّب طريقة تانية…")
                try:
                    output, title = engine.ytdlp_download(
                        url, quality, job.dir_path,
                        lambda p, m: _set_progress(job, p, m),
                        job.cancel_event.is_set, deadline,
                    )
                except (CanceledError, DefinitiveError):
                    raise
                except UserError:
                    raise UserError(
                        "تعذر تحميل فيديو سناب شات هذا؛ قد يكون خاصاً أو "
                        "منتهياً أو بلا نسخة عامة. جرّب رابط Spotlight عام آخر."
                    ) from None
                output, note = _process_watermark(
                    job, "سناب شات", output, deadline,
                    parsers.snapchat_username(url))
                filename = clean_filename(
                    title or "Snapchat-video", output.suffix.lstrip(".") or "mp4"
                )
        elif parsers.is_likee_url(url):
            try:
                resolved = native.resolve_likee(url, job.cancel_event.is_set)
            except DefinitiveError:
                raise
            except UserError:
                resolved = None  # فشل غير حاسم: جرّب yt-dlp
            if resolved is not None:
                try:
                    output, filename, note = _native_download(job, resolved, deadline)
                except (CanceledError, DefinitiveError):
                    raise
                except UserError:
                    # فشل تنزيل مباشر غير حاسم (CDN/شبكة): جرّب yt-dlp،
                    # بعد تنظيف أي ملف جزئي حتى لا يختلط بناتجها
                    resolved = None
                    for child in job.dir_path.iterdir():
                        if child.is_file():
                            child.unlink(missing_ok=True)
            if resolved is None:
                _set_progress(job, 2, "عم جرّب طريقة تانية…")
                try:
                    output, title = engine.ytdlp_download(
                        url, quality, job.dir_path,
                        lambda p, m: _set_progress(job, p, m),
                        job.cancel_event.is_set, deadline,
                    )
                except (CanceledError, DefinitiveError):
                    raise
                except UserError:
                    raise UserError(
                        "ما لقيت فيديو عام في رابط لايكي هذا. قد يكون "
                        "خاصاً أو محذوفاً أو يحتاج تسجيل دخول، فلا يمكن "
                        "تحميله مباشرة؛ جرّب رابط فيديو عام آخر."
                    ) from None
                output, note = _process_watermark(
                    job, "لايكي", output, deadline,
                    parsers.likee_username(url))
                filename = clean_filename(
                    title or f"Likee-{parsers.likee_video_id(url) or 'video'}",
                    output.suffix.lstrip(".") or "mp4",
                )
        elif parsers.is_pinterest_url(url):
            try:
                resolved = native.resolve_pinterest(
                    url, quality, job.cancel_event.is_set)
                output, filename, note = _resolved_download(
                    job, resolved, deadline)
            except (CanceledError, DefinitiveError):
                raise
            except UserError as exc:
                # فشل أصلي غير حاسم: محرك yt-dlp احتياطاً، وإلا رسالة
                # بينترست الصريحة نفسها
                pin_id = parsers.pinterest_pin_id(url)
                output, filename, note = _fallback_ytdlp(
                    job, url, deadline, exc.message,
                    f"Pinterest-{pin_id or 'pin'}",
                )
        elif parsers.is_pinterest_host(_hostname(url)):
            raise DefinitiveError(
                "هذا رابط لوحة أو حساب بينترست، لا دبوس محدد. افتح "
                "الدبوس نفسه والصق رابطه (مثل pinterest.com/pin/…)."
            )
        elif parsers.is_reddit_url(url):
            try:
                resolved = native.resolve_reddit(
                    url, quality, job.cancel_event.is_set)
                output, filename, note = _resolved_download(
                    job, resolved, deadline)
            except (CanceledError, DefinitiveError):
                raise
            except UserError as exc:
                post_id = parsers.reddit_post_id(url)
                output, filename, note = _fallback_ytdlp(
                    job, url, deadline, exc.message,
                    f"Reddit-{post_id or 'post'}",
                )
        elif parsers.is_reddit_host(_hostname(url)):
            raise DefinitiveError(
                "روابط ريديت المدعومة هي روابط المنشورات العامة "
                "(مثل reddit.com/r/…/comments/…)، لا الحسابات أو "
                "المجتمعات."
            )
        elif parsers.is_kwai_url(url):
            try:
                resolved = native.resolve_kwai(url, job.cancel_event.is_set)
                output, filename, note = _native_download(job, resolved, deadline)
            except (CanceledError, DefinitiveError):
                raise
            except UserError as exc:
                # فشل جلب/تنزيل غير حاسم: yt-dlp بلا مستخرج كواي، لكن
                # مستخرجه العام قد يلتقط MP4 الصفحة؛ وإلا رسالة كواي
                # الصريحة نفسها.
                output, filename, note = _fallback_ytdlp(
                    job, url, deadline, exc.message,
                    f"Kwai-{parsers.kwai_video_id(url) or 'video'}",
                )
        elif parsers.is_kwai_host(_hostname(url)):
            raise DefinitiveError(
                "روابط كواي المدعومة هي روابط الفيديو العامة "
                "(مثل kwai.com/@user/video/…)، لا الحسابات أو الخلاصات "
                "أو البث المباشر."
            )
        elif parsers.is_vimeo_url(url):
            try:
                resolved = native.resolve_vimeo(
                    url, quality, job.cancel_event.is_set)
                if resolved.hls_url:
                    output, filename, note = _hls_download(
                        job, resolved, deadline)
                else:
                    output, filename, note = _native_download(
                        job, resolved, deadline)
            except (CanceledError, DefinitiveError):
                raise
            except UserError as exc:
                output, filename, note = _fallback_ytdlp(
                    job, url, deadline, exc.message,
                    f"Vimeo-{parsers.vimeo_video_id(url) or 'video'}",
                )
        elif parsers.is_vimeo_host(_hostname(url)):
            raise DefinitiveError(
                "روابط فيميو المدعومة هي روابط الفيديو العامة "
                "(مثل vimeo.com/123456789)، لا صفحات الحسابات أو القنوات."
            )
        elif parsers.is_dailymotion_playlist_url(url):
            raise DefinitiveError(
                "هذا رابط قائمة تشغيل ديلي موشن؛ «نزّلها» تنزّل فيديو "
                "واحداً كل مرة. الصق رابط الفيديو نفسه داخل القائمة."
            )
        elif parsers.is_dailymotion_url(url):
            try:
                resolved = native.resolve_dailymotion(
                    url, job.cancel_event.is_set)
                output, filename, note = _hls_download(job, resolved, deadline)
            except (CanceledError, DefinitiveError):
                raise
            except UserError as exc:
                output, filename, note = _fallback_ytdlp(
                    job, url, deadline, exc.message,
                    f"Dailymotion-{parsers.dailymotion_video_id(url) or 'video'}",
                )
        elif parsers.is_dailymotion_host(_hostname(url)):
            raise DefinitiveError(
                "روابط ديلي موشن المدعومة هي روابط الفيديو العامة "
                "(مثل dailymotion.com/video/… أو dai.ly/…)، لا صفحات "
                "الحسابات أو القنوات."
            )
        elif parsers.is_likee_page_host(_hostname(url)):
            raise DefinitiveError(
                "روابط لايكي المدعومة هي روابط الفيديو العامة "
                "(مثل l.likee.video/v/…)، لا صفحات الحسابات."
            )
        elif parsers.is_instagram_host(_hostname(url)):
            raise DefinitiveError(
                "روابط إنستغرام المدعومة هي الريلز ومنشورات الفيديو "
                "والصور والألبومات العامة، لا صفحات الحسابات. "
                "والستوري والهايلايت ما بينعرضوا إلا بتسجيل دخول، "
                "فما منقدر ننزّلهم مباشرة."
            )
        elif parsers.is_threads_host(_hostname(url)):
            raise DefinitiveError(
                "روابط ثريدز المدعومة هي منشورات الفيديو العامة؛ الصق رابط منشور محدد."
            )
        else:
            output, title = engine.ytdlp_download(
                url, quality, job.dir_path,
                lambda p, m: _set_progress(job, p, m),
                job.cancel_event.is_set, deadline,
            )
            filename = clean_filename(
                title or f"{engine.platform_label(url)}-video",
                output.suffix.lstrip(".") or "mp4",
            )

        if job.cancel_event.is_set():
            raise CanceledError()
        if not output.is_file() or output.stat().st_size == 0:
            raise UserError("انتهى التحميل دون ملف ناتج، حاول مرة أخرى.")
        if output.stat().st_size > SETTINGS.max_file_bytes:
            raise UserError(
                f"حجم الملف أكبر من الحد المسموح "
                f"({SETTINGS.max_file_bytes // (1024*1024)}MB)، جرّب جودة أدنى."
            )
        # إبقاء الملف النهائي وحده في مجلد المهمة
        for child in job.dir_path.iterdir():
            if child != output and child.is_file():
                child.unlink(missing_ok=True)
        job.file_path = output
        job.filename = filename
        job.size = output.stat().st_size
        job.progress = 100.0
        _finish(job, "done", note or "تم التحميل، الملف جاهز للتنزيل.")
        log.info("job %s done", job.id[:8])
    except CanceledError:
        if job.dir_path:
            shutil.rmtree(job.dir_path, ignore_errors=True)
        _finish(job, "canceled", "تم إلغاء التحميل.")
    except UserError as exc:
        if job.dir_path:
            shutil.rmtree(job.dir_path, ignore_errors=True)
        _finish(job, "error", exc.message, error=exc.message)
    except Exception as exc:  # noqa: BLE001 - لا تسريب تفاصيل أو روابط للمستخدم
        log.warning("job %s failed: %s %s", job.id[:8], type(exc).__name__,
                    strip_urls(str(exc))[:200])
        if job.dir_path:
            shutil.rmtree(job.dir_path, ignore_errors=True)
        msg = "صار خطأ غير متوقع أثناء التحميل، حاول مرة أخرى بعد قليل."
        _finish(job, "error", msg, error=msg)


def _hostname(url: str) -> str | None:
    from urllib.parse import urlparse

    return urlparse(url).hostname


# --------------------------------------------------------------------- API

class PreviewRequest(BaseModel):
    url: str


class JobRequest(BaseModel):
    url: str
    quality: Literal["best", "1080", "720", "360", "mp3"] = "best"


@app.get("/healthz")
async def healthz():
    return {"ok": True}


def _preview_sync(url: str) -> dict:
    # الحاسم قبل فحص DNS: مضيف ميت (Veoh) لا يحوّل الرسالة الصريحة
    # إلى «تعذر التأكد أن المضيف عام»؛ لا جلب يحدث هنا أصلاً.
    definitive = _platform_definitive((url or "").strip())
    if definitive:
        raise DefinitiveError(definitive)
    url = validate_public_url(url)
    if parsers.is_bilibili_url(url) or parsers.is_tumblr_url(url):
        try:
            return native.native_preview(url)
        except DefinitiveError:
            raise
        except UserError:
            # فشل أصلي غير حاسم: معاينة yt-dlp احتياطاً قبل إعلان الفشل
            canonical = parsers.bilibili_canonical_url(url) or url
            return engine.ytdlp_preview(canonical)
    if parsers.is_snapchat_url(url):
        if parsers.snapchat_is_account_url(url):
            raise DefinitiveError(
                "هذا رابط حساب سناب شات للإضافة أو المتابعة، وليس رابط فيديو. "
                "الصق رابط فيديو Spotlight عام."
            )
        if not parsers.snapchat_is_video_url(url):
            raise DefinitiveError(
                "روابط سناب شات المدعومة هي فيديوهات Spotlight العامة فقط."
            )
        return native.native_preview(url)
    if parsers.is_threads_url(url) or parsers.is_instagram_url(url):
        return native.native_preview(url)
    if parsers.is_likee_url(url):
        return native.native_preview(url)
    if parsers.is_kwai_url(url) or parsers.is_vimeo_url(url) \
            or parsers.is_dailymotion_url(url):
        return native.native_preview(url)
    if parsers.is_pinterest_url(url) or parsers.is_reddit_url(url):
        return native.native_preview(url)
    if parsers.is_pinterest_host(_hostname(url)):
        raise DefinitiveError(
            "هذا رابط لوحة أو حساب بينترست، لا دبوس محدد. الصق رابط "
            "الدبوس نفسه."
        )
    if parsers.is_reddit_host(_hostname(url)):
        raise DefinitiveError(
            "روابط ريديت المدعومة هي روابط المنشورات العامة."
        )
    if parsers.is_kwai_host(_hostname(url)):
        raise DefinitiveError(
            "روابط كواي المدعومة هي روابط الفيديو العامة، لا الحسابات "
            "أو الخلاصات أو البث المباشر."
        )
    if parsers.is_vimeo_host(_hostname(url)):
        raise DefinitiveError(
            "روابط فيميو المدعومة هي روابط الفيديو العامة."
        )
    if parsers.is_dailymotion_playlist_url(url):
        raise DefinitiveError(
            "هذا رابط قائمة تشغيل ديلي موشن؛ الصق رابط فيديو واحد."
        )
    if parsers.is_dailymotion_host(_hostname(url)):
        raise DefinitiveError(
            "روابط ديلي موشن المدعومة هي روابط الفيديو العامة."
        )
    if parsers.is_likee_page_host(_hostname(url)):
        raise DefinitiveError(
            "روابط لايكي المدعومة هي روابط الفيديو العامة "
            "(مثل l.likee.video/v/…)، لا صفحات الحسابات."
        )
    if parsers.is_instagram_host(_hostname(url)):
        raise DefinitiveError(
            "روابط إنستغرام المدعومة هي الريلز ومنشورات الفيديو "
            "والصور والألبومات العامة. والستوري والهايلايت ما "
            "بينعرضوا إلا بتسجيل دخول، فما منقدر ننزّلهم مباشرة."
        )
    if parsers.is_threads_host(_hostname(url)):
        raise DefinitiveError("روابط ثريدز المدعومة هي منشورات الفيديو العامة.")
    return engine.ytdlp_preview(url)


@app.post("/api/preview")
async def preview(body: PreviewRequest, request: Request):
    preview_limiter.check(client_ip(request, SETTINGS.trust_proxy))
    return await run_in_threadpool(_preview_sync, body.url)


@app.post("/api/jobs")
async def create_job(body: JobRequest, request: Request):
    job_limiter.check(client_ip(request, SETTINGS.trust_proxy))
    definitive = _platform_definitive((body.url or "").strip())
    if definitive:
        raise DefinitiveError(definitive)
    url = await run_in_threadpool(validate_public_url, body.url)
    with _jobs_lock:
        queued = sum(1 for j in _jobs.values() if j.status == "queued")
        running = sum(1 for j in _jobs.values() if j.status == "running")
        if queued >= SETTINGS.max_queued_jobs or (
            running >= SETTINGS.max_concurrent_jobs
            and queued >= SETTINGS.max_queued_jobs
        ):
            raise UserError(
                "الخدمة مشغولة الآن وقائمة الانتظار ممتلئة، جرّب بعد دقيقة.",
                status_code=503,
            )
        job_id = uuid.uuid4().hex
        job = Job(
            id=job_id, url=url, quality=body.quality,
            dir_path=SETTINGS.tmp_dir / job_id,
        )
        _jobs[job_id] = job
    executor.submit(_run_job, job)
    return {"id": job_id}


@app.get("/api/jobs/{job_id}")
async def job_status(job_id: str):
    job = _get_job(job_id)
    if job is None:
        raise UserError("المهمة غير موجودة أو انتهت صلاحيتها.", status_code=404)
    return {
        "status": job.status,
        "progress": round(job.progress),
        "message": job.message,
        "filename": job.filename,
        "size": job.size,
        "kind": job.kind,
        "count": job.count,
        "error": job.error,
    }


@app.post("/api/jobs/{job_id}/cancel")
async def cancel_job(job_id: str):
    job = _get_job(job_id)
    if job is None:
        raise UserError("المهمة غير موجودة أو انتهت صلاحيتها.", status_code=404)
    if job.status in ("queued", "running"):
        job.cancel_event.set()
        if job.status == "queued":
            _finish(job, "canceled", "تم إلغاء التحميل.")
    return {"ok": True}


@app.get("/api/jobs/{job_id}/file")
async def job_file(job_id: str):
    job = _get_job(job_id)
    if job is None:
        raise UserError("المهمة غير موجودة أو انتهت صلاحيتها.", status_code=404)
    if job.status != "done" or job.file_path is None or not job.file_path.is_file():
        raise UserError("الملف غير جاهز بعد أو انتهت صلاحيته.", status_code=409)
    media_type = mimetypes.guess_type(job.filename or "")[0] or "application/octet-stream"
    # بعد التسليم يُحذف الملف والمهمة نهائياً
    return FileResponse(
        job.file_path,
        media_type=media_type,
        filename=job.filename or "nazzilha-video.mp4",
        background=BackgroundTask(_delete_job, job_id),
    )


# ------------------------------------------------------------------- static

@app.get("/")
async def index():
    index_file = STATIC_DIR / "index.html"
    if index_file.is_file():
        return FileResponse(index_file, media_type="text/html; charset=utf-8")
    return JSONResponse(
        {"error": "الواجهة غير جاهزة بعد."}, status_code=503
    )


@app.get("/{path:path}")
async def static_files(path: str):
    if path.startswith("api/") or path == "healthz":
        return JSONResponse({"error": "غير موجود."}, status_code=404)
    candidate = (STATIC_DIR / path).resolve()
    if STATIC_DIR.resolve() not in candidate.parents and candidate != STATIC_DIR.resolve():
        return JSONResponse({"error": "غير موجود."}, status_code=404)
    if candidate.is_file():
        return FileResponse(candidate)
    return JSONResponse({"error": "غير موجود."}, status_code=404)
