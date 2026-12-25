"""محرك التحميل العام (yt-dlp) وأدوات ffmpeg: دمج MP4، MP3، علامتا سناب ولايكي الموقوتتان، فحص ملف."""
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
from .security import CanceledError, DefinitiveError, UserError, strip_urls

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
    (("kwai.com", "kw.ai", "kwai-video.com"), "كواي"),
    (("vimeo.com",), "فيميو"),
    (("dailymotion.com", "dai.ly"), "ديلي موشن"),
    (("twitch.tv",), "تويتش"),
    (("reddit.com", "redd.it"), "ريديت"),
    (("pinterest.com", "pin.it"), "بينترست"),
    (("soundcloud.com",), "ساوند كلاود"),
    (("bilibili.com", "b23.tv"), "بيليبيلي"),
    (("tumblr.com",), "تمبلر"),
    (("ted.com",), "TED"),
    (("linkedin.com",), "لينكدإن"),
    (("9gag.com",), "9GAG"),
    (("imdb.com",), "آي إم دي بي"),
    (("pexels.com",), "بيكسلز"),
    (("unsplash.com",), "أنسبلاش"),
    (("veoh.com",), "فيوه"),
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


# ------------------------------------------------- علامات سناب ولايكي
#
# الحل الهجين الموقوت (مثبت على مقطعي وائل 2026-12-19):
# العلامة في موضع واحد بكل لحظة وتنتقل مرة واحدة حوالى منتصف المقطع
# (سناب 7.17s من 14.3s، لايكي 6.0s من 19.9s)، فلا داعي لتمويه الموضعين
# طوال الوقت كما كان (صناديق كبيرة حوالى 14% من الإطار). نكشف لحظة
# الانتقال بتحليل خفيف: إطارات رمادية مصغرة (عرض 270؛ عند 180 يذوب نص لايكي تحت العتبة) بمعدل عينات
# متكيف (حتى 10/ث للمقاطع القصيرة، بسقف 1200 عينة)، ونقيس نسبة
# البكسلات البيضاء (>=235) في شريط نص كل موضع. الانتقال قفزة حادة
# مستدامة من خط أساس منخفض: سناب 0 -> 7.1% في شريط النص الثاني،
# لايكي 0 -> 1.2-1.4%. العتبات أدناه بهامش واسع تحت القيم المقاسة
# وفوق ضجيج المشهد المعتاد، مع اشتراط: خط أساس منخفض قبل القفزة
# (وسيط آخر ثانيتين < 40% من العتبة)، واستدامة 0.8s، وبقاء النسبة
# فوق 70% من العتبة في 65% على الأقل من بقية المحتوى. مشهد أبيض
# ساطع في موضع العلامة منذ البداية لا يصنع قفزة، فيفشل الكشف بأمان
# ونرجع لاحتياطي منتصف المدة (موضع أول قبل المنتصف، ثانٍ بعده).
# الكشف متماثل الاتجاهين إن بدأت العلامة من الموضع الثاني.
#
# سناب: تمويه ضيق أخف (boxblur نصف قطره clamp(min(w,h)/45, 6, 14)
# بتمريرتين) على صندوقين صغيرين لكل موضع (الشبح + شريط النص) بدل
# صندوق واحد كبير، وموقوت بـenable. صندوق نص أعلى اليسار ممتد حتى
# 23% من الارتفاع (كان 21.5% فبقي طرف الشعار يطلّ من تحت حافته).
# حول لحظة الانتقال تداخل قصير يغطي الموضعين معاً (انظر
# _overlap_half) حتى لا تومض العلامة إن أخطأ الكشف بمقدار عينة،
# وخارج هذا التداخل موضع واحد فقط كل لحظة.
# لايكي: delogo ضيق موقوت بالتداخل القصير نفسه حول الانتقال
# (أثبتته التجربة شبه غير مرئي)، مع قص
# بطاقة النهاية عند كشفها بثقة فقط (انظر _detect_likee_end_card).
# عرض صندوق النص يكبر مع طول اسم المستخدم إن عُرف من الرابط، وإلا
# هامش افتراضي يغطي أسماء متوسطة؛ الأسماء الأطول من السقف قد يبقى
# طرفها ظاهراً (حدّ موثق). أي فشل يرفع UserError فيُسلَّم الأصلي.

_SNAP_REGIONS = ((0.005, 0.140, 0.365, 0.215), (0.635, 0.880, 0.995, 0.955))
_SNAP_WHITE_THR = 0.025
_LIKEE_REGIONS = ((0.0, 0.462, 0.30, 0.544), (0.70, 0.658, 1.0, 0.740))
_LIKEE_WHITE_THR = 0.0045

_WHITE_TABLE = bytes(1 if i >= 235 else 0 for i in range(256))
_DARK_TABLE = bytes(1 if i <= 30 else 0 for i in range(256))


def _region_white_ratio(frame: bytes, width: int, height: int,
                        box: tuple[float, float, float, float]) -> float:
    x0, y0 = int(box[0] * width), int(box[1] * height)
    x1, y1 = max(x0 + 1, int(box[2] * width)), max(y0 + 1, int(box[3] * height))
    joined = b"".join(frame[y * width + x0:y * width + x1] for y in range(y0, y1))
    return joined.translate(_WHITE_TABLE).count(1) / len(joined)


def _sample_metrics(
    source: Path, width: int, height: int, duration: float | None,
    regions: tuple, is_canceled: CancelFn, deadline: float,
) -> tuple[list[dict], float]:
    """عينات رمادية مصغرة ومقاييسها؛ ([], fps) عند تعذر التحليل.

    كل عينة: t، r1/r2 (بياض شريطي الموضعين)، mean، dark (نسبة <=30)،
    center_w/bottom_w (بياض الوسط والأسفل لبطاقة نهاية لايكي)،
    diff (متوسط الفرق المطلق عن العينة السابقة على بكسلات متباعدة).
    تُبث الإطارات ولا تُحفظ، فالذاكرة ثابتة مهما طال المقطع.
    """
    exe = ffmpeg_exe()
    if not exe or width < 64 or height < 64:
        return [], 0.0
    fps = 2.0
    if duration and duration > 0:
        fps = min(10.0, max(0.5, 1200.0 / duration))
    scale_w = 270
    scale_h = max(2, int(round(height * scale_w / width / 2)) * 2)
    frame_size = scale_w * scale_h
    proc = subprocess.Popen(
        [exe, "-hide_banner", "-nostdin", "-i", str(source),
         "-map", "0:v:0", "-vf", f"fps={fps:.3f},scale={scale_w}:{scale_h},format=gray",
         "-f", "rawvideo", "-"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    metrics: list[dict] = []
    prev_sub: bytes | None = None
    try:
        assert proc.stdout is not None
        while True:
            if is_canceled():
                proc.kill()
                raise CanceledError()
            if time.monotonic() > deadline:
                proc.kill()
                raise UserError("تجاوزت المهمة مهلتها القصوى فأُوقفت.")
            frame = proc.stdout.read(frame_size)
            if not frame or len(frame) < frame_size:
                break
            sub = frame[::13]
            diff = (
                sum(abs(a - b) for a, b in zip(sub, prev_sub)) / len(sub)
                if prev_sub is not None and len(prev_sub) == len(sub) else 0.0
            )
            prev_sub = sub
            metrics.append({
                "t": len(metrics) / fps,
                "r1": _region_white_ratio(frame, scale_w, scale_h, regions[0]),
                "r2": _region_white_ratio(frame, scale_w, scale_h, regions[1]),
                "mean": sum(frame) / frame_size,
                "dark": frame.translate(_DARK_TABLE).count(1) / frame_size,
                "center_w": _region_white_ratio(
                    frame, scale_w, scale_h, (0.30, 0.30, 0.70, 0.55)),
                "bottom_w": _region_white_ratio(
                    frame, scale_w, scale_h, (0.30, 0.88, 0.70, 0.98)),
                "diff": diff,
            })
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
    if len(metrics) < 8:
        return [], fps
    return metrics, fps


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    return ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2


def _detect_switch(
    metrics: list[dict], fps: float, threshold: float, content_end: float,
) -> tuple[float, int] | None:
    """(لحظة الانتقال، الموضع الأول 1|2) أو None عند عدم الثقة.

    قفزة في r2 تعني البدء من الموضع الأول والعكس. الشروط موثقة أعلى
    القسم؛ content_end يستبعد بطاقة نهاية لايكي من حساب الاستدامة.
    """
    if not metrics or fps <= 0:
        return None
    interval = 1.0 / fps
    best: tuple[float, int] | None = None
    for key, first_pos in (("r2", 1), ("r1", 2)):
        for i, sample in enumerate(metrics):
            t = sample["t"]
            if t < 0.4 or t > content_end - 0.4:
                continue
            if sample[key] < threshold:
                continue
            baseline = [s[key] for s in metrics[max(0, i - int(2 * fps)):i]]
            if len(baseline) < 3 or _median(baseline) >= threshold * 0.4:
                continue
            sustain = [s[key] for s in metrics[i:]
                       if s["t"] <= min(t + 0.8, content_end)]
            if len(sustain) < 3 and t + 0.8 <= content_end:
                continue
            if sustain and (
                sum(1 for v in sustain if v >= threshold * 0.7) / len(sustain) < 0.8
            ):
                continue
            rest = [s[key] for s in metrics[i:] if s["t"] <= content_end - 0.2]
            if rest and (
                sum(1 for v in rest if v >= threshold * 0.7) / len(rest) < 0.65
            ):
                continue
            candidate = (max(0.0, t - interval / 2), first_pos)
            if best is None or candidate[0] < best[0]:
                best = candidate
            break  # أول قفزة واثقة في هذا الاتجاه هي الانتقال
    return best


def _overlap_half(fps: float) -> float:
    """نصف نافذة التداخل حول لحظة الانتقال بالثواني.

    لحظة الانتقال المكشوفة تقدير بحدود عينة واحدة (candidate =
    t - interval/2)، فبلا تداخل قد تومض العلامة لحظة عند التبديل إن
    وقع الانتقال الفعلي قبل/بعد التقدير. النصف clamp(1.25/fps,
    0.35, 1.25): عند fps=10 (المقاطع القصيرة) 0.35s، ويكبر مع
    تباعد العينات في المقاطع الطويلة حتى 1.25s كحد أقصى. fps<=0
    (تعذر التحليل واحتياطي المنتصف) يأخذ الحد الأقصى احتياطاً.
    """
    if fps <= 0:
        return 1.25
    return min(1.25, max(0.35, 1.25 / fps))


def _enable_expr(pos: int, first_pos: int, switch: float, half: float,
                 content_end: float) -> str:
    """تعبير enable لصندوق موضع pos مع تداخل حول الانتقال.

    صناديق الموضع الأول تبقى حتى switch+half وصناديق الثاني تبدأ من
    switch-half، فالموضعان مغطيان معاً في [switch-half, switch+half]
    وخارجها موضع واحد فقط. الحدود مقصوصة إلى [0, content_end] فتبقى
    التعابير صالحة عند تبديل قريب من البداية/النهاية أو احتياطي
    المنتصف.
    """
    if pos == first_pos:
        return f"lt(t,{min(content_end, switch + half):.3f})"
    return f"gte(t,{max(0.0, switch - half):.3f})"


def _detect_likee_end_card(metrics: list[dict], duration: float) -> float | None:
    """لحظة قص بطاقة نهاية لايكي أو None؛ لا قص عند أي شك.

    البطاقة المثبتة: تلاشٍ حوالى 0.5s إلى بطاقة داكنة ثابتة (شارة
    صورة الحساب والاسم وسطاً وشعار Likee أسفل) حتى النهاية. نشترط
    مجتمعةً في الذيل حتى آخر عينة: داكن >=85% ومتوسط <=40 (المقاس:
    97% و9.7)، بياض أسفل >=0.5% ووسط >=0.2% (المقاس: 2% و1.1% —
    الشعار والشارة، فليس مجرد سواد)، ثبات (وسيط diff <=1.5)، طول
    بطاقة بين 1.4 و5.5s، وانتقال حاد قبلها (diff>4) نرجع عبره حتى
    1s كحد أقصى لتجاوز التلاشي، فالقص عند آخر إطار محتوى. بطاقة
    فاتحة أو تلاشٍ بطيء أو نهاية داكنة متحركة: لا قص، يبقى كاملاً.
    """
    if not metrics or duration < 6:
        return None
    start = len(metrics)
    while start > 0:
        s = metrics[start - 1]
        if s["dark"] >= 0.85 and s["mean"] <= 40:
            start -= 1
        else:
            break
    if start >= len(metrics):
        return None
    card = metrics[start:]
    card_start_t = card[0]["t"]
    if not (1.4 <= duration - card_start_t <= 5.5) or card_start_t < 4:
        return None
    if _median([s["bottom_w"] for s in card]) < 0.005:
        return None
    if _median([s["center_w"] for s in card]) < 0.002:
        return None
    if len(card) > 1 and _median([s["diff"] for s in card[1:]]) > 1.5:
        return None
    # الرجوع عبر التلاشي/القطع الحاد: diff العينة يقارنها بسابقتها،
    # فنتوقف عند آخر عينة محتوى ونقص في منتصف المسافة بعدها.
    j = start
    while j > 0 and metrics[j]["diff"] > 4.0 and card_start_t - metrics[j - 1]["t"] <= 1.0:
        j -= 1
    if j == start:
        return None  # لا انتقال حاد: قد يكون محتوى داكناً أصلاً
    if j == 0 or j + 1 >= len(metrics):
        return None
    # j الآن آخر عينة محتوى قبل الانتقال؛ القص في منتصف المسافة بعدها
    cut = (metrics[j]["t"] + metrics[j + 1]["t"]) / 2
    if cut < 4 or duration - cut > 6.5 or duration - cut < 1.2:
        return None
    return cut


def _box_px(box: tuple[float, float, float, float],
            width: int, height: int) -> tuple[int, int, int, int]:
    x = min(max(0, _even(width * box[0])), _even(width) - 8)
    y = min(max(0, _even(height * box[1])), _even(height) - 8)
    w = max(8, min(_even(width * box[2]), _even(width - x)))
    h = max(8, min(_even(height * box[3]), _even(height - y)))
    return x, y, w, h


def _snap_boxes(width: int, height: int,
                username: str | None) -> list[tuple[int, int, int, int, int]]:
    """(الموضع، x، y، w، h): شبح+نص لكل موضع، بعرض نص حسب طول الاسم."""
    name_len = len(username) + 1 if username else 10  # مع @
    text_w = min(0.58, max(0.355, 0.035 + 0.029 * name_len))
    fracs = [
        (1, (0.045, 0.062, 0.130, 0.085)),                    # شبح أعلى اليسار
        (1, (0.005, 0.140, text_w, 0.090)),                   # نص أعلى اليسار (حتى 23%)
        (2, (0.795, 0.800, 0.130, 0.085)),                    # شبح أسفل اليمين
        (2, (0.995 - text_w, 0.880, text_w, 0.075)),          # نص أسفل اليمين
    ]
    return [(pos, *_box_px(box, width, height)) for pos, box in fracs]


def _likee_boxes(width: int, height: int,
                 username: str | None) -> list[tuple[int, int, int, int, int]]:
    name_len = len(username) + 1 if username else 9  # مع @
    box_w = min(0.52, max(0.295, 0.030 + 0.023 * name_len))
    fracs = [
        (1, (0.004, 0.462, box_w, 0.082)),
        (2, (0.996 - box_w, 0.658, box_w, 0.082)),
    ]
    boxes = []
    for pos, box in fracs:
        x, y, w, h = _box_px(box, width, height)
        # delogo يستوفي من بكسلات الحدود: إبعاد الصندوق عن الحواف
        x = max(2, min(x, width - w - 2))
        y = max(2, min(y, height - h - 2))
        boxes.append((pos, x, y, w, h))
    return boxes


def _has_audio(path: Path) -> bool:
    exe = ffmpeg_exe()
    if not exe:
        return False
    try:
        proc = subprocess.run([exe, "-hide_banner", "-i", str(path)],
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "Audio:" in (proc.stderr or "")


def _scale_suffix(width: int, height: int, target_tier: int) -> str:
    if target_tier and min(width, height) > target_tier:
        if width <= height:
            return f",scale={_even(target_tier)}:-2"
        return f",scale=-2:{_even(target_tier)}"
    return ""


def _run_watermark_ffmpeg(
    source: Path, dest: Path, filt: str, expected_duration: float | None,
    is_canceled: CancelFn, deadline: float, audio_filtered: bool = False,
) -> None:
    """تشغيل معالجة العلامة والتحقق من الناتج؛ الصوت copy ثم AAC احتياطاً
    ما لم يكن مقصوصاً بالفلتر فعندها AAC حتماً. يرفع UserError عند الفشل
    فيُسلَّم الأصلي مع تنبيه، فلا يضيع التحميل أبداً بسبب المعالجة."""
    attempts: list[tuple[list[str], list[str]]] = []
    if audio_filtered:
        attempts.append((["-map", "[v]", "-map", "[a]"],
                         ["-c:a", "aac", "-b:a", "160k"]))
    elif _has_audio(source):
        attempts.append((["-map", "[v]", "-map", "0:a?"], ["-c:a", "copy"]))
        attempts.append((["-map", "[v]", "-map", "0:a?"],
                         ["-c:a", "aac", "-b:a", "160k"]))
    else:
        attempts.append((["-map", "[v]"], ["-an"]))
    last_error: Exception | None = None
    for maps, audio_args in attempts:
        if is_canceled():
            raise CanceledError()
        try:
            _run_ffmpeg(
                ["-i", str(source), "-filter_complex", filt, *maps,
                 "-c:v", "libx264", "-crf", "20", "-preset", "veryfast",
                 "-pix_fmt", "yuv420p", *audio_args,
                 "-movflags", "+faststart", str(dest)],
                is_canceled, deadline,
            )
            if not dest.is_file() or dest.stat().st_size == 0:
                raise UserError("لم تنتج معالجة العلامة ملفاً.")
            _, _, out_duration = probe_media(dest)
            if (expected_duration and out_duration
                    and out_duration < expected_duration - 1.0):
                raise UserError("ناتج معالجة العلامة أقصر من المتوقع.")
            return
        except CanceledError:
            raise
        except UserError as exc:
            last_error = exc
            dest.unlink(missing_ok=True)
    raise last_error or UserError("فشلت معالجة العلامة.")


def blur_snapchat_watermark(
    source: Path, dest: Path, is_canceled: CancelFn, deadline: float,
    target_tier: int = 0, username: str | None = None,
) -> dict:
    """تمويه ضيق موقوت لعلامة سناب، بتداخل قصير حول الانتقال.

    موضع واحد فقط بكل لحظة خارج نافذة التداخل [switch-half,
    switch+half] حيث يُغطى الموضعان معاً حتى لا تومض العلامة عند
    التبديل (half من _overlap_half بحسب معدل العينات الفعلي).
    يعيد {"switch": لحظة الانتقال, "detected": هل كُشفت أم احتياطي
    المنتصف, "cut": None}. يرفع UserError عند الفشل فيُسلَّم الأصلي.
    """
    width, height, duration = probe_media(source)
    if width < 64 or height < 64 or not duration:
        raise UserError("تعذر قراءة أبعاد فيديو سناب لتمويه العلامة.")
    metrics, fps = _sample_metrics(
        source, width, height, duration, _SNAP_REGIONS, is_canceled, deadline)
    found = _detect_switch(metrics, fps, _SNAP_WHITE_THR, duration)
    if found:
        switch, first_pos = found
        detected = True
    else:
        switch, first_pos, detected = duration / 2, 1, False
    switch = min(max(switch, 0.1), max(0.1, duration - 0.1))
    half = _overlap_half(fps)
    boxes = _snap_boxes(width, height, username)
    radius = max(6, min(14, min(width, height) // 45))
    blur = f"boxblur={radius}:2:{max(3, radius // 2)}:2"
    parts = ["[0:v]split=5[base][s0][s1][s2][s3]"]
    for idx, (_pos, x, y, w, h) in enumerate(boxes):
        parts.append(f"[s{idx}]crop={w}:{h}:{x}:{y},{blur}[b{idx}]")
    current = "base"
    for idx, (pos, x, y, _w, _h) in enumerate(boxes):
        enable = _enable_expr(pos, first_pos, switch, half, duration)
        nxt = "tmp" if idx < len(boxes) - 1 else "pre"
        parts.append(
            f"[{current}][b{idx}]overlay={x}:{y}:enable='{enable}'[{nxt}]")
        current = "tmp"
    parts.append(f"[pre]null{_scale_suffix(width, height, target_tier)}[v]")
    _run_watermark_ffmpeg(source, dest, ";".join(parts), duration,
                          is_canceled, deadline)
    log.info("snap watermark switch=%.2f half=%.2f detected=%s",
             switch, half, detected)
    return {"switch": switch, "detected": detected, "cut": None}


def process_likee_watermark(
    source: Path, dest: Path, is_canceled: CancelFn, deadline: float,
    target_tier: int = 0, username: str | None = None,
) -> dict:
    """delogo ضيق موقوت لعلامة لايكي + قص بطاقة النهاية عند كشفها بثقة.

    تداخل قصير حول الانتقال كما في سناب (الموضعان مغطيان معاً في
    [switch-half, switch+half] حتى لا تومض العلامة عند التبديل).
    يعيد {"switch"، "detected"، "cut": لحظة القص أو None}. عند عدم
    التأكد من البطاقة يبقى الفيديو كاملاً. يرفع UserError عند فشل
    المعالجة فيُسلَّم الأصلي مع تنبيه.
    """
    width, height, duration = probe_media(source)
    if width < 64 or height < 64 or not duration:
        raise UserError("تعذر قراءة أبعاد فيديو لايكي لمعالجة العلامة.")
    metrics, fps = _sample_metrics(
        source, width, height, duration, _LIKEE_REGIONS, is_canceled, deadline)
    cut = _detect_likee_end_card(metrics, duration)
    content_end = cut if cut else duration
    found = _detect_switch(metrics, fps, _LIKEE_WHITE_THR, content_end)
    if found:
        switch, first_pos = found
        detected = True
    else:
        switch, first_pos, detected = content_end / 2, 1, False
    switch = min(max(switch, 0.1), max(0.1, content_end - 0.1))
    half = _overlap_half(fps)
    chain = []
    for pos, x, y, w, h in _likee_boxes(width, height, username):
        enable = _enable_expr(pos, first_pos, switch, half, content_end)
        chain.append(
            f"delogo=x={x}:y={y}:w={w}:h={h}:show=0:enable='{enable}'")
    if cut:
        chain.append(f"trim=0:{cut:.3f},setpts=PTS-STARTPTS")
    filt = "[0:v]" + ",".join(chain) + _scale_suffix(width, height, target_tier) + "[v]"
    audio_filtered = bool(cut and _has_audio(source))
    if audio_filtered:
        filt += f";[0:a]atrim=0:{cut:.3f},asetpts=PTS-STARTPTS[a]"
    _run_watermark_ffmpeg(source, dest, filt, cut or duration,
                          is_canceled, deadline, audio_filtered=audio_filtered)
    log.info("likee watermark switch=%.2f half=%.2f detected=%s cut=%s",
             switch, half, detected, f"{cut:.2f}" if cut else "-")
    return {"switch": switch, "detected": detected, "cut": cut}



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


def _impersonate_option() -> dict:
    """بصمة متصفح كروم لyt-dlp إن توفر curl-cffi (ديلي موشن يشترطها).

    غياب المكتبة لا يُفشل شيئاً: نرجع بلا بصمة ويبقى المسار الأصلي
    هو الأساس. لا تُستخدم إلا لفيميو/ديلي موشن وقوائم HLS منهما.
    """
    try:
        from yt_dlp.networking.impersonate import ImpersonateTarget

        return {"impersonate": ImpersonateTarget.from_str("chrome")}
    except Exception:  # noqa: BLE001 - بصمة اختيارية، لا كسر للخدمة
        return {}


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
    if "412" in text or "precondition failed" in text:
        # بيليبيلي تحديداً: حماية روبوتات على مراكز البيانات، حاسمة وسريعة
        return DefinitiveError(
            f"{platform} حجب طلب خادم الويب (حماية ضد الروبوتات HTTP 412)، "
            "فما قدرنا ننزّل هالمحتوى من الويب حالياً. جرّبه بتطبيق "
            "«نزّلها» على هاتفك، أو رابطاً عاماً آخر."
        )
    if "does not contain a video" in text or "no video formats" in text:
        return DefinitiveError(
            f"ما لقيت فيديو في هالرابط على {platform}؛ قد يكون منشور "
            "صورة/نص أو محتوى يحتاج تسجيل دخول. الصق رابط فيديو عام."
        )
    if "premium" in text or "supporter-only" in text or "purchase" in text:
        return DefinitiveError(
            f"هذا المحتوى على {platform} مدفوع/للمشتركين، فلا يمكن "
            "تحميله مباشرة دون شراء أو اشتراك."
        )
    if "private" in text:
        return DefinitiveError(f"هذا المحتوى على {platform} خاص، فلا يمكن تحميله.")
    if any(k in text for k in ("sign in", "login", "log in", "cookies",
                               "authentication", "not a bot")):
        return DefinitiveError(
            f"{platform} طلب تسجيل الدخول لهذا المحتوى، فلا يمكن تحميله مباشرة."
        )
    if "drm" in text:
        return DefinitiveError(
            f"هذا الفيديو على {platform} محمي بـDRM، فلا يمكن تحميله "
            "مباشرة؛ جرّب فيديو آخر غير محمي."
        )
    if "403" in text or "forbidden" in text:
        return UserError(
            f"{platform} رفض التحميل من خادمنا (HTTP 403)؛ بعض المنصات "
            "تحجب خوادم مراكز البيانات أو تقيّد هذا المحتوى. جرّب مرة "
            "أخرى بعد قليل أو رابطاً عاماً آخر."
        )
    if any(k in text for k in ("age-restricted", "age restricted",
                               "confirm your age", "18 years",
                               "inappropriate for some users")):
        return DefinitiveError(f"هذا المحتوى على {platform} مقيد بالعمر، فلا يمكن تحميله.")
    if any(k in text for k in ("copyright", "blocked in your country",
                               "not available in your country", "geo")):
        return DefinitiveError(f"هذا المحتوى محجوب في بلد الخادم أو لأسباب حقوق، فلا يمكن تحميله.")
    if any(k in text for k in ("video unavailable", "not available", "removed",
                               "does not exist", "404", "gone")):
        return DefinitiveError(f"هذا المحتوى على {platform} غير متاح أو حُذف، تأكد من الرابط.")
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
    duration = info.get("duration") or 0
    for fmt in info.get("requested_formats") or []:
        size = fmt.get("filesize") or fmt.get("filesize_approx") or 0
        if not size and fmt.get("tbr") and duration:
            # HLS بلا أحجام (TED مثلاً): تقدير من معدل البت × المدة
            size = float(fmt["tbr"]) * 1000 / 8 * float(duration)
        if size:
            total += int(size)
    if total:
        return total
    size = info.get("filesize") or info.get("filesize_approx")
    return int(size) if size else None


def _platform_ydl_tweaks(url: str, opts: dict) -> None:
    """تعديلات منصات مثبتة حياً: 9GAG يرد 403 إلا لزاحف، وبيليبيلي
    احتياط yt-dlp بلا إعادة محاولات حتى لا يعلّق على 412."""
    platform = platform_label(url)
    if platform == "9GAG":
        opts["http_headers"] = {"User-Agent": GOOGLEBOT_UA}
    if platform == "بيليبيلي":
        opts["retries"] = 0
        opts["fragment_retries"] = 0
        opts["socket_timeout"] = 15


def _reject_paid_extractor(info: dict) -> None:
    """أنمي/دورات بيليبيلي عبر yt-dlp: حاسم، لا تحميل مدفوع/مقيد بصمت."""
    key = str(info.get("extractor_key") or "")
    if "Bangumi" in key:
        raise DefinitiveError(
            "هذا رابط أنمي/مسلسل (bangumi) على بيليبيلي، وغالباً مقيد "
            "بمنطقة أو اشتراك، فلا يمكن تحميله مباشرة."
        )
    if "Cheese" in key:
        raise DefinitiveError(
            "هذا رابط دورة مدفوعة على بيليبيلي، فلا يمكن تحميلها دون شراء."
        )


def ytdlp_preview(url: str) -> dict:
    """معاينة عبر extract_info دون تحميل؛ لا أرقام مخترعة (None عند الغياب)."""
    import yt_dlp

    fmt, sort = _format_selector("best")
    opts = _ydl_options({"format": fmt, "format_sort": sort, "skip_download": True})
    _platform_ydl_tweaks(url, opts)
    if platform_label(url) in ("فيميو", "ديلي موشن"):
        opts.update(_impersonate_option())
    platform = platform_label(url)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # noqa: BLE001
        raise map_ytdlp_error(exc, platform) from None
    if not info:
        raise UserError(f"ما لقيت فيديو في هذا الرابط على {platform}.")
    _reject_paid_extractor(info)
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
    http_headers: dict | None = None,
    impersonate: bool = False,
    platform: str | None = None,
) -> tuple[Path, str | None]:
    """تحميل عبر yt-dlp بتقدم حقيقي وإلغاء فعلي؛ يعيد (الملف، العنوان).

    http_headers لقوائم HLS من مشغّلات فيميو/ديلي موشن (Referer/Cookie
    من جلسة المشغّل)؛ لا تُسجَّل أبداً. impersonate بصمة كروم حيث
    تشترطها المنصة. درجات الجودة تختار متغير HLS المناسب بمحددات
    التنسيق نفسها، وMP3 من أفضل صوت أو الصوت المدمج.
    """
    import yt_dlp

    platform = platform or platform_label(url)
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
    _platform_ydl_tweaks(url, opts)
    if http_headers:
        merged = {"User-Agent": BROWSER_UA}
        merged.update(http_headers)
        opts["http_headers"] = merged
    if impersonate or platform in ("فيميو", "ديلي موشن"):
        opts.update(_impersonate_option())
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if not info:
                raise UserError(f"ما لقيت فيديو في هذا الرابط على {platform}.")
            _reject_paid_extractor(info)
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
