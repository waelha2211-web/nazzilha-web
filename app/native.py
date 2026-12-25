"""المسارات الأصلية لإنستغرام وThreads وسناب شات (كما في تطبيق أندرويد)
ولايكي وكواي وفيميو وديلي موشن على النمط نفسه: صفحة المنشور بـUser-Agent
زاحف (لايكي وكواي: متصفح جوال؛ فيميو وديلي موشن: مشغّل مضمّن بكوكيز
ومرجع)، إعادة توجيه يدوية مقيّدة بمضيف المنصة، وملفات CDN من قوائم سماح
فقط. لا روابط CDN موقعة ولا كوكيز في الردود أو السجلات.
"""
from __future__ import annotations

import gzip
import http.client
import json
import logging
import re
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import quote, urljoin, urlparse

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
    # candidate لملف MP4 مباشر، أو hls_url لقائمة HLS رئيسية تُنزَّل
    # عبر yt-dlp بترويساتها (فيميو/ديلي موشن) — واحد منهما فقط.
    candidate: parsers.Candidate | None
    referer: str
    stem: str
    platform: str
    # اسم مستخدم سناب/لايكي إن عُرف من الرابط النهائي، لتوسيع صندوق
    # معالجة العلامة للأسماء الطويلة؛ None يعني هامشاً افتراضياً.
    username: str | None = None
    hls_url: str | None = None
    # ترويسات لازمة لتنزيل HLS (Referer/Cookie)؛ لا تُسجَّل ولا تُعرض.
    http_headers: dict | None = None
    title: str | None = None
    duration: float | None = None
    # نوع المحتوى: video (افتراضي) أو image أو gallery (ألبوم صور -> ZIP)
    kind: str = "video"
    images: list = None  # مرشحو صور مرتبة عند image/gallery
    # عناصر كاروسيل مختلط مرتبة [{"kind","candidate"}] -> ZIP واحد
    items: list = None
    note: str = ""  # ملاحظة صدق (مختلط/جزئي) تصل المستخدم مع النتيجة
    thumbnail: str | None = None

    def __post_init__(self):
        if self.images is None:
            self.images = []
        if self.items is None:
            self.items = []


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


@dataclass
class Resource:
    status: int
    text: str
    final_url: str
    cookies: dict


def fetch_resource(
    start_url: str,
    host_check: Callable[[str | None], bool],
    platform_ar: str,
    user_agent: str = BROWSER_UA,
    referer: str | None = None,
    cookies: dict | None = None,
    accept: str = "text/html,application/xhtml+xml",
    is_canceled: CancelFn = lambda: False,
    extra_headers: dict | None = None,
) -> Resource:
    """جلب مورد مشغّل (صفحة/JSON) بكوكيز ومرجع، مع إعادة محاولة عابرة.

    بخلاف fetch_page يعيد كود الحالة كما هو (403 معلومة مهمة عند فيميو
    وديلي موشن: حجب مركز بيانات/نطاق) بدل تحويله لخطأ فوري، ويجمع
    كوكيز Set-Cookie لتمريرها للطلب التالي. إعادة التوجيه يدوية داخل
    مضيفات المنصة فقط مع فحص SSRF لكل قفزة، وسقف حجم 3MB. الكوكيز
    لا تُسجَّل ولا تخرج في الردود.
    """
    for attempt in range(3):
        if is_canceled():
            raise CanceledError()
        try:
            return _fetch_resource_once(
                start_url, host_check, platform_ar, user_agent,
                referer, dict(cookies or {}), accept, is_canceled,
                dict(extra_headers or {}),
            )
        except _TransientFetch:
            if attempt == 2:
                raise UserError(
                    f"تعذر الاتصال بـ{platform_ar}، حاول مرة أخرى بعد قليل."
                ) from None
            time.sleep(0.5 * (attempt + 1))
    raise UserError(f"تعذر الاتصال بـ{platform_ar}، حاول مرة أخرى بعد قليل.")


def _fetch_resource_once(
    start_url: str,
    host_check: Callable[[str | None], bool],
    platform_ar: str,
    user_agent: str,
    referer: str | None,
    cookies: dict,
    accept: str,
    is_canceled: CancelFn,
    extra_headers: dict | None = None,
    timeout: float = 20,
) -> Resource:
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
        assert_cdn_url_public(current)
        headers = {
            "User-Agent": user_agent,
            "Accept": accept,
            "Accept-Language": "ar,en;q=0.8",
            "Accept-Encoding": "gzip",
        }
        if extra_headers:
            headers.update(extra_headers)
        if referer:
            headers["Referer"] = referer
        if cookies:
            headers["Cookie"] = "; ".join(
                f"{k}={v}" for k, v in cookies.items())
        request = urllib.request.Request(current, headers=headers)
        try:
            response = _OPENER.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            response = exc
        except (urllib.error.URLError, TimeoutError, OSError,
                http.client.HTTPException):
            raise _TransientFetch() from None
        with response:
            for raw_cookie in response.headers.get_all("Set-Cookie") or []:
                pair = raw_cookie.split(";", 1)[0].strip()
                if "=" in pair:
                    name, value = pair.split("=", 1)
                    if name.strip():
                        cookies[name.strip()] = value.strip()
            code = response.getcode() or 0
            if code in _REDIRECT_CODES:
                location = response.headers.get("Location")
                if not location:
                    raise UserError(f"رابط {platform_ar} حوّل دون وجهة واضحة.")
                referer = current
                current = urljoin(current, location)
                continue
            try:
                raw = response.read(_PAGE_CAP + 1)[:_PAGE_CAP]
            except (http.client.HTTPException, TimeoutError, OSError):
                raise _TransientFetch() from None
            if (response.headers.get("Content-Encoding") or "").lower() == "gzip":
                try:
                    raw = gzip.decompress(raw)
                except OSError:
                    pass
            return Resource(
                code, raw.decode("utf-8", errors="replace"), current, cookies
            )
    raise UserError(f"رابط {platform_ar} حوّل مرات كثيرة دون الوصول إلى الفيديو.")


def _cookie_header(cookies: dict) -> str | None:
    if not cookies:
        return None
    return "; ".join(f"{k}={v}" for k, v in cookies.items())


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


def _instagram_video_markers(html: str) -> bool:
    """علامات منشور فيديو صريحة (لا غلاف صورة وحده)."""
    if '"carousel_media"' in html:
        return False  # كاروسيل (ولو مختلط): الصور تُقرأ مع عدّ الفيديو
    return ('"media_type":2' in html or '"is_video":true' in html
            or '"video_versions"' in html)


_INSTAGRAM_STORY_LOGIN = (
    "حاولنا، وإنستغرام ما عرض الوسائط دون تسجيل دخول، فما قدرنا "
    "ننزّل هالستوري مباشرة. الستوري بيختفي بعد 24 ساعة؛ إذا صاحبه "
    "ثبّته بهايلايت أو نشره ريلز/بوست ابعت رابطه ومننزّله، أو جرّب "
    "بعد قليل."
)
_INSTAGRAM_HIGHLIGHT_LOGIN = (
    "حاولنا، وإنستغرام ما عرض الوسائط دون تسجيل دخول، فما قدرنا "
    "ننزّل هالهايلايت مباشرة. إذا صاحبه نشره ريلز/بوست ابعت رابطه "
    "ومننزّله، أو جرّب بعد قليل."
)
_INSTAGRAM_PRIVATE = (
    "حساب إنستغرام هذا خاص، وستوريه ما بينعرض إلا لمتابعيه "
    "المسجلين، فما منقدر ننزّله دون تسجيل دخول. إذا صار الحساب "
    "عاماً أو نُشر المحتوى ريلز/بوست ابعت رابطه ومننزّله."
)


def instagram_story_message(kind: str | None) -> str:
    return (_INSTAGRAM_HIGHLIGHT_LOGIN if kind == "highlight"
            else _INSTAGRAM_STORY_LOGIN)


def _instagram_rate_limited_message(kind: str | None) -> str:
    base = (
        "حاولنا، وإنستغرام حدّد طلباتنا مؤقتاً (429) وما عرض "
        "الوسائط دون تسجيل دخول. جرّب بعد شوية."
    )
    if kind == "highlight":
        return base + " إذا صاحبه نشره ريلز/بوست ابعت رابطه ومننزّله."
    return base + (" الستوري بيختفي بعد 24 ساعة؛ إذا صاحبه ثبّته "
                   "بهايلايت أو نشره ريلز/بوست ابعت رابطه ومننزّله.")


def _fetch_instagram_story_page(
    url: str, is_canceled: CancelFn,
) -> Page:
    """صفحة الستوري/الهايلايت مرة واحدة (بلا embed: يرد 404).

    404/طلب تسجيل الدخول هنا معناهما العملي واحد — المحتوى مقفل
    أو منتهٍ — فيُقال صراحة برسالة الستوري/الهايلايت نفسها. أعطال
    الاتصال العابرة تبقى كما هي لتُعاد المحاولة.
    """
    canonical = parsers.instagram_canonical_url(url) or url
    try:
        return fetch_page(canonical, parsers.is_instagram_host,
                          "إنستغرام", is_canceled=is_canceled)
    except CanceledError:
        raise
    except UserError as exc:
        if "غير موجود" in exc.message or "تسجيل الدخول" in exc.message:
            raise DefinitiveError(
                instagram_story_message(parsers.instagram_kind(url))
            ) from None
        raise


# --------------------------------------- Instagram guest story/highlight
# محاولة نظيفة كضيف بلا أي حساب: كوكيز جلسة زائر (mid/csrftoken) من
# الصفحة الرئيسية بذاكرة المحاولة فقط، ثم web_profile_info لحل اسم
# المستخدم، ثم reels_media لعناصر الستوري/الهايلايت. لا حسابات وهمية
# ولا واجهات مدفوعة ولا بيانات مستخدم. خوادم مراكز البيانات قد تتلقى
# 429/require_login رغم نجاح الطريقة على شبكة سكنية؛ عندها رسالة عربية
# صريحة فوراً، بلا حلقات إعادة: كل خطوة مرة واحدة، و429 يوقف الكل،
# وبديل www لـreels_media مرة واحدة فقط إن كان رد i. غير حاسم.

_IG_APP_ID = "936619743392459"
_IG_GUEST_TIMEOUT = 15


def _ig_guest_get(
    url: str,
    cookies: dict,
    referer: str | None,
    extra_headers: dict | None,
    is_canceled: CancelFn,
) -> Resource:
    """طلب ضيف واحد بلا إعادة: مضيفات إنستغرام فقط، SSRF لكل قفزة.

    الكوكيز تُجمع في القاموس نفسه لطلبات المحاولة التالية وتُنسى
    بعدها؛ لا تُسجَّل قيمها ولا تخرج في أي رد.
    """
    return _fetch_resource_once(
        url, parsers.is_instagram_host, "إنستغرام", BROWSER_UA,
        referer, cookies, "application/json, text/html;q=0.8",
        is_canceled, dict(extra_headers or {}),
        timeout=_IG_GUEST_TIMEOUT,
    )


def _ig_guest_json(resource: Resource):
    try:
        return json.loads(resource.text)
    except (ValueError, TypeError):
        return None


def _guest_instagram_story_media(
    url: str, quality: str, is_canceled: CancelFn,
) -> dict | None:
    """وسائط ستوري/هايلايت كضيف، أو None إن لم يعرضها إنستغرام.

    يعيد {"items", "missing", "total", "matched", "username"} عند
    النجاح. رابط بمعرّف وسائط: العنصر المطابق وحده (pk أو
    pk_userid)؛ بلا معرّف أو معرّف غير موجود بين العناصر الحالية:
    كل العناصر بترتيبها الأصلي (matched=False لتنبيه صادق عند
    غياب المطلوب). حساب خاص و429 أخطاء حاسمة برسائلها؛ ما عداهما
    (require_login/فراغ/عطل) يعيد None ليجرّب المتصل علامات الصفحة
    ثم الرسالة الحاسمة. لا سجلات بروابط موقعة أو كوكيز: المرحلة
    وكود الحالة وعدد العناصر فقط.
    """
    kind = parsers.instagram_kind(url)
    username = parsers.instagram_username(url)
    code = parsers.instagram_code(url) or ""
    canonical = parsers.instagram_canonical_url(url) or url
    cookies: dict = {}
    headers = {"X-IG-App-ID": _IG_APP_ID}
    try:
        # 1) جلسة زائر: كوكيز mid/csrftoken بذاكرة هذه المحاولة فقط
        boot = _ig_guest_get("https://www.instagram.com/", cookies,
                             None, None, is_canceled)
        log.info("ig guest stage=bootstrap status=%s", boot.status)
        if boot.status == 429:
            raise DefinitiveError(_instagram_rate_limited_message(kind))
        cookies = boot.cookies

        if kind == "highlight":
            reel_id = f"highlight:{code}"
        else:
            # 2) حل اسم المستخدم إلى معرّفه الرقمي
            profile_url = (
                "https://www.instagram.com/api/v1/users/"
                f"web_profile_info/?username={quote(username or '', safe='')}"
            )
            profile = _ig_guest_get(
                profile_url, cookies,
                f"https://www.instagram.com/{username}/",
                headers, is_canceled)
            log.info("ig guest stage=profile status=%s", profile.status)
            if profile.status == 429:
                raise DefinitiveError(
                    _instagram_rate_limited_message(kind))
            cookies = profile.cookies
            info = parsers.parse_instagram_profile_info(
                _ig_guest_json(profile)) if profile.status == 200 else None
            if info is None:
                return None
            if info["is_private"]:
                raise DefinitiveError(_INSTAGRAM_PRIVATE)
            reel_id = info["id"]

        # 3) عناصر الستوري/الهايلايت: i. أولاً، وwww مرة إن لم يحسم
        media: dict | None = None
        for host in ("i.instagram.com", "www.instagram.com"):
            reels_url = (
                f"https://{host}/api/v1/feed/reels_media/"
                f"?reel_ids={quote(reel_id, safe=':')}"
            )
            reels = _ig_guest_get(reels_url, cookies, canonical,
                                  headers, is_canceled)
            log.info("ig guest stage=reels host=%s status=%s",
                     host, reels.status)
            if reels.status == 429:
                raise DefinitiveError(
                    _instagram_rate_limited_message(kind))
            cookies = reels.cookies
            if reels.status == 200:
                parsed = parsers.parse_instagram_reels_media(
                    _ig_guest_json(reels),
                    QUALITY_TIERS.get(quality, 0), quality == "mp3")
                if parsed["items"]:
                    media = parsed
                    break
            # غير حاسم (require_login/فراغ/خطأ): بديل www مرة واحدة
        if media is None:
            return None
    except (CanceledError, DefinitiveError):
        raise
    except (UserError, _TransientFetch):
        # عطل اتصال/توجيه أثناء محاولة الضيف: غير حاسم وحده؛ علامات
        # الصفحة ثم الرسالة الصريحة يقرران، بلا إعادة للطلبات نفسها
        log.info("ig guest stage=failed kind=%s", kind)
        return None

    items = media["items"]
    matched = True
    # معرّف وسائط في الرابط (ستوري محدد): المطابق وحده إن وُجد
    if kind == "story" and code and code != username:
        wanted = [i for i in items
                  if i["pk"] == code or i["pk"].split("_")[0] == code]
        if wanted:
            items = wanted[:1]
        else:
            matched = False  # انتهى/تغيّر: كل الحالي مع تنبيه صادق
    log.info("ig guest stage=done kind=%s items=%s matched=%s",
             kind, len(items), matched)
    return {
        "items": items,
        "missing": media["missing"],
        "total": media["total"],
        "matched": matched,
        "username": username,
    }


def _story_resolved(
    items: list, referer: str, stem: str, note: str = "",
) -> Resolved:
    """عنصر واحد ملفاً مباشراً، وعدة عناصر ألبوم ZIP بترقيمها الأصلي."""
    thumbnail = next(
        (i.get("thumbnail") for i in items if i.get("thumbnail")), None)
    if len(items) == 1 and items[0]["kind"] == "video":
        return Resolved(items[0]["candidate"], referer, stem,
                        "إنستغرام", note=note, thumbnail=thumbnail,
                        duration=items[0].get("duration"))
    if len(items) == 1:
        return Resolved(
            None, referer, stem, "إنستغرام", kind="image",
            images=[items[0]["candidate"]], items=items, note=note,
            thumbnail=thumbnail)
    return Resolved(
        None, referer, stem, "إنستغرام", kind="gallery",
        items=items, note=note, thumbnail=thumbnail)


def _resolve_instagram_story(
    url: str, quality: str, is_canceled: CancelFn,
) -> Resolved:
    """ستوري/هايلايت: محاولة ضيف أولاً، ثم علامات الصفحة، ثم صدق.

    إن عرض إنستغرام الوسائط كضيف نُزّلت كالمعتاد: فيديو بالجودة/MP3،
    صورة بأكبر مرشح، وكل العناصر ZIP واحداً مرقماً بمواضعها الأصلية
    (MP3 يستخرج صوت الفيديوهات وتبقى الصور). og:image صورة الحساب
    الشخصية فلا تُسلَّم ولا تُعايَن أبداً. بلا وسائط: رسالة حاسمة
    صريحة، ولا yt-dlp بعدها.
    """
    kind = parsers.instagram_kind(url)
    code = parsers.instagram_code(url) or "story"
    username = parsers.instagram_username(url)
    if kind == "highlight":
        stem = f"Instagram-highlight-{code}"
    elif username and code != username:
        stem = f"Instagram-story-{username}-{code}"
    else:
        stem = f"Instagram-story-{username or code}"
    canonical = parsers.instagram_canonical_url(url) or url

    guest = _guest_instagram_story_media(url, quality, is_canceled)
    if guest is not None and guest["items"]:
        items = guest["items"]
        notes: list[str] = []
        if not guest["matched"]:
            notes.append(
                "الستوري المطلوب بالرابط ما عاد بين العناصر الحالية "
                "(يمكن انتهى)، فنزّلنا كل ستوريات الحساب الحالية "
                f"({len(items)}) في ملف ZIP واحد.")
        elif len(items) > 1:
            noun = "هايلايت" if kind == "highlight" else "ستوري"
            notes.append(
                f"نزّلنا كل عناصر ال{noun} ({len(items)}) في ملف "
                "ZIP واحد مرقمة بترتيبها الأصلي.")
        if guest["missing"]:
            notes.append(
                f"تنبيه: إنستغرام ما عرض {guest['missing']} من "
                "العناصر، فنزّلنا المعروض فقط.")
        if quality == "mp3" and len(items) == 1 \
                and items[0]["kind"] == "image":
            notes.append(
                "اخترت MP3 لكن العنصر صورة، فحُفظت الصورة بأعلى "
                "دقة كما هي.")
        return _story_resolved(items, canonical, stem, " ".join(notes))

    # احتياط أخير: وسائط معروضة فعلاً في صفحة الستوري نفسها
    page = _fetch_instagram_story_page(url, is_canceled)
    media = parsers.parse_instagram_story_media(
        page.html, QUALITY_TIERS.get(quality, 0), quality == "mp3")
    items = media["items"]
    if not items:
        raise DefinitiveError(instagram_story_message(kind))
    for position, item in enumerate(items, start=1):
        item.setdefault("position", position)
        item.setdefault("thumbnail", media["thumbnail"])
    return _story_resolved(items, page.final_url, stem)
def resolve_instagram(url: str, quality: str, is_canceled: CancelFn) -> Resolved:
    canonical = parsers.instagram_canonical_url(url)
    code = parsers.instagram_code(url)
    if not canonical or not code:
        raise UserError("رابط إنستغرام هذا غير مدعوم؛ الصق رابط ريلز أو منشور فيديو عام.")
    if parsers.instagram_kind(url) in ("story", "highlight"):
        return _resolve_instagram_story(url, quality, is_canceled)
    stem = f"Instagram-{code}"
    page = fetch_page(canonical, parsers.is_instagram_host, "إنستغرام",
                      is_canceled=is_canceled)

    # كاروسيل /p/ أولاً كما في التطبيق: كل العناصر المعروضة بالترتيب،
    # صوراً وفيديو مختلطاً، في ZIP واحد. أخذ أول video_versions هنا
    # كان يُسقط صور الكاروسيل المختلط كلها (ملاحظة وائل 2026-12-20).
    if parsers.instagram_kind(url) == "p":
        media = parsers.parse_instagram_media(
            page.html, QUALITY_TIERS.get(quality, 0), quality == "mp3")
        if media["carousel"] and media["items"]:
            items = media["items"]
            note = ""
            if media["missing"]:
                note = (f"تنبيه: إنستغرام ما عرض {media['missing']} من "
                        f"عناصر المنشور، فنزّلنا المعروض فقط "
                        f"({len(items)}).")
            thumb = next(
                (i["candidate"].url for i in items
                 if i["kind"] == "image"), None)
            if len(items) == 1 and items[0]["kind"] == "video":
                return Resolved(items[0]["candidate"], page.final_url,
                                stem, "إنستغرام", note=note)
            if len(items) == 1:
                return Resolved(
                    None, page.final_url, stem, "إنستغرام", kind="image",
                    images=[items[0]["candidate"]], note=note,
                    thumbnail=thumb)
            return Resolved(
                None, page.final_url, stem, "إنستغرام", kind="gallery",
                items=items, note=note, thumbnail=thumb)

    candidates = parsers.parse_video_versions(page.html)
    if candidates:
        chosen = parsers.select_candidate(
            candidates, QUALITY_TIERS.get(quality, 0), quality == "mp3"
        )
        assert chosen is not None
        return Resolved(chosen, page.final_url, stem, "إنستغرام")

    # صورة مفردة /p/: بأعلى دقة. لا نلمس /reel/ و/tv/ أبداً هنا: غياب
    # فيديوهما حجب لا صورة. ومنشور فيديو /p/ حُجب فيديوه (علامات
    # فيديو بلا مرشحين) لا نسلّم غلافه صورةً بصمت؛ يكمل للحجب أدناه.
    if parsers.instagram_kind(url) == "p" \
            and not _instagram_video_markers(page.html):
        media = parsers.parse_instagram_media(page.html)
        images = [i["candidate"] for i in media["items"]
                  if i["kind"] == "image"]
        if images:
            return Resolved(
                None, page.final_url, stem, "إنستغرام",
                kind="gallery" if len(images) > 1 else "image",
                images=images,
            )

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
        # صور ظاهرة لكن بلا روابط قابلة للتحميل (حجب/تغيّر بنية)
        raise DefinitiveError(
            "هذا المنشور صور، لكن إنستغرام لم يكشف روابط الصور "
            "للتحميل المباشر حالياً؛ جرّب منشوراً آخر أو بعد قليل."
        )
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


_KWAI_NO_VIDEO = (
    "ما لقيت فيديو عام في رابط كواي هذا. قد يكون حساباً أو خلاصة أو "
    "بثاً مباشراً أو محتوى خاصاً/محذوفاً؛ الصق رابط فيديو كواي عام "
    "(مثل kwai.com/@user/video/…)."
)
_KWAI_RELATED_ONLY = (
    "كواي ما عرض هالفيديو من اتصال الخادم (قد يكون مقيداً بمنطقة "
    "أو غير متاح حالياً)، فما قدرنا ننزّله من الويب. جرّبه بتطبيق "
    "«نزّلها» على هاتفك، أو رابط فيديو كواي عاماً آخر."
)
# صفحة سطح المكتب تضمّن الفيديو المطلوب أول شريحة خلاصة؛ صفحة
# الجوال قشرة بلا MP4 لبعض الفيديوهات (مثبت 2026-12-20).
_DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def _fetch_kwai_page(url: str, is_canceled: CancelFn,
                     user_agent: str = _DESKTOP_UA) -> Page:
    canonical = parsers.kwai_canonical_url(url)
    if not canonical:
        raise UserError("رابط كواي هذا غير مدعوم؛ الصق رابط فيديو عام من كواي.")
    try:
        return fetch_page(canonical, parsers.is_kwai_host, "كواي",
                          user_agent=user_agent, is_canceled=is_canceled)
    except RedirectBlockedError:
        # رابط قصير حوّل خارج كواي (متجر/تطبيق): لا فيديو محدداً فيه
        raise DefinitiveError(_KWAI_NO_VIDEO) from None


def resolve_kwai(url: str, is_canceled: CancelFn) -> Resolved:
    """كواي: MP4 الفيديو المطلوب بمطابقة معرّفه (نسخة واحدة).

    سطح المكتب أولاً ثم الجوال؛ خلاصة مقترحات فقط تعني أن الفيديو
    غير معروض لمنطقة الاتصال، فلا يُنزَّل مقترح مكانه أبداً.
    """
    related_only = False
    for user_agent in (_DESKTOP_UA, BROWSER_UA):
        page = _fetch_kwai_page(url, is_canceled, user_agent)
        video_id = parsers.kwai_video_id(page.final_url) \
            or parsers.kwai_video_id(url)
        candidate = parsers.parse_kwai_video(page.html, video_id)
        if candidate is not None:
            return Resolved(
                candidate, page.final_url,
                f"Kwai-{video_id or 'video'}", "كواي",
                title=parsers.parse_kwai_title(page.html, video_id),
                thumbnail=parsers.parse_kwai_thumbnail(page.html, video_id),
            )
        if parsers.kwai_related_only(page.html, video_id):
            related_only = True
    raise DefinitiveError(
        _KWAI_RELATED_ONLY if related_only else _KWAI_NO_VIDEO)


# --------------------------------------------------------------- Bilibili
#
# صفحة المشاهدة ترد 412 على yt-dlp من مراكز البيانات (مثبت 2026-12-25)،
# فواجهة بيليبيلي العامة المجهولة هي الأساس: view للعنوان/المصغّر/الأجزاء
# وplayurl (fnval=1) لMP4 تقدمي واحد بدرجة qn، بلا كوكيز ولا تسجيل دخول.
# User-Agent متصفح على api.bilibili.com يثير 412 أيضاً (مثبت)، فنعرّف
# بأنفسنا بصدق. الأنمي/المدفوع/المقيد منطقة/تسجيل الدخول رسائل حاسمة.

_BILI_UA = "nazzilha-web/1.0"
_BILI_QN = {"best": 80, "1080": 80, "720": 64, "360": 16, "mp3": 16}
_BILI_QN_LABEL = {80: "1080p", 64: "720p", 32: "480p", 16: "360p"}
_BILI_BLOCKED = (
    "بيليبيلي حجب طلب خادم الويب (حماية ضد الروبوتات)، فما قدرنا "
    "ننزّل هالفيديو من الويب حالياً. جرّبه بتطبيق «نزّلها» على هاتفك، "
    "أو رابط فيديو عاماً آخر."
)


def _bilibili_api(path: str, referer: str, is_canceled: CancelFn) -> dict:
    resource = fetch_resource(
        "https://api.bilibili.com" + path,
        lambda h: h == "api.bilibili.com", "بيليبيلي",
        user_agent=_BILI_UA, referer=referer, accept="application/json",
        is_canceled=is_canceled,
    )
    if resource.status in (403, 412):
        raise DefinitiveError(_BILI_BLOCKED)
    if resource.status != 200:
        raise UserError("بيليبيلي رد بخطأ، حاول مرة أخرى بعد قليل.")
    try:
        data = json.loads(resource.text)
    except ValueError:
        raise UserError("بيليبيلي رد ببيانات غير مفهومة، حاول مرة أخرى.") from None
    if not isinstance(data, dict):
        raise UserError("بيليبيلي رد ببيانات غير مفهومة، حاول مرة أخرى.")
    code = data.get("code")
    if code == 0 and isinstance(data.get("data"), dict):
        return data["data"]
    if code == -404:
        raise DefinitiveError(
            "هالفيديو على بيليبيلي غير متاح من بلد الخادم أو محذوف، "
            "فلا يمكن تحميله من الويب. تأكد من الرابط أو جرّب فيديو عاماً آخر."
        )
    if code == -403:
        raise DefinitiveError(
            "بيليبيلي طلب تسجيل الدخول لهذا المحتوى أو هو خاص، "
            "فلا يمكن تحميله مباشرة دون حساب."
        )
    if code in (-352, -412, -509):
        raise DefinitiveError(_BILI_BLOCKED)
    if code == -400:
        raise DefinitiveError(
            "رابط بيليبيلي هذا غير صالح؛ الصق رابط فيديو عام "
            "(مثل bilibili.com/video/BV…)."
        )
    raise UserError("تعذر جلب بيانات الفيديو من بيليبيلي، حاول مرة أخرى بعد قليل.")


def _bilibili_resolve_short(url: str, is_canceled: CancelFn) -> str:
    """b23.tv -> رابط فيديو www؛ التتبع داخل مضيفات بيليبيلي فقط."""
    resource = fetch_resource(
        url, parsers.is_bilibili_host, "بيليبيلي",
        user_agent=_BILI_UA, is_canceled=is_canceled,
    )
    canonical = parsers.bilibili_canonical_url(resource.final_url)
    if canonical:
        # ?p= قد يكون في رابط المشاركة القصير نفسه لا في الوجهة
        part = parsers.bilibili_part(url)
        if part > 1 and "?p=" not in canonical:
            canonical += f"?p={part}"
        return canonical
    kind = parsers.bilibili_kind(resource.final_url)
    if kind == "bangumi":
        raise DefinitiveError(_BILI_BANGUMI)
    if kind == "cheese":
        raise DefinitiveError(_BILI_CHEESE)
    raise DefinitiveError(
        "رابط b23.tv هذا لا يشير إلى فيديو عام محدد على بيليبيلي؛ "
        "الصق رابط الفيديو نفسه."
    )


_BILI_BANGUMI = (
    "هذا رابط أنمي/مسلسل (bangumi) على بيليبيلي، وغالباً مقيد بمنطقة "
    "أو اشتراك، فلا يمكن تحميله مباشرة. الصق رابط فيديو عام "
    "(مثل bilibili.com/video/BV…)."
)
_BILI_CHEESE = (
    "هذا رابط دورة مدفوعة على بيليبيلي، فلا يمكن تحميلها دون شراء. "
    "الصق رابط فيديو عام (مثل bilibili.com/video/BV…)."
)


def bilibili_definitive(url: str) -> str | None:
    """رسالة حاسمة لأشكال بيليبيلي غير المدعومة، أو None للفيديو/القصير."""
    kind = parsers.bilibili_kind(url)
    if kind == "bangumi":
        return _BILI_BANGUMI
    if kind == "cheese":
        return _BILI_CHEESE
    if kind == "live":
        return (
            "روابط بيليبيلي المدعومة هي الفيديوهات العامة المسجلة، "
            "لا البث المباشر. الصق رابط فيديو عام."
        )
    if kind == "other":
        return (
            "روابط بيليبيلي المدعومة هي الفيديوهات العامة "
            "(مثل bilibili.com/video/BV… أو b23.tv/…)، "
            "لا الحسابات أو الصفحات العامة."
        )
    return None


def _bilibili_view(url: str, is_canceled: CancelFn) -> tuple[str, dict, dict, int]:
    """(الرابط القانوني، بيانات view، الجزء المطلوب، رقم الجزء)."""
    if parsers.bilibili_kind(url) == "short":
        url = _bilibili_resolve_short(url, is_canceled)
    canonical = parsers.bilibili_canonical_url(url)
    found = parsers.bilibili_video_id(url)
    if not canonical or not found:
        raise DefinitiveError(bilibili_definitive(url) or _BILI_BLOCKED)
    kind, video_id = found
    query = f"bvid={video_id}" if kind == "bvid" else f"aid={video_id}"
    data = _bilibili_api(
        f"/x/web-interface/view?{query}", canonical, is_canceled)
    redirect = data.get("redirect_url") or ""
    if isinstance(redirect, str) and "/bangumi/" in redirect:
        raise DefinitiveError(_BILI_BANGUMI)
    rights = data.get("rights") if isinstance(data.get("rights"), dict) else {}
    if (rights.get("pay") or rights.get("ugc_pay") or rights.get("arc_pay")) \
            and not rights.get("free_watch"):
        raise DefinitiveError(
            "هذا الفيديو على بيليبيلي مدفوع/للمشتركين، فلا يمكن تحميله "
            "مباشرة دون شراء أو اشتراك."
        )
    if rights.get("is_stein_gate"):
        raise DefinitiveError(
            "هذا فيديو تفاعلي متفرع على بيليبيلي، فلا يمكن تحميله "
            "كملف واحد. الصق رابط فيديو عام عادي."
        )
    pages = [p for p in (data.get("pages") or []) if isinstance(p, dict)]
    part_no = parsers.bilibili_part(url)
    if pages and part_no > len(pages):
        raise DefinitiveError(
            f"هذا الفيديو على بيليبيلي فيه {len(pages)} أجزاء فقط، "
            f"فالجزء {part_no} غير موجود. جرّب ?p= برقم أصغر."
        )
    page = pages[part_no - 1] if pages else {}
    return canonical, data, page, part_no


def _bilibili_playurl(canonical: str, data: dict, page: dict, quality: str,
                      is_canceled: CancelFn) -> tuple[parsers.Candidate, int]:
    bvid = data.get("bvid")
    cid = page.get("cid") or data.get("cid")
    if not bvid or not cid:
        raise UserError("بيليبيلي لم يعرض ملف تحميل لهذا الفيديو.")
    qn = _BILI_QN.get(quality, 80)
    play = _bilibili_api(
        f"/x/player/playurl?bvid={bvid}&cid={cid}&qn={qn}&fnval=1&fourk=1",
        canonical, is_canceled)
    durl = [d for d in (play.get("durl") or []) if isinstance(d, dict)]
    urls: list[str] = []
    size = 0
    for entry in durl:
        for key in ("url",):
            if isinstance(entry.get(key), str):
                urls.append(entry[key])
        for backup in entry.get("backup_url") or []:
            if isinstance(backup, str):
                urls.append(backup)
        if isinstance(entry.get("size"), int):
            size += entry["size"]
    # مقاطع durl المتعددة ملف واحد مجزأ: لا نلصقها بصمت، أول مقطع كامل
    # فقط إن كان وحده؛ التجزئة نادرة في fnval=1 وتُقال صراحة.
    if len(durl) > 1:
        raise UserError(
            "بيليبيلي عرض هالفيديو مجزأً لملفات عدة، فما قدرنا نجهّزه "
            "ملفاً واحداً من الويب. جرّب جودة أدنى أو فيديو آخر."
        )
    allowed = [u for u in urls if parsers.is_allowed_bilibili_media(u)]
    # مرآة Akamai أثبتت العمل من مراكز البيانات بينما bilivideo.com
    # ردت 403 حياً 2026-12-25، فنفضّلها إن عرضتها الواجهة (url/backup).
    allowed.sort(key=lambda u: 0 if ".akamaized.net/" in u else 1)
    if not allowed:
        raise DefinitiveError(
            "بيليبيلي لم يعرض ملف تحميل عاماً لهذا الفيديو؛ قد يحتاج "
            "تسجيل دخول أو اشتراكاً، أو مقيداً بمنطقة الخادم."
        )
    dimension = page.get("dimension") if isinstance(page.get("dimension"), dict) else {}
    width = dimension.get("width") if isinstance(dimension.get("width"), int) else 0
    height = dimension.get("height") if isinstance(dimension.get("height"), int) else 0
    if dimension.get("rotate") in (90, 270):
        width, height = height, width
    actual_qn = play.get("quality") if isinstance(play.get("quality"), int) else qn
    return parsers.Candidate(allowed[0], width, height, size=size), actual_qn


def resolve_bilibili(url: str, quality: str, is_canceled: CancelFn) -> Resolved:
    """بيليبيلي: MP4 تقدمي من الواجهة العامة بدرجة الجودة، جزء واحد فقط."""
    canonical, data, page, part_no = _bilibili_view(url, is_canceled)
    candidate, actual_qn = _bilibili_playurl(
        canonical, data, page, quality, is_canceled)
    pages = data.get("pages") or []
    title = data.get("title") if isinstance(data.get("title"), str) else None
    if len(pages) > 1:
        part_name = page.get("part") if isinstance(page.get("part"), str) else ""
        title = f"{title or 'Bilibili'} p{part_no:02d} {part_name}".strip()
    thumb = data.get("pic") if isinstance(data.get("pic"), str) else None
    if thumb and thumb.startswith("http://"):
        thumb = "https://" + thumb[len("http://"):]
    if thumb and not parsers.is_allowed_bilibili_thumbnail(thumb):
        thumb = None
    duration = page.get("duration") or data.get("duration")
    note = ""
    requested_qn = _BILI_QN.get(quality, 80)
    if quality in ("best", "1080") and actual_qn < requested_qn:
        note = (
            f"بيليبيلي أعطى {_BILI_QN_LABEL.get(actual_qn, 'جودة أدنى')} "
            "كحد أقصى دون تسجيل دخول، فهذا أعلى ما هو متاح عاماً."
        )
    return Resolved(
        candidate, canonical,
        f"Bilibili-{data.get('bvid') or 'video'}"
        + (f"-p{part_no}" if len(pages) > 1 else ""),
        "بيليبيلي", title=title, thumbnail=thumb,
        duration=float(duration) if isinstance(duration, (int, float)) else None,
        note=note,
    )


# --------------------------------------------------------------- Tumblr

_TUMBLR_NO_VIDEO = (
    "ما لقيت فيديو مستضافاً على تمبلر في هالمنشور. قد يكون صورة أو "
    "نصاً أو خاصاً/محذوفاً؛ الصق رابط منشور فيديو عام على تمبلر."
)


def resolve_tumblr(url: str, is_canceled: CancelFn) -> Resolved:
    """تمبلر: og:video المستضاف من صفحة www (نسخة MP4 واحدة)."""
    canonical = parsers.tumblr_canonical_url(url)
    found = parsers.tumblr_post(url)
    if not canonical or not found:
        raise DefinitiveError(
            "روابط تمبلر المدعومة هي منشورات الفيديو العامة "
            "(مثل tumblr.com/<blog>/<id>)، لا الحسابات أو الخلاصات."
        )
    blog, post_id = found
    try:
        page = fetch_page(
            canonical, parsers.is_tumblr_host, "تمبلر",
            user_agent=_DESKTOP_UA, is_canceled=is_canceled)
    except RedirectBlockedError:
        raise DefinitiveError(_TUMBLR_NO_VIDEO) from None
    parsed = parsers.parse_tumblr_page(page.html)
    candidate = parsed["candidate"]
    if candidate is None:
        if parsed["external"]:
            raise DefinitiveError(
                f"فيديو هالمنشور على تمبلر مضمّن من {parsed['external']} "
                "وليس مستضافاً على تمبلر؛ الصق رابط الفيديو الأصلي من "
                "مصدره ومننزّله من هناك."
            )
        raise DefinitiveError(_TUMBLR_NO_VIDEO)
    return Resolved(
        candidate, page.final_url, f"Tumblr-{blog}-{post_id}", "تمبلر",
        title=parsed["title"], thumbnail=parsed["thumbnail"],
        note="تمبلر يعطي نسخة MP4 واحدة بجودتها المنشورة.",
    )


_BLOCK_MESSAGES = {
    "password": "هذا الفيديو محمي بكلمة سر على {platform}، فلا يمكن تحميله.",
    "private": "هذا الفيديو خاص على {platform}، فلا يمكن تحميله.",
    "domain": (
        "صاحب الفيديو قيّد تشغيله على مواقع محددة على {platform}، "
        "فلا يمكن تحميله من هنا."
    ),
    "geo": "هذا الفيديو محجوب جغرافياً على {platform} في بلد الخادم، فلا يمكن تحميله.",
    "blocked": "هذا الفيديو محجوب على {platform}، فلا يمكن تحميله.",
}


def _vimeo_config(url: str, is_canceled: CancelFn) -> tuple[dict, dict, str]:
    """(إعدادات محلّلة، كوكيز، رابط المشغّل) عبر مشغّل فيميو المضمّن.

    yt-dlp المجهول محجوب عند فيميو («web client only works when
    logged-in»)، لكن صفحة المشغّل ثم /config بالكوكيز والمرجع تعطي
    الملفات للفيديوهات العامة القابلة للتضمين (مثبت 2026-12-19).
    403 من /config يعني غالباً خاصاً/مقيد النطاق أو حجب مركز بيانات.
    """
    video_id = parsers.vimeo_video_id(url)
    if not video_id:
        raise UserError("رابط فيميو هذا غير مدعوم؛ الصق رابط فيديو عام من فيميو.")
    hash_part = parsers.vimeo_hash(url)
    suffix = f"?h={hash_part}" if hash_part else ""
    player_url = f"https://player.vimeo.com/video/{video_id}{suffix}"
    watch_url = f"https://vimeo.com/{video_id}"
    page = fetch_resource(player_url, parsers.is_vimeo_host, "فيميو",
                          referer=watch_url, is_canceled=is_canceled)
    if page.status == 404:
        raise DefinitiveError("فيديو فيميو غير موجود أو خاص، فلا يمكن تحميله.")
    config_res = fetch_resource(
        f"https://player.vimeo.com/video/{video_id}/config{suffix}",
        parsers.is_vimeo_host, "فيميو",
        referer=player_url, cookies=page.cookies,
        accept="application/json", is_canceled=is_canceled,
    )
    if config_res.status == 404:
        raise DefinitiveError("فيديو فيميو غير موجود أو خاص، فلا يمكن تحميله.")
    if config_res.status in (401, 403):
        raise UserError(
            "فيميو رفض إعطاء ملفات هذا الفيديو (HTTP "
            f"{config_res.status})؛ قد يكون خاصاً أو محمياً أو مقيداً "
            "بنطاق مواقع محددة، أو أن فيميو يحجب خادم التحميل. جرّب "
            "فيديو فيميو عاماً آخر."
        )
    if config_res.status < 200 or config_res.status >= 300:
        raise UserError(
            f"فيميو رد بخطأ (HTTP {config_res.status}). حاول مرة أخرى بعد قليل."
        )
    try:
        config = json.loads(config_res.text)
    except ValueError:
        raise UserError("تعذر قراءة بيانات فيديو فيميو، حاول مرة أخرى بعد قليل.") \
            from None
    return parsers.parse_vimeo_config(config), config_res.cookies, player_url


def resolve_vimeo(url: str, quality: str, is_canceled: CancelFn) -> Resolved:
    parsed, cookies, player_url = _vimeo_config(url, is_canceled)
    video_id = parsers.vimeo_video_id(url) or "video"
    stem = f"Vimeo-{video_id}"
    if parsed["progressive"]:
        chosen = parsers.select_candidate(
            parsed["progressive"], QUALITY_TIERS.get(quality, 0),
            quality == "mp3",
        )
        assert chosen is not None
        return Resolved(chosen, player_url, stem, "فيميو",
                        title=parsed["title"], duration=parsed["duration"])
    if parsed["hls_url"]:
        headers = {"Referer": player_url}
        cookie = _cookie_header(cookies)
        if cookie:
            headers["Cookie"] = cookie
        return Resolved(None, player_url, stem, "فيميو",
                        hls_url=parsed["hls_url"], http_headers=headers,
                        title=parsed["title"], duration=parsed["duration"])
    if parsed["error_kind"]:
        raise DefinitiveError(
            _BLOCK_MESSAGES[parsed["error_kind"]].format(platform="فيميو"))
    raise UserError(
        "ما لقيت ملفات تحميل لهذا الفيديو على فيميو؛ قد يكون مقيداً "
        "أو غير قابل للتضمين. جرّب فيديو فيميو عاماً آخر."
    )


def _dailymotion_metadata(
    url: str, is_canceled: CancelFn,
) -> tuple[dict, dict, str]:
    """(بيانات وصفية محلّلة، كوكيز، رابط التضمين) من مشغّل ديلي موشن.

    yt-dlp يحتاج بصمة متصفح عند ديلي موشن وقائمة HLS ترد 403 من
    مراكز البيانات غالباً، لكن صفحة التضمين ثم /player/metadata
    بالكوكيز والمرجع تعطي العنوان والمدة وقائمة HLS الرئيسية
    (مثبت 2026-12-19). 403 صريح يُقال كما هو، لا فشل صامت.
    """
    video_id = parsers.dailymotion_video_id(url)
    if not video_id:
        raise UserError(
            "رابط ديلي موشن هذا غير مدعوم؛ الصق رابط فيديو عام من ديلي موشن.")
    embed_url = f"https://www.dailymotion.com/embed/video/{video_id}"
    watch_url = f"https://www.dailymotion.com/video/{video_id}"
    page = fetch_resource(embed_url, parsers.is_dailymotion_host,
                          "ديلي موشن", referer=watch_url,
                          is_canceled=is_canceled)
    if page.status == 404:
        raise DefinitiveError(
            "فيديو ديلي موشن غير موجود أو خاص، فلا يمكن تحميله.")
    meta_res = fetch_resource(
        f"https://www.dailymotion.com/player/metadata/video/{video_id}",
        parsers.is_dailymotion_host, "ديلي موشن",
        referer=embed_url, cookies=page.cookies,
        accept="application/json", is_canceled=is_canceled,
    )
    if meta_res.status == 404:
        raise DefinitiveError(
            "فيديو ديلي موشن غير موجود أو خاص، فلا يمكن تحميله.")
    if meta_res.status in (401, 403):
        raise UserError(
            "ديلي موشن رفض إعطاء بيانات هذا الفيديو (HTTP "
            f"{meta_res.status})؛ ديلي موشن يحجب خوادم مراكز البيانات "
            "غالباً، أو أن الفيديو خاص/محجوب. جرّب مرة أخرى بعد قليل "
            "أو فيديو عاماً آخر."
        )
    if meta_res.status < 200 or meta_res.status >= 300:
        raise UserError(
            f"ديلي موشن رد بخطأ (HTTP {meta_res.status}). "
            "حاول مرة أخرى بعد قليل."
        )
    try:
        meta = json.loads(meta_res.text)
    except ValueError:
        raise UserError(
            "تعذر قراءة بيانات فيديو ديلي موشن، حاول مرة أخرى بعد قليل."
        ) from None
    return parsers.parse_dailymotion_metadata(meta), meta_res.cookies, embed_url


def resolve_dailymotion(url: str, is_canceled: CancelFn) -> Resolved:
    parsed, cookies, embed_url = _dailymotion_metadata(url, is_canceled)
    video_id = parsers.dailymotion_video_id(url) or "video"
    if parsed["master_url"]:
        headers = {"Referer": embed_url}
        cookie = _cookie_header(cookies)
        if cookie:
            headers["Cookie"] = cookie
        return Resolved(None, embed_url, f"Dailymotion-{video_id}",
                        "ديلي موشن", hls_url=parsed["master_url"],
                        http_headers=headers, title=parsed["title"],
                        duration=parsed["duration"])
    if parsed["error_kind"]:
        raise DefinitiveError(
            _BLOCK_MESSAGES[parsed["error_kind"]].format(
                platform="ديلي موشن"))
    raise UserError(
        "ما لقيت ملفات تحميل لهذا الفيديو على ديلي موشن؛ قد يكون "
        "خاصاً أو محجوباً جغرافياً أو محمياً. جرّب فيديو عاماً آخر."
    )


# ------------------------------------------------------------------ preview

def native_preview(url: str) -> dict:
    """معاينة من صفحة المنصة أو بيانات مشغّلها؛ الغائب يبقى None، لا اختراع."""
    if parsers.is_bilibili_url(url):
        resolved = resolve_bilibili(url, "best", lambda: False)
        return {
            "platform": "بيليبيلي",
            "title": resolved.title,
            "thumbnail": resolved.thumbnail,
            "duration": resolved.duration,
            "approx_size": resolved.candidate.size or None
            if resolved.candidate else None,
        }
    if parsers.is_tumblr_url(url):
        resolved = resolve_tumblr(url, lambda: False)
        return {
            "platform": "تمبلر",
            "title": resolved.title,
            "thumbnail": resolved.thumbnail,
            "duration": None,
            "approx_size": None,
        }
    if parsers.is_pinterest_url(url):
        resolved = resolve_pinterest(url, "best", lambda: False)
        thumbnail = resolved.thumbnail
        if resolved.images:
            thumbnail = thumbnail or resolved.images[0].url
        return {
            "platform": "بينترست",
            "title": resolved.title,
            "thumbnail": thumbnail,
            "duration": resolved.duration,
            "approx_size": None,
            "kind": resolved.kind,
            "count": len(resolved.images) if resolved.images else 1,
        }
    if parsers.is_reddit_url(url):
        resolved = resolve_reddit(url, "best", lambda: False)
        thumbnail = resolved.thumbnail or (
            resolved.images[0].url if resolved.images else None)
        return {
            "platform": "ريديت",
            "title": resolved.title,
            "thumbnail": thumbnail,
            "duration": resolved.duration,
            "approx_size": None,
            "kind": resolved.kind,
            "count": len(resolved.images) if resolved.images else 1,
        }
    if parsers.is_kwai_url(url):
        resolved = resolve_kwai(url, lambda: False)
        return {
            "platform": "كواي",
            "title": resolved.title,
            "thumbnail": resolved.thumbnail,
            "duration": None,
            "approx_size": None,
        }
    if parsers.is_vimeo_url(url):
        parsed, _cookies, _player = _vimeo_config(url, lambda: False)
        if not parsed["progressive"] and not parsed["hls_url"] \
                and parsed["error_kind"]:
            raise DefinitiveError(
                _BLOCK_MESSAGES[parsed["error_kind"]].format(
                    platform="فيميو"))
        return {
            "platform": "فيميو",
            "title": parsed["title"],
            "thumbnail": parsed["thumbnail"],
            "duration": parsed["duration"],
            "approx_size": None,
        }
    if parsers.is_dailymotion_url(url):
        parsed, _cookies, _embed = _dailymotion_metadata(url, lambda: False)
        if not parsed["master_url"] and parsed["error_kind"]:
            raise DefinitiveError(
                _BLOCK_MESSAGES[parsed["error_kind"]].format(
                    platform="ديلي موشن"))
        return {
            "platform": "ديلي موشن",
            "title": parsed["title"],
            "thumbnail": parsed["thumbnail"],
            "duration": parsed["duration"],
            "approx_size": None,
        }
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
    if parsers.instagram_kind(url) in ("story", "highlight"):
        # محاولة الضيف نفسها كالتحميل: مصغّر الستوري الحقيقي (غلاف
        # الفيديو/الصورة نفسها) وعدد العناصر وتفصيلها، ولا مصغّر من
        # og:image أبداً (صورة الحساب الشخصية لا المحتوى). بلا وسائط:
        # خطأ حاسم صريح فتنهي الواجهة عنصر الانتظار فوراً.
        kind = parsers.instagram_kind(url)
        guest = _guest_instagram_story_media(url, "best", lambda: False)
        if guest is not None and guest["items"]:
            items = guest["items"]
            thumbnail = next(
                (i.get("thumbnail") for i in items
                 if i.get("thumbnail")), None)
            sizes = [i["candidate"].size for i in items]
            approx_size = sum(sizes) if sizes and all(sizes) else None
            duration = items[0].get("duration") \
                if len(items) == 1 else None
        else:
            page = _fetch_instagram_story_page(url, lambda: False)
            media = parsers.parse_instagram_story_media(page.html)
            items = media["items"]
            if not items:
                raise DefinitiveError(instagram_story_message(kind))
            thumbnail = media["thumbnail"]
            approx_size = None
            duration = None
        image_count = sum(1 for i in items if i["kind"] == "image")
        video_count = len(items) - image_count
        username = parsers.instagram_username(url)
        title = ("هايلايت إنستغرام" if kind == "highlight"
                 else "ستوري إنستغرام"
                 + (f" @{username}" if username else ""))
        return {
            "platform": "إنستغرام",
            "title": title,
            "thumbnail": thumbnail,
            "duration": duration,
            "approx_size": approx_size,
            "kind": ("gallery" if len(items) > 1
                     else items[0]["kind"]),
            "count": len(items),
            "image_count": image_count,
            "video_count": video_count,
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
    kind, count = "video", 1
    image_count = video_count = 0
    if platform == "إنستغرام" and parsers.instagram_kind(url) == "p":
        media = parsers.parse_instagram_media(page.html)
        if media["carousel"] and media["items"]:
            # كاروسيل ولو مختلطاً: العدد الكلي وتفصيله صورة/فيديو
            count = len(media["items"])
            image_count = sum(1 for i in media["items"]
                              if i["kind"] == "image")
            video_count = count - image_count
            kind = "gallery" if count > 1 else (
                "image" if image_count else "video")
            first_image = next(
                (i["candidate"].url for i in media["items"]
                 if i["kind"] == "image"), None)
            thumbnail = thumbnail or first_image
        elif not _instagram_video_markers(page.html):
            images = [i["candidate"] for i in media["items"]
                      if i["kind"] == "image"]
            if images:
                count = len(images)
                image_count = count
                kind = "gallery" if count > 1 else "image"
                thumbnail = thumbnail or images[0].url
    return {
        "platform": platform,
        "title": title,
        "thumbnail": thumbnail,
        "duration": None,
        "approx_size": None,
        "kind": kind,
        "count": count,
        "image_count": image_count,
        "video_count": video_count,
    }


# ------------------------------------------------------------- direct file

def _allowed_media_url(url: str) -> bool:
    return (
        parsers.is_allowed_cdn_mp4(url)
        or parsers.is_allowed_snap_media(url)
        or parsers.is_allowed_likee_media(url)
        or parsers.is_allowed_kwai_media(url)
        or parsers.is_allowed_vimeo_media(url)
        or parsers.is_allowed_pinterest_media(url)
        or parsers.is_allowed_reddit_media(url)
        or parsers.is_allowed_bilibili_media(url)
        or parsers.is_allowed_tumblr_media(url)
    )


def _allowed_image_url(url: str) -> bool:
    return (
        parsers.is_allowed_cdn_image(url)
        or parsers.is_allowed_pinterest_image(url)
        or parsers.is_allowed_reddit_image(url)
    )


def download_image(
    candidate: parsers.Candidate,
    referer: str,
    dest: Path,
    platform_ar: str,
    on_progress: ProgressFn,
    is_canceled: CancelFn,
    deadline: float,
) -> Path:
    """تنزيل صورة من CDN مسموح فقط، بإلغاء وسقف حجم ومهلة واستئناف.

    إعادة التوجيه يدوية وتبقى داخل قوائم سماح الصور، وفحص SSRF لكل
    وجهة. الانقطاع منتصف الصورة (IncompleteRead لوحظ فعلياً على
    i.pinimg.com) يُستأنف بـRange من حيث توقف حتى يكتمل الطول
    المعلن، بحد محاولات متعثرة؛ صورة ناقصة لا تُسلَّم أبداً.
    """
    if not _allowed_image_url(candidate.url):
        raise UserError(
            "رابط صورة المنصة غير صالح، أوقفت التحميل حفاظاً على الأمان."
        )
    current = candidate.url
    done = 0
    total = 0
    redirects = 0
    attempts = 0
    stalled = 0
    with dest.open("wb") as out:
        while True:
            if is_canceled():
                raise CanceledError()
            if time.monotonic() > deadline:
                raise UserError("تجاوزت المهمة مهلتها القصوى فأُوقفت.")
            if total and done >= total:
                break
            attempts += 1
            if attempts > 40 or stalled >= 8:
                raise UserError(
                    f"تعذر إكمال تحميل الصورة من خادم {platform_ar}؛ "
                    "الاتصال ينقطع، حاول مرة أخرى بعد قليل."
                )
            done_before = done
            assert_cdn_url_public(current)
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
                    f"تعذر تحميل الصورة من خادم {platform_ar}، "
                    "حاول مرة أخرى بعد قليل."
                ) from None
            clean_eof = False
            with response:
                code = response.getcode() or 0
                if code in _REDIRECT_CODES:
                    location = response.headers.get("Location")
                    redirects += 1
                    if not location or redirects > 6:
                        raise UserError(
                            f"حوّل خادم {platform_ar} الصورة مرات كثيرة "
                            "دون الوصول إليها."
                        )
                    nxt = urljoin(current, location)
                    if not _allowed_image_url(nxt):
                        raise UserError(
                            "حوّل خادم المنصة الصورة إلى مكان غير متوقع، "
                            "فأوقفت التحميل حفاظاً على الأمان."
                        )
                    current = nxt
                    continue
                if code == 416 and total and done >= total:
                    break
                if code < 200 or code >= 300:
                    raise UserError(
                        f"تعذر تحميل الصورة من خادم {platform_ar} "
                        f"(HTTP {code})، حاول مرة أخرى بعد قليل."
                    )
                if done and code == 200:
                    out.seek(0)
                    out.truncate()
                    done = 0
                if code == 206:
                    range_match = re.match(
                        r"bytes (\d+)-(\d+)/(\d+|\*)",
                        response.headers.get("Content-Range") or "",
                    )
                    if not range_match or int(range_match.group(1)) != done:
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
                        "حجم الصورة أكبر من الحد المسموح "
                        f"({SETTINGS.max_file_bytes // (1024*1024)}MB)."
                    )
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
                                "حجم الصورة أكبر من الحد المسموح "
                                f"({SETTINGS.max_file_bytes // (1024*1024)}MB)."
                            )
                        out.write(chunk)
                        if total:
                            on_progress(min(99.0, done * 100.0 / total),
                                        "جارٍ تحميل الصورة…")
                except http.client.IncompleteRead as exc:
                    if exc.partial:
                        done += len(exc.partial)
                        out.write(exc.partial)
                except (TimeoutError, OSError, http.client.HTTPException):
                    pass
            if not total and clean_eof:
                break
            stalled = stalled + 1 if done == done_before else 0
            if done < total or not clean_eof:
                time.sleep(0.3)
    if done == 0:
        raise UserError(f"وصلت صورة فارغة من خادم {platform_ar}، حاول مرة أخرى.")
    if total and done < total:
        raise UserError(
            f"تعذر إكمال تحميل الصورة من خادم {platform_ar}، حاول مرة أخرى.")
    return dest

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
            if platform_ar == "بيليبيلي":
                # CDN بيليبيلي يرفض الطلب بلا Range والمفتوح النهاية
                # (403 مثبت حياً): شرائح مغلقة 10MB كما يفعل yt-dlp.
                headers["Range"] = f"bytes={done}-{done + 10 * 1024 * 1024 - 1}"
            elif done:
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


# ------------------------------------------------------- Pinterest / Reddit

_PINTEREST_BOARD_MSG = (
    "هذا رابط لوحة أو حساب بينترست، لا دبوس محدد. افتح الدبوس نفسه "
    "والصق رابطه (مثل pinterest.com/pin/…)."
)
_REDDIT_BLOCKED_MSG = (
    "Reddit يحجب خادم الويب حالياً، جرّب تطبيق نزّلها على أندرويد "
    "أو رابطاً آخر."
)


def _pinterest_pin_data(pin_id: str, is_canceled: CancelFn) -> dict:
    """بيانات الدبوس من PinResource المجهول (المثبت 2026-12-19).

    الترويسة X-Pinterest-PWS-Handler شرط عملي (بدونها 403). كل إعادة
    توجيه داخل مضيفات بينترست فقط وفحص SSRF لكل قفزة (fetch_resource).
    """
    from urllib.parse import quote

    payload = {"options": {"id": pin_id,
                           "field_set_key": "unauth_react_main_pin"}}
    api_url = ("https://www.pinterest.com/resource/PinResource/get/?data="
               + quote(json.dumps(payload)))
    pin_url = f"https://www.pinterest.com/pin/{pin_id}/"
    res = fetch_resource(
        api_url, parsers.is_pinterest_host, "بينترست",
        referer=pin_url, accept="application/json",
        is_canceled=is_canceled,
        extra_headers={"X-Pinterest-PWS-Handler": "www/[username].js",
                       "X-Requested-With": "XMLHttpRequest"},
    )
    if res.status == 404:
        raise DefinitiveError(
            "دبوس بينترست هذا غير موجود أو خاص/محذوف، فلا يمكن تحميله.")
    if res.status in (401, 403):
        raise UserError(
            "بينترست رفض إعطاء بيانات هذا الدبوس للتحميل المباشر "
            f"(HTTP {res.status})؛ قد يكون خاصاً أو محجوباً عن خوادم "
            "التحميل. جرّب دبوساً عاماً آخر."
        )
    if res.status < 200 or res.status >= 300:
        raise UserError(
            f"بينترست رد بخطأ (HTTP {res.status}). حاول مرة أخرى بعد قليل.")
    try:
        body = json.loads(res.text)
    except ValueError:
        raise UserError("تعذر قراءة بيانات دبوس بينترست، حاول مرة أخرى بعد قليل.") \
            from None
    resource = body.get("resource_response") if isinstance(body, dict) else None
    data = resource.get("data") if isinstance(resource, dict) else None
    if not isinstance(data, dict) or not data:
        raise DefinitiveError(
            "دبوس بينترست هذا غير موجود أو خاص/محذوف، فلا يمكن تحميله.")
    return data


def _resolve_pinterest_pin_id(url: str, is_canceled: CancelFn) -> str:
    pin_id = parsers.pinterest_pin_id(url)
    if pin_id:
        return pin_id
    if parsers.is_pinterest_short_url(url):
        try:
            page = fetch_page(url, parsers.is_pinterest_host, "بينترست",
                              user_agent=BROWSER_UA, is_canceled=is_canceled)
        except RedirectBlockedError:
            raise DefinitiveError(
                "رابط pin.it هذا حوّل إلى خارج بينترست، فأوقفت التحميل "
                "حفاظاً على الأمان. الصق رابط الدبوس نفسه."
            ) from None
        pin_id = parsers.pinterest_pin_id(page.final_url)
        if pin_id:
            return pin_id
        raise DefinitiveError(_PINTEREST_BOARD_MSG)
    raise DefinitiveError(_PINTEREST_BOARD_MSG)


def resolve_pinterest(url: str, quality: str, is_canceled: CancelFn) -> Resolved:
    pin_id = _resolve_pinterest_pin_id(url, is_canceled)
    data = _pinterest_pin_data(pin_id, is_canceled)
    parsed = parsers.parse_pinterest_pin(data)
    stem = f"Pinterest-{pin_id}"
    referer = f"https://www.pinterest.com/pin/{pin_id}/"
    if parsed["kind"] == "video":
        if parsed["video_candidates"]:
            chosen = parsers.select_candidate(
                parsed["video_candidates"], QUALITY_TIERS.get(quality, 0),
                quality == "mp3",
            )
            assert chosen is not None
            return Resolved(chosen, referer, stem, "بينترست",
                            title=parsed["title"],
                            duration=parsed["duration"],
                            thumbnail=parsed["thumbnail"])
        return Resolved(None, referer, stem, "بينترست",
                        hls_url=parsed["hls_url"], title=parsed["title"],
                        duration=parsed["duration"],
                        thumbnail=parsed["thumbnail"])
    if parsed["kind"] in ("image", "gallery"):
        return Resolved(None, referer, stem, "بينترست",
                        title=parsed["title"], kind=parsed["kind"],
                        images=parsed["images"], note=parsed["note"])
    if parsed["kind"] == "embed":
        source = parsed["embed_domain"] or "موقع خارجي"
        raise DefinitiveError(
            f"هذا الدبوس فيديو مضمّن من {source} لا ملف على بينترست؛ "
            "الصق رابط الفيديو الأصلي من مصدره لتحميله."
        )
    raise DefinitiveError(
        "ما لقيت فيديو أو صورة قابلة للتحميل في دبوس بينترست هذا؛ "
        "قد يكون خاصاً أو محذوفاً أو بلا وسائط عامة."
    )


def _reddit_post_data(post_id: str, is_canceled: CancelFn) -> dict:
    """بيانات المنشور من .json المجهول؛ الحجب يُقال صراحة كما هو.

    مراكز البيانات محجوبة عند ريديت غالباً (403 على .json وصفحة دخول
    على old.reddit — مثبت 2026-12-19)، فالرسالة تسمي الحجب وتقترح
    التطبيق بدل فشل غامض أو تجاوز لقيود العمر/الدخول.
    """
    api_url = f"https://www.reddit.com/comments/{post_id}.json?raw_json=1"
    res = fetch_resource(
        api_url, parsers.is_reddit_host, "ريديت",
        referer=f"https://www.reddit.com/comments/{post_id}/",
        accept="application/json", is_canceled=is_canceled,
    )
    if res.status == 404:
        raise DefinitiveError(
            "منشور ريديت هذا غير موجود أو خاص/محذوف، فلا يمكن تحميله.")
    if res.status in (401, 403, 429) or "/login" in res.final_url:
        raise DefinitiveError(_REDDIT_BLOCKED_MSG)
    if res.status < 200 or res.status >= 300:
        raise UserError(
            f"ريديت رد بخطأ (HTTP {res.status}). حاول مرة أخرى بعد قليل.")
    try:
        payload = json.loads(res.text)
    except ValueError:
        # رد HTML (صفحة دخول/حجب) بدل JSON: حجب صريح لا خطأ غامض
        raise DefinitiveError(_REDDIT_BLOCKED_MSG) from None
    post = parsers.extract_reddit_post(payload)
    if post is None:
        raise DefinitiveError(
            "ما لقيت منشور ريديت هذا؛ قد يكون محذوفاً أو خاصاً.")
    return post


def resolve_reddit(url: str, quality: str, is_canceled: CancelFn) -> Resolved:
    video_id = parsers.reddit_video_id(url)
    if video_id:
        # رابط v.redd.it المباشر يرد حتى من مراكز البيانات: HLS بصوت
        # منفصل يُدمج عبر yt-dlp، والجودات تختار المتغير المناسب.
        return Resolved(
            None, url, f"Reddit-{video_id}", "ريديت",
            hls_url=f"https://v.redd.it/{video_id}/HLSPlaylist.m3u8",
        )
    if parsers.is_reddit_direct_image(url):
        name = urlparse(url).path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        return Resolved(
            None, url, f"Reddit-{name or 'image'}", "ريديت", kind="image",
            images=[parsers.Candidate(url, ext=parsers._image_ext(url))],
        )
    post_id = parsers.reddit_post_id(url)
    if not post_id:
        raise DefinitiveError(
            "روابط ريديت المدعومة هي روابط المنشورات العامة "
            "(مثل reddit.com/r/…/comments/…)، لا الحسابات أو المجتمعات."
        )
    parsed = parsers.parse_reddit_post(_reddit_post_data(post_id, is_canceled))
    stem = f"Reddit-{post_id}"
    referer = f"https://www.reddit.com/comments/{post_id}/"
    if parsed["kind"] == "nsfw":
        raise DefinitiveError(
            "هذا المنشور مقيد بالعمر على ريديت، فلا يمكن تحميله دون "
            "تسجيل دخول.")
    if parsed["kind"] == "removed":
        raise DefinitiveError(
            "منشور ريديت هذا محذوف أو أزاله المشرفون، فلا يمكن تحميله.")
    if parsed["kind"] == "video":
        if parsed["hls_url"]:
            return Resolved(None, referer, stem, "ريديت",
                            hls_url=parsed["hls_url"],
                            title=parsed["title"],
                            duration=parsed["duration"],
                            thumbnail=parsed["thumbnail"])
        return Resolved(parsed["fallback"], referer, stem, "ريديت",
                        title=parsed["title"], duration=parsed["duration"],
                        note=("صوت هذا الفيديو منفصل عند ريديت ولم "
                              "تتوفر قائمة دمج، فالملف قد يكون بلا صوت."))
    if parsed["kind"] in ("image", "gallery"):
        return Resolved(None, referer, stem, "ريديت",
                        title=parsed["title"], kind=parsed["kind"],
                        images=parsed["images"])
    if parsed["kind"] == "link":
        source = parsed["link_domain"] or "موقع خارجي"
        raise DefinitiveError(
            f"هذا المنشور رابط إلى {source} لا وسائط على ريديت؛ "
            "الصق رابط المصدر نفسه إن أردت تحميله."
        )
    if parsed["kind"] == "text":
        raise DefinitiveError(
            "هذا المنشور نصي على ريديت ولا يحتوي فيديو أو صورة لتحميلها.")
    raise DefinitiveError(
        "ما لقيت فيديو أو صورة قابلة للتحميل في منشور ريديت هذا؛ "
        "قد يكون خاصاً أو محذوفاً أو مقيداً."
    )
