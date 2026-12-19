"""محرك التحميل العام (yt-dlp) وأدوات ffmpeg: دمج MP4، MP3، تمويه سناب، فحص ملف."""
from __future__ import annotations

import logging
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from .config import SETTINGS
from .security import CanceledError, UserError, strip_urls

log = logging.getLogger("nazzilha.engine")

ProgressFn = Callable[[float, str], None]
CancelFn = Callable[[], bool]

GOOGLEBOT_UA = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
FACEBOOK_UA = "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)"
BROWSER_UA = (
    "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36"
)

QUALITY_TIERS = {"best": 0, "1080": 1080, "720": 720, "360": 360, "mp3": 0}

_PLATFORM_BY_HOST = [
    (("youtube.com", "youtu.be", "youtube-nocookie.com"), "يوتيوب"),
    (("tiktok.com",), "تيك توك"),
    (("facebook.com", "fb.watch", "fb.com"), "فيسبوك"),
    (("twitter.com", "x.com"), "إكس"),
    (("instagram.com",), "إنستغرام"),
    (("threads.com", "threads.net"), "ثريدز"),
    (("snapchat.com",), "سناب شات"),
    (("likee.video", "likee.onelink.me"), "لايكي"),
    (("vimeo.com",), "فيميو"),
    (("dailymotion.com", "dai.ly"), "ديلي موشن"),
    (("twitch.tv",), "تويتش"),
    (("reddit.com", "redd.it"), "ريديت"),
    (("pinterest.com", "pin.it"), "بينترست"),
    (("soundcloud.com",), "ساوند كلاود"),
]


def platform_label(url: str, extractor: str | None = None) -> str:
    host = (urlparse(url).hostname or "").lower()
    for suffixes, label in _PLATFORM_BY_HOST:
        if any(host == s or host.endswith("." + s) for s in suffixes):
            return label
    if extractor and extractor.lower() not in ("generic", "html5"):
        return extractor
    return host or "رابط فيديو"


# ------------------------------------------------------------------ ffmpeg

_ffmpeg_cache: str | None = None


def ffmpeg_exe() -> str | None:
    """FFMPEG_PATH إن ضُبط، ثم ffmpeg النظام، ثم الثنائي المضمّن imageio-ffmpeg.

    على Render المجاني لا ffmpeg نظامي مضمون، فـimageio-ffmpeg (مثبّت في
    requirements) يوفّر ثنائياً ثابتاً فيه libx264 وlibmp3lame وboxblur —
    تُحقق منه محلياً. محلياً يُفضَّل ffmpeg النظام إن وُجد.
    """
    global _ffmpeg_cache
    if _ffmpeg_cache is not None:
        return _ffmpeg_cache or None
    found = ""
    if SETTINGS.ffmpeg_path and Path(SETTINGS.ffmpeg_path).is_file():
        found = SETTINGS.ffmpeg_path
    else:
        found = shutil.which("ffmpeg") or ""
    if not found:
        try:
            import imageio_ffmpeg

            candidate = imageio_ffmpeg.get_ffmpeg_exe()
            if candidate and Path(candidate).is_file():
                found = candidate
        except Exception:  # noqa: BLE001 - غياب ffmpeg يُعالج برسالة عربية لاحقاً
            found = ""
    _ffmpeg_cache = found
    return found or None


def _run_ffmpeg(args: list[str], is_canceled: CancelFn, deadline: float) -> None:
    exe = ffmpeg_exe()
    if not exe:
        raise UserError("أداة معالجة الفيديو غير متاحة على الخادم حالياً.")
    proc = subprocess.Popen(
        [exe, "-hide_banner", "-nostdin", "-y", *args],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        while True:
            try:
                _, stderr = proc.communicate(timeout=1.0)
                break
            except subprocess.TimeoutExpired:
                if is_canceled():
                    proc.kill()
                    proc.wait()
                    raise CanceledError()
                if time.monotonic() > deadline:
                    proc.kill()
                    proc.wait()
                    raise UserError("تجاوزت المهمة مهلتها القصوى فأُوقفت.")
    finally:
        if proc.poll() is None:
            proc.kill()
    if proc.returncode != 0:
        tail = strip_urls((stderr or "").strip().splitlines()[-1] if stderr else "")
        log.warning("ffmpeg failed rc=%s tail=%s", proc.returncode, tail[:200])
        raise UserError("فشلت معالجة الفيديو على الخادم.")


def probe_media(path: Path) -> tuple[int, int, float | None]:
    """(العرض، الارتفاع، المدة بالثواني) من ترويسة ffmpeg -i؛ أصفار عند التعذر."""
    exe = ffmpeg_exe()
    if not exe:
        return 0, 0, None
    try:
        proc = subprocess.run(
            [exe, "-hide_banner", "-i", str(path)],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 0, 0, None
    text = proc.stderr or ""
    width = height = 0
    duration: float | None = None
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if m:
        duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    for line in text.splitlines():
        if "Video:" in line:
            dims = re.search(r"\b(\d{2,5})x(\d{2,5})\b", line)
            if dims:
                width, height = int(dims.group(1)), int(dims.group(2))
            rot = re.search(r"rotation of (-?\d+) degrees", text)
            if rot and abs(int(rot.group(1))) in (90, 270):
                width, height = height, width
            break
    return width, height, duration


def extract_mp3(source: Path, dest: Path, is_canceled: CancelFn, deadline: float) -> Path:
    _run_ffmpeg(
        ["-i", str(source), "-vn", "-c:a", "libmp3lame", "-b:a", "192k", str(dest)],
        is_canceled, deadline,
    )
    if not dest.is_file() or dest.stat().st_size == 0:
        raise UserError("تعذر استخراج الصوت من هذا الفيديو.")
    return dest


def _even(value: float) -> int:
    n = int(value)
    return n if n % 2 == 0 else n - 1


def blur_snapchat_watermark(
    source: Path, dest: Path, is_canceled: CancelFn, deadline: float,
    target_tier: int = 0,
) -> Path:
    """تمويه علامة سناب في الموضعين اللذين تتنقل بينهما (كما في الأندرويد):
    أعلى اليسار x0 y3% w36% h17%، وأسفل اليمين x60% y80% w40% h20%،
    boxblur نصف قطره clamp(min(w,h)/30, 8, 24) بثلاث تمريرات.
    الصوت copy أولاً ثم AAC احتياطاً. يرفع UserError عند الفشل فيُسلَّم الأصلي.
    """
    width, height, _ = probe_media(source)
    if width < 64 or height < 64:
        raise UserError("تعذر قراءة أبعاد فيديو سناب لتمويه العلامة.")
    tl_x, tl_y = 0, _even(height * 0.03)
    tl_w = min(_even(width * 0.36), _even(width))
    tl_h = min(_even(height * 0.17), _even(height - tl_y))
    br_x, br_y = _even(width * 0.60), _even(height * 0.80)
    br_w, br_h = _even(width - br_x), _even(height - br_y)
    radius = max(8, min(24, min(width, height) // 30))
    chroma = max(4, radius // 2)
    blur = f"boxblur={radius}:3:{chroma}:3"
    filt = (
        f"[0:v]split=3[base][a][b];"
        f"[a]crop={tl_w}:{tl_h}:{tl_x}:{tl_y},{blur}[tl];"
        f"[b]crop={br_w}:{br_h}:{br_x}:{br_y},{blur}[br];"
        f"[base][tl]overlay={tl_x}:{tl_y}[tmp];"
        f"[tmp][br]overlay={br_x}:{br_y}"
    )
    # تصغير اختياري إن طلب المستخدم درجة أدنى من أبعاد النسخة الوحيدة
    if target_tier and min(width, height) > target_tier:
        if width <= height:
            filt += f",scale={_even(target_tier)}:-2"
        else:
            filt += f",scale=-2:{_even(target_tier)}"
    filt += "[v]"

    last_error: Exception | None = None
    for audio_args in (["-c:a", "copy"], ["-c:a", "aac", "-b:a", "160k"]):
        if is_canceled():
            raise CanceledError()
        try:
            _run_ffmpeg(
                ["-i", str(source), "-filter_complex", filt,
                 "-map", "[v]", "-map", "0:a?",
                 "-c:v", "libx264", "-crf", "20", "-preset", "veryfast",
                 "-pix_fmt", "yuv420p", *audio_args,
                 "-movflags", "+faststart", str(dest)],
                is_canceled, deadline,
            )
            if dest.is_file() and dest.stat().st_size > 0:
                return dest
            raise UserError("لم تنتج معالجة التمويه ملفاً.")
        except (CanceledError, UserError) as exc:
            if isinstance(exc, CanceledError):
                raise
            last_error = exc
            dest.unlink(missing_ok=True)
    raise last_error or UserError("فشل تمويه علامة سناب.")


# ------------------------------------------------------------------ yt-dlp

def _format_selector(quality: str) -> tuple[str, list[str]]:
    """(format, format_sort). res:<درجة> يفضّل الضلع الأقصر الأقرب دون تجاوزها
    إن وُجد، فيعمل للعمودي والأفقي معاً."""
    if quality == "mp3":
        return "ba/b", []
    tier = QUALITY_TIERS.get(quality, 0)
    # vcodec:h264 لتوافق آيفون/سفاري (AV1/VP9 داخل MP4 لا يعملان عليه دائماً)
    sort = ["ext:mp4:m4a", "vcodec:h264"]
    if tier:
        sort = [f"res:{tier}", "ext:mp4:m4a", "vcodec:h264"]
    return "bv*+ba/b", sort


def _ydl_options(extra: dict | None = None) -> dict:
    opts: dict = {
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 20,
        "retries": 2,
        "fragment_retries": 2,
        "max_filesize": SETTINGS.max_file_bytes,
        "merge_output_format": "mp4",
        "http_headers": {"User-Agent": BROWSER_UA},
        # لا سجلات فيها روابط: yt-dlp صامت، وأخطاؤه تُترجم ولا تُعرض خاماً
        "logger": _SilentLogger(),
    }
    exe = ffmpeg_exe()
    if exe:
        opts["ffmpeg_location"] = exe
    if extra:
        opts.update(extra)
    return opts


class _SilentLogger:
    def debug(self, msg):  # noqa: D102
        pass

    def info(self, msg):  # noqa: D102
        pass

    def warning(self, msg):  # noqa: D102
        pass

    def error(self, msg):  # noqa: D102
        pass


def map_ytdlp_error(exc: Exception, platform: str) -> UserError:
    """ترجمة أخطاء yt-dlp إلى عربية تسمي السبب، دون أي رابط أو نص خام."""
    text = strip_urls(str(exc)).lower()
    if "private" in text:
        return UserError(f"هذا المحتوى على {platform} خاص، فلا يمكن تحميله.")
    if any(k in text for k in ("sign in", "login", "log in", "cookies",
                               "authentication", "not a bot")):
        return UserError(
            f"{platform} طلب تسجيل الدخول لهذا المحتوى، فلا يمكن تحميله مباشرة."
        )
    if any(k in text for k in ("age", "18 years", "confirm your age")):
        return UserError(f"هذا المحتوى على {platform} مقيد بالعمر، فلا يمكن تحميله.")
    if any(k in text for k in ("copyright", "blocked in your country",
                               "not available in your country", "geo")):
        return UserError(f"هذا المحتوى محجوب في بلد الخادم أو لأسباب حقوق، فلا يمكن تحميله.")
    if any(k in text for k in ("video unavailable", "not available", "removed",
                               "does not exist", "404", "gone")):
        return UserError(f"هذا المحتوى على {platform} غير متاح أو حُذف، تأكد من الرابط.")
    if "unsupported url" in text or "no suitable extractor" in text:
        return UserError("هذا الرابط غير مدعوم؛ جرّب رابط فيديو عام من منصة معروفة.")
    if "larger than max-filesize" in text or "max_filesize" in text:
        return UserError(
            f"حجم الفيديو أكبر من الحد المسموح ({SETTINGS.max_file_bytes // (1024*1024)}MB)، "
            "جرّب جودة أدنى."
        )
    if any(k in text for k in ("timed out", "timeout", "connection", "network",
                               "temporary failure", "eof occurred")):
        return UserError(f"تعذر الاتصال بـ{platform}، حاول مرة أخرى بعد قليل.")
    if "requested format is not available" in text:
        return UserError("الجودة المطلوبة غير متاحة لهذا الفيديو، جرّب «الأفضل».")
    log.warning("yt-dlp error (%s): %s", type(exc).__name__, strip_urls(str(exc))[:300])
    return UserError(f"تعذر تحميل هذا المحتوى من {platform}، تأكد أن الرابط عام وصحيح.")


def _approx_size(info: dict) -> int | None:
    total = 0
    for fmt in info.get("requested_formats") or []:
        size = fmt.get("filesize") or fmt.get("filesize_approx") or 0
        if size:
            total += int(size)
    if total:
        return total
    size = info.get("filesize") or info.get("filesize_approx")
    return int(size) if size else None


def ytdlp_preview(url: str) -> dict:
    """معاينة عبر extract_info دون تحميل؛ لا أرقام مخترعة (None عند الغياب)."""
    import yt_dlp

    fmt, sort = _format_selector("best")
    opts = _ydl_options({"format": fmt, "format_sort": sort, "skip_download": True})
    platform = platform_label(url)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # noqa: BLE001
        raise map_ytdlp_error(exc, platform) from None
    if not info:
        raise UserError(f"ما لقيت فيديو في هذا الرابط على {platform}.")
    if info.get("_type") == "playlist":
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            raise UserError("هذا رابط قائمة تشغيل بلا فيديو محدد؛ الصق رابط فيديو واحد.")
        info = entries[0]
    duration = info.get("duration")
    if duration and float(duration) > SETTINGS.max_duration_seconds:
        raise UserError(
            f"مدة الفيديو أطول من الحد المسموح "
            f"({SETTINGS.max_duration_seconds // 60} دقيقة)."
        )
    thumbnail = info.get("thumbnail")
    if thumbnail and not str(thumbnail).startswith("https://"):
        thumbnail = None
    return {
        "platform": platform_label(url, info.get("extractor_key")),
        "title": (info.get("title") or None),
        "thumbnail": thumbnail,
        "duration": float(duration) if duration else None,
        "approx_size": _approx_size(info),
    }


def ytdlp_download(
    url: str,
    quality: str,
    dest_dir: Path,
    on_progress: ProgressFn,
    is_canceled: CancelFn,
    deadline: float,
) -> tuple[Path, str | None]:
    """تحميل عبر yt-dlp بتقدم حقيقي وإلغاء فعلي؛ يعيد (الملف، العنوان)."""
    import yt_dlp

    platform = platform_label(url)
    fmt, sort = _format_selector(quality)
    downloaded_bytes = {"total": 0}
    hook_error: dict[str, Exception] = {}

    def hook(status: dict) -> None:
        if is_canceled():
            hook_error["exc"] = CanceledError()
            raise CanceledError()
        if time.monotonic() > deadline:
            hook_error["exc"] = UserError("تجاوزت المهمة مهلتها القصوى فأُوقفت.")
            raise hook_error["exc"]
        if status.get("status") == "downloading":
            done = status.get("downloaded_bytes") or 0
            total = status.get("total_bytes") or status.get("total_bytes_estimate") or 0
            downloaded_bytes["total"] = max(downloaded_bytes["total"], int(done))
            if downloaded_bytes["total"] > SETTINGS.max_file_bytes:
                hook_error["exc"] = UserError(
                    f"حجم الفيديو أكبر من الحد المسموح "
                    f"({SETTINGS.max_file_bytes // (1024*1024)}MB)، جرّب جودة أدنى."
                )
                raise hook_error["exc"]
            if total:
                percent = min(99.0, done * 100.0 / total)
                on_progress(percent, "جارٍ التحميل…")
        elif status.get("status") == "finished":
            on_progress(99.0, "جارٍ تجهيز الملف…")

    opts = _ydl_options({
        "format": fmt,
        "format_sort": sort,
        "outtmpl": str(dest_dir / "media.%(ext)s"),
        "progress_hooks": [hook],
        "postprocessors": (
            [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
              "preferredquality": "192"}]
            if quality == "mp3" else []
        ),
    })
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if not info:
                raise UserError(f"ما لقيت فيديو في هذا الرابط على {platform}.")
            if info.get("_type") == "playlist":
                entries = [e for e in (info.get("entries") or []) if e]
                if not entries:
                    raise UserError(
                        "هذا رابط قائمة تشغيل بلا فيديو محدد؛ الصق رابط فيديو واحد."
                    )
                info = entries[0]
            duration = info.get("duration")
            if duration and float(duration) > SETTINGS.max_duration_seconds:
                raise UserError(
                    f"مدة الفيديو أطول من الحد المسموح "
                    f"({SETTINGS.max_duration_seconds // 60} دقيقة)."
                )
            approx = _approx_size(info)
            if approx and approx > SETTINGS.max_file_bytes and quality == "best":
                # لا نرفض فوراً: التقدير قد يخطئ، وhook الحجم الفعلي هو الحارس
                on_progress(1.0, "جارٍ التحميل…")
            title = info.get("title")
            ydl.process_ie_result(info, download=True)
    except (CanceledError, UserError):
        raise
    except Exception as exc:  # noqa: BLE001
        if "exc" in hook_error:
            raise hook_error["exc"] from None
        if is_canceled():
            raise CanceledError() from None
        raise map_ytdlp_error(exc, platform) from None

    candidates = [
        p for p in dest_dir.iterdir()
        if p.is_file() and not p.name.endswith((".part", ".ytdl"))
    ]
    if not candidates:
        raise UserError("انتهى التحميل دون ملف ناتج، حاول مرة أخرى.")
    # أكبر ملف هو الناتج النهائي (بعد الدمج/التحويل)
    output = max(candidates, key=lambda p: p.stat().st_size)
    if output.stat().st_size == 0:
        raise UserError("الملف الناتج فارغ، حاول مرة أخرى.")
    if output.stat().st_size > SETTINGS.max_file_bytes:
        output.unlink(missing_ok=True)
        raise UserError(
            f"حجم الفيديو أكبر من الحد المسموح "
            f"({SETTINGS.max_file_bytes // (1024*1024)}MB)، جرّب جودة أدنى."
        )
    return output, title
