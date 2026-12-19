"""المسارات الأصلية لإنستغرام وThreads وسناب شات (كما في تطبيق أندرويد)
ولايكي على النمط نفسه: صفحة المنشور بـUser-Agent زاحف (لايكي: متصفح
جوال، فالزاحف يحوّله للجذر بلا فيديو)، إعادة توجيه يدوية مقيّدة بمضيف
المنصة، وملفات CDN من قوائم سماح فقط. لا روابط CDN في الردود أو السجلات.
"""
from __future__ import annotations

import gzip
import http.client
import logging
import re
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urljoin, urlparse

from . import parsers
from .config import SETTINGS
from .engine import BROWSER_UA, FACEBOOK_UA, GOOGLEBOT_UA, QUALITY_TIERS
from .security import (CanceledError, DefinitiveError, UserError,
                       assert_cdn_url_public)

log = logging.getLogger("nazzilha.native")

ProgressFn = Callable[[float, str], None]
CancelFn = Callable[[], bool]

_PAGE_CAP = 3 * 1024 * 1024
_REDIRECT_CODES = (301, 302, 303, 307, 308)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


_OPENER = urllib.request.build_opener(
    _NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context())
)


@dataclass
class Page:
    html: str
    final_url: str


@dataclass
class Resolved:
    candidate: parsers.Candidate
    referer: str
    stem: str
    platform: str
    # اسم مستخدم سناب/لايكي إن عُرف من الرابط النهائي، لتوسيع صندوق
    # معالجة العلامة للأسماء الطويلة؛ None يعني هامشاً افتراضياً.
    username: str | None = None


class InstagramBlocked(Exception):
    """إنستغرام لم يكشف فيديو الريلز للزاحف — تُجرَّب طريقة yt-dlp بعدها."""


class RedirectBlockedError(UserError):
    """إعادة توجيه خارج مضيفات المنصة المسموحة — أُوقفت حفاظاً على الأمان."""


class _TransientFetch(Exception):
    """انقطاع اتصال عابر أثناء جلب الصفحة (IncompleteRead ونحوه)."""


def fetch_page(
    start_url: str,
    host_check: Callable[[str | None], bool],
    platform_ar: str,
    user_agent: str = GOOGLEBOT_UA,
    is_canceled: CancelFn = lambda: False,
) -> Page:
    """جلب صفحة منشور مع إعادة محاولة عند انقطاع عابر (حتى 3 مرات).

    الانقطاعات العابرة (IncompleteRead/انفصال) لوحظت فعلياً على شبكات
    وسيطة وكانت تُفشل الجلب رغم أن إعادة المحاولة تنجح. أخطاء HTTP
    الحاسمة وإعادة التوجيه خارج المضيف لا تُعاد.
    """
    for attempt in range(3):
        if is_canceled():
            raise CanceledError()
        try:
            return _fetch_page_once(start_url, host_check, platform_ar,
                                    user_agent, is_canceled)
        except _TransientFetch:
            if attempt == 2:
                raise UserError(
                    f"تعذر الاتصال بـ{platform_ar}، حاول مرة أخرى بعد قليل."
                ) from None
            time.sleep(0.5 * (attempt + 1))
    raise UserError(f"تعذر الاتصال بـ{platform_ar}، حاول مرة أخرى بعد قليل.")


def _fetch_page_once(
    start_url: str,
    host_check: Callable[[str | None], bool],
    platform_ar: str,
    user_agent: str = GOOGLEBOT_UA,
    is_canceled: CancelFn = lambda: False,
) -> Page:
    """جلب صفحة منشور: https ومضيف المنصة فقط في كل إعادة توجيه، سقف 3MB."""
    current = start_url
    for _ in range(6):
        if is_canceled():
            raise CanceledError()
        parsed = urlparse(current)
        if parsed.scheme != "https" or not host_check(parsed.hostname):
            raise RedirectBlockedError(
                f"رابط {platform_ar} حوّل إلى مكان غير متوقع، "
                "فأوقفت التحميل حفاظاً على الأمان."
            )
        assert_cdn_url_public(current)  # مضيف عام بعد حل DNS أيضاً
        request = urllib.request.Request(current, headers={
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "ar,en;q=0.8",
            "Accept-Encoding": "gzip",
        })
        try:
            response = _OPENER.open(request, timeout=20)
        except urllib.error.HTTPError as exc:
            response = exc  # للتعامل الموحّد مع أكواد الحالة والترويسات
        except (urllib.error.URLError, TimeoutError, OSError,
                http.client.HTTPException):
            raise _TransientFetch() from None
        with response:
            code = response.getcode() or 0
            if code in _REDIRECT_CODES:
                location = response.headers.get("Location")
                if not location:
                    raise UserError(f"رابط {platform_ar} حوّل دون وجهة واضحة.")
                current = urljoin(current, location)
                continue
            if code == 404:
                raise DefinitiveError(
                    f"منشور {platform_ar} غير موجود أو خاص، فلا يمكن تحميله."
                )
            if code in (401, 403):
                raise UserError(
                    f"{platform_ar} رفض الوصول أو طلب تسجيل الدخول لهذا "
                    "المنشور، فلا يمكن تحميله مباشرة."
                )
            if code < 200 or code >= 300:
                raise UserError(
                    f"{platform_ar} رد بخطأ (HTTP {code}). حاول مرة أخرى بعد قليل."
                )
            try:
                raw = response.read(_PAGE_CAP + 1)[:_PAGE_CAP]
            except (http.client.HTTPException, TimeoutError, OSError):
                raise _TransientFetch() from None
            if (response.headers.get("Content-Encoding") or "").lower() == "gzip":
                try:
                    raw = gzip.decompress(raw)
                except OSError:
                    pass
            return Page(raw.decode("utf-8", errors="replace"), current)
    raise UserError(f"رابط {platform_ar} حوّل مرات كثيرة دون الوصول إلى المنشور.")


# ------------------------------------------------------------------ resolve

def resolve_threads(url: str, quality: str, is_canceled: CancelFn) -> Resolved:
    page = fetch_page(url, parsers.is_threads_host, "ثريدز",
                      is_canceled=is_canceled)
    candidates = parsers.parse_video_versions(page.html)
    if not candidates:
        if parsers.threads_looks_like_login_wall(page.html):
            raise DefinitiveError(
                "ثريدز طلب تسجيل الدخول لهذا المنشور، فهو خاص أو مقيد "
                "ولا يمكن تحميله مباشرة."
            )
        raise DefinitiveError(
            "ما لقيت فيديو في منشور ثريدز هذا. قد يكون نصياً أو صورة أو "
            "خاصاً؛ جرّب رابط منشور فيديو عام."
        )
    chosen = parsers.select_candidate(
        candidates, QUALITY_TIERS.get(quality, 0), quality == "mp3"
    )
    assert chosen is not None
    post_id = parsers.threads_post_id(page.final_url) or parsers.threads_post_id(url)
    username = parsers.threads_username(page.final_url)
    stem = "Threads-" + (f"{username}-" if username else "") + (post_id or "video")
    return Resolved(chosen, page.final_url, stem, "ثريدز")


def resolve_instagram(url: str, quality: str, is_canceled: CancelFn) -> Resolved:
    canonical = parsers.instagram_canonical_url(url)
    code = parsers.instagram_code(url)
    if not canonical or not code:
        raise UserError("رابط إنستغرام هذا غير مدعوم؛ الصق رابط ريلز أو منشور فيديو عام.")
    stem = f"Instagram-{code}"
    page = fetch_page(canonical, parsers.is_instagram_host, "إنستغرام",
                      is_canceled=is_canceled)
    candidates = parsers.parse_video_versions(page.html)
    if candidates:
        chosen = parsers.select_candidate(
            candidates, QUALITY_TIERS.get(quality, 0), quality == "mp3"
        )
        assert chosen is not None
        return Resolved(chosen, page.final_url, stem, "إنستغرام")

    embed_html = None
    embed_url = parsers.instagram_embed_url(url)
    if embed_url:
        try:
            embed = fetch_page(embed_url, parsers.is_instagram_host, "إنستغرام",
                               is_canceled=is_canceled)
            embed_html = embed.html
            from_embed = parsers.parse_instagram_embed_video(embed_html)
            if from_embed is not None:
                return Resolved(from_embed, canonical, stem, "إنستغرام")
        except CanceledError:
            raise
        except UserError:
            pass  # فشل embed وحده ليس حاسماً؛ التصنيف أدناه يقرر

    classification = parsers.instagram_classify_no_video(
        parsers.instagram_kind(url), page.html, embed_html
    )
    if classification == "PHOTO_POST":
        raise DefinitiveError("هذا المنشور صورة/صور ولا يحتوي فيديو، فلا شيء لتحميله.")
    raise InstagramBlocked(classification)


def resolve_snapchat(url: str, is_canceled: CancelFn) -> Resolved:
    canonical = parsers.snapchat_canonical_url(url)
    if not canonical:
        raise UserError("رابط سناب شات هذا غير مدعوم؛ الصق رابط فيديو Spotlight عام.")
    last_error: UserError | None = None
    saw_page_without_video = False
    for user_agent in (GOOGLEBOT_UA, FACEBOOK_UA):
        if is_canceled():
            raise CanceledError()
        try:
            page = fetch_page(canonical, parsers.is_snapchat_host, "سناب شات",
                              user_agent=user_agent, is_canceled=is_canceled)
        except UserError as exc:
            last_error = exc  # 403 لزاحف قد ينجح مع الآخر
            continue
        candidate = parsers.parse_snapchat_content_url(page.html)
        if candidate is not None:
            username = parsers.snapchat_username(page.final_url)
            video_id = (parsers.snapchat_video_id(page.final_url)
                        or parsers.snapchat_video_id(url))
            stem = ("Snapchat-" + (f"{username}-" if username else "")
                    + (video_id or "video"))
            return Resolved(candidate, page.final_url, stem, "سناب شات", username)
        saw_page_without_video = True
    if saw_page_without_video:
        raise DefinitiveError(
            "ما لقيت فيديو Spotlight عام في هذا الرابط. قد يكون ستوري "
            "منتهياً أو حساباً خاصاً أو محتوى بلا فيديو عام، فلا يمكن تحميله."
        )
    if last_error is not None:
        raise last_error
    raise UserError("تعذر جلب فيديو سناب شات، حاول مرة أخرى بعد قليل.")


_LIKEE_NO_VIDEO = (
    "ما لقيت فيديو عام في رابط لايكي هذا. قد يكون خاصاً أو محذوفاً أو "
    "يحتاج تسجيل دخول، فلا يمكن تحميله مباشرة؛ جرّب رابط فيديو عام آخر."
)
_LIKEE_ONELINK_NO_VIDEO = (
    "رابط لايكي هذا (onelink) لا يحمل فيديو محدداً؛ هو يفتح التطبيق أو "
    "المتجر فقط. الصق رابط الفيديو نفسه من لايكي (مثل l.likee.video/v/…)."
)


def _fetch_likee_page(url: str, is_canceled: CancelFn) -> Page:
    """صفحة فيديو لايكي بـUser-Agent جوال.

    كل إعادة توجيه تبقى على مضيفات لايكي/onelink فقط مع فحص SSRF
    (fetch_page). رابط onelink الوسيط: إن حوّل لصفحة فيديو أخذناها،
    وإن كان صفحة وسيطة تحمل وجهة فيديو تتبّعناها، وإلا فهو رابط عام
    بلا فيديو محدد — خطأ حاسم برسالة صريحة.
    """
    if parsers.is_likee_onelink_host(urlparse(url).hostname):
        try:
            page = fetch_page(url, parsers.is_likee_page_host, "لايكي",
                              user_agent=BROWSER_UA, is_canceled=is_canceled)
        except RedirectBlockedError:
            # حوّل خارج لايكي (متجر/تطبيق): لا فيديو محدداً في هذا الرابط
            raise DefinitiveError(_LIKEE_ONELINK_NO_VIDEO) from None
        if parsers.likee_video_id(page.final_url) is not None:
            return page
        target = parsers.parse_likee_onelink_target(page.html)
        if target is None:
            raise DefinitiveError(_LIKEE_ONELINK_NO_VIDEO)
        return fetch_page(target, parsers.is_likee_host, "لايكي",
                          user_agent=BROWSER_UA, is_canceled=is_canceled)
    canonical = parsers.likee_canonical_url(url)
    if not canonical:
        raise UserError(
            "رابط لايكي هذا غير مدعوم؛ الصق رابط فيديو عام من لايكي."
        )
    return fetch_page(canonical, parsers.is_likee_host, "لايكي",
                      user_agent=BROWSER_UA, is_canceled=is_canceled)


def resolve_likee(url: str, is_canceled: CancelFn) -> Resolved:
    page = _fetch_likee_page(url, is_canceled)
    candidate = parsers.parse_likee_video(page.html)
    if candidate is None:
        # صفحة بلا og:video: خاص/محذوف/حجب — غير حاسم، تُجرَّب yt-dlp
        # بعدها ثم تُعرض هذه الرسالة الصريحة إن فشلت هي أيضاً.
        raise UserError(_LIKEE_NO_VIDEO)
    video_id = parsers.likee_video_id(page.final_url) or parsers.likee_video_id(url)
    username = parsers.likee_username(page.final_url) or parsers.likee_username(url)
    stem = "Likee-" + (f"{username}-" if username else "") + (video_id or "video")
    return Resolved(candidate, page.final_url, stem, "لايكي", username)


# ------------------------------------------------------------------ preview

def native_preview(url: str) -> dict:
    """معاينة og:title/og:image من صفحة المنصة؛ المدة والحجم غير معروفين (None)."""
    if parsers.is_likee_url(url):
        page = _fetch_likee_page(url, lambda: False)
        if parsers.parse_likee_video(page.html) is None:
            raise UserError(_LIKEE_NO_VIDEO)
        return {
            "platform": "لايكي",
            "title": (parsers.parse_og_tag(page.html, "og:title")
                      or parsers.parse_html_title(page.html)),
            "thumbnail": parsers.parse_likee_thumbnail(page.html),
            "duration": None,
            "approx_size": None,
        }
    if parsers.is_threads_url(url):
        page_url, host_check, platform = url, parsers.is_threads_host, "ثريدز"
    elif parsers.is_instagram_url(url):
        page_url = parsers.instagram_canonical_url(url) or url
        host_check, platform = parsers.is_instagram_host, "إنستغرام"
    elif parsers.is_snapchat_url(url):
        page_url = parsers.snapchat_canonical_url(url) or url
        host_check, platform = parsers.is_snapchat_host, "سناب شات"
    else:
        raise UserError("هذا الرابط غير مدعوم للمعاينة.")
    agents = (GOOGLEBOT_UA, FACEBOOK_UA) if platform == "سناب شات" else (GOOGLEBOT_UA,)
    page = None
    last_error: UserError | None = None
    for agent in agents:
        try:
            page = fetch_page(page_url, host_check, platform, user_agent=agent)
            break
        except UserError as exc:
            last_error = exc
    if page is None:
        raise last_error or UserError(f"تعذرت معاينة هذا الرابط على {platform}.")
    thumbnail = parsers.parse_og_tag(page.html, "og:image")
    if thumbnail and not thumbnail.startswith("https://"):
        thumbnail = None
    title = parsers.parse_og_tag(page.html, "og:title") or parsers.parse_html_title(page.html)
    return {
        "platform": platform,
        "title": title,
        "thumbnail": thumbnail,
        "duration": None,
        "approx_size": None,
    }


# ------------------------------------------------------------- direct file

def _allowed_media_url(url: str) -> bool:
    return (
        parsers.is_allowed_cdn_mp4(url)
        or parsers.is_allowed_snap_media(url)
        or parsers.is_allowed_likee_media(url)
    )


def download_direct(
    candidate: parsers.Candidate,
    referer: str,
    dest: Path,
    platform_ar: str,
    on_progress: ProgressFn,
    is_canceled: CancelFn,
    deadline: float,
) -> Path:
    """تنزيل MP4 مباشر من CDN مسموح، بتقدم وإلغاء وسقف حجم ومهلة.

    إعادة التوجيه تُتبع يدوياً وتبقى داخل عائلة CDN نفسها (فحص المضيف
    والامتداد لكل وجهة)، فلا تسريب إلى مضيفات أخرى. عند انقطاع عابر
    منتصف الملف (لوحظ فعلياً: IncompleteRead وملفات مقصوصة بصمت)
    يُستأنف بـRange من حيث توقف حتى يكتمل الطول المعلن، بحد 80 محاولة
    و10 محاولات متعثرة متتالية بلا تقدم وضمن المهلة وسقف الحجم نفسيهما؛ إن تجاهل الخادم Range
    (200 بدل 206) نبدأ من الصفر. ملف ناقص لا يُسلَّم أبداً: إما كامل
    بطوله المعلن وإما خطأ عربي صريح (فتُجرَّب طريقة بديلة إن وُجدت).
    """
    if not _allowed_media_url(candidate.url):
        raise UserError(
            "رابط ملف المنصة غير صالح، أوقفت التحميل حفاظاً على الأمان."
        )
    assert_cdn_url_public(candidate.url)
    current = candidate.url
    done = 0
    total = 0  # الطول الكلي المعلن؛ 0 يعني غير معروف بعد
    redirects = 0
    attempts = 0
    stalled = 0  # محاولات متتالية بلا أي تقدم في البايتات
    with dest.open("wb") as out:
        while True:
            if is_canceled():
                raise CanceledError()
            if time.monotonic() > deadline:
                raise UserError("تجاوزت المهمة مهلتها القصوى فأُوقفت.")
            if total and done >= total:
                break
            attempts += 1
            if attempts > 80 or stalled >= 10:
                raise UserError(
                    f"تعذر إكمال تحميل الفيديو من خادم {platform_ar}؛ "
                    "الاتصال ينقطع، حاول مرة أخرى بعد قليل."
                )
            done_before = done
            headers = {"User-Agent": BROWSER_UA, "Referer": referer}
            if done:
                headers["Range"] = f"bytes={done}-"
            request = urllib.request.Request(current, headers=headers)
            try:
                response = _OPENER.open(request, timeout=30)
            except urllib.error.HTTPError as exc:
                response = exc
            except (urllib.error.URLError, TimeoutError, OSError,
                    http.client.HTTPException):
                if done or attempts < 3:
                    time.sleep(0.5)
                    continue
                raise UserError(
                    f"تعذر تحميل الفيديو من خادم {platform_ar}، "
                    "حاول مرة أخرى بعد قليل."
                ) from None
            with response:
                code = response.getcode() or 0
                if code in _REDIRECT_CODES:
                    location = response.headers.get("Location")
                    redirects += 1
                    if not location or redirects > 6:
                        raise UserError(
                            f"حوّل خادم {platform_ar} التحميل مرات كثيرة "
                            "دون الوصول إلى الملف."
                        )
                    nxt = urljoin(current, location)
                    if not _allowed_media_url(nxt):
                        raise UserError(
                            "حوّل خادم المنصة التحميل إلى مكان غير متوقع، "
                            "فأوقفته حفاظاً على الأمان."
                        )
                    assert_cdn_url_public(nxt)
                    current = nxt
                    continue
                if code == 416 and total and done >= total:
                    break
                if code < 200 or code >= 300:
                    raise UserError(
                        f"تعذر تحميل الفيديو من خادم {platform_ar} "
                        f"(HTTP {code})، حاول مرة أخرى بعد قليل."
                    )
                if done and code == 200:
                    # الخادم تجاهل Range: إعادة من الصفر حتى لا يتضاعف المحتوى
                    out.seek(0)
                    out.truncate()
                    done = 0
                if code == 206:
                    range_match = re.match(
                        r"bytes (\d+)-(\d+)/(\d+|\*)",
                        response.headers.get("Content-Range") or "",
                    )
                    if not range_match or int(range_match.group(1)) != done:
                        # استئناف من موضع لا يطابق ما عندنا: لا نخلط البيانات
                        out.seek(0)
                        out.truncate()
                        done = 0
                        total = 0
                        continue
                    if range_match.group(3) != "*":
                        total = int(range_match.group(3))
                length = response.headers.get("Content-Length")
                if length and length.isdigit():
                    declared = int(length)
                    total = done + declared if code == 206 else declared
                if total > SETTINGS.max_file_bytes:
                    raise UserError(
                        "حجم الفيديو أكبر من الحد المسموح "
                        f"({SETTINGS.max_file_bytes // (1024*1024)}MB)، "
                        "جرّب جودة أدنى."
                    )
                clean_eof = False
                try:
                    while True:
                        if is_canceled():
                            raise CanceledError()
                        if time.monotonic() > deadline:
                            raise UserError("تجاوزت المهمة مهلتها القصوى فأُوقفت.")
                        chunk = response.read(64 * 1024)
                        if not chunk:
                            clean_eof = True
                            break
                        done += len(chunk)
                        if done > SETTINGS.max_file_bytes:
                            raise UserError(
                                "حجم الفيديو أكبر من الحد المسموح "
                                f"({SETTINGS.max_file_bytes // (1024*1024)}MB)، "
                                "جرّب جودة أدنى."
                            )
                        out.write(chunk)
                        if total:
                            on_progress(min(99.0, done * 100.0 / total),
                                        "جارٍ التحميل…")
                except http.client.IncompleteRead as exc:
                    if exc.partial:
                        done += len(exc.partial)
                        out.write(exc.partial)
                    # ناقص: الحلقة الخارجية تستأنف بـRange
                except (TimeoutError, OSError, http.client.HTTPException):
                    pass  # انقطاع عابر: استئناف من done
            if not total and clean_eof:
                break  # لا طول معلن ونهاية نظيفة: التدفق اكتمل كما قبل
            stalled = stalled + 1 if done == done_before else 0
            if done < total or not clean_eof:
                time.sleep(0.3)  # ناقص أو منقطع: استئناف بالحلقة الخارجية
    if done == 0:
        raise UserError(f"وصل ملف فارغ من خادم {platform_ar}، حاول مرة أخرى.")
    if total and done < total:
        raise UserError(
            f"تعذر إكمال تحميل الفيديو من خادم {platform_ar}، "
            "حاول مرة أخرى بعد قليل."
        )
    return dest
