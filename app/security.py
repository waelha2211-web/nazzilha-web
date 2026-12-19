"""حماية الخدمة العامة: SSRF، حد المعدل، IP العميل، تنظيف الرسائل.

ملاحظة مهمة عن حد SSRF: الروابط الأصلية (إنستغرام/Threads/سناب/لايكي/كواي/فيميو/ديلي موشن) تُجلب يدوياً
هنا مع التحقق من كل إعادة توجيه ومن مضيفات CDN المسموحة. أما yt-dlp فيتولى
الجلب بنفسه، فنتحقق من الرابط الأولي فقط (مخطط/مضيف/DNS عام) ولا نستطيع
اعتراض إعادة توجيهاته الداخلية أو عناوين CDN التي يختارها المستخرج — هذا حد
موثّق، وتخفيفه أن المستخرجات المعروفة تتصل بمضيفات المنصات العامة.
"""
from __future__ import annotations

import ipaddress
import re
import socket
import threading
import time
from collections import defaultdict, deque
from urllib.parse import urlparse

from fastapi import Request

from .config import SETTINGS


class UserError(Exception):
    """خطأ برسالة عربية جاهزة للعرض على المستخدم."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class DefinitiveError(UserError):
    """خطأ حاسم لا تنفع معه طريقة بديلة (منشور صور، غير موجود، بلا فيديو عام)."""


class CanceledError(Exception):
    """أُلغيت المهمة بطلب المستخدم."""


# ---------------------------------------------------------------- SSRF guard

_BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".home", ".lan", ".intranet")


def _host_is_public(host: str) -> bool:
    """يحلّ DNS ويتأكد أن كل العناوين عامة (ليست خاصة/محجوزة/loopback)."""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError):
        return False
    if not infos:
        return False
    for info in infos:
        raw_ip = info[4][0]
        try:
            ip = ipaddress.ip_address(raw_ip)
        except ValueError:
            return False
        # is_global يرفض الخاصة والمحجوزة وloopback وlink-local وmulticast
        if ip.is_global:
            continue
        # استثناء تطويري صريح لنطاق DNS الوهمي 198.18.0.0/15 (بيئات بروكسي)
        if (SETTINGS.ssrf_allow_fake_dns
                and ip in ipaddress.ip_network("198.18.0.0/15")):
            continue
        return False
    return True


def validate_public_url(url: str) -> str:
    """يتحقق من رابط يدخله المستخدم قبل أي جلب. يعيد الرابط منظّفاً أو يرفع UserError."""
    if not url or not isinstance(url, str):
        raise UserError("الصق رابط فيديو أولاً.")
    url = url.strip()
    if len(url) > 4096:
        raise UserError("الرابط طويل جداً، تأكد أنك نسخته كاملاً دون زيادة.")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise UserError("الرابط يجب أن يبدأ بـ http:// أو https://")
    host = (parsed.hostname or "").lower()
    if not host:
        raise UserError("الرابط بلا مضيف واضح، تأكد من نسخه كاملاً.")
    if parsed.username or parsed.password:
        raise UserError("روابط فيها اسم مستخدم أو كلمة سر غير مقبولة.")
    try:
        port = parsed.port
    except ValueError:
        raise UserError("منفذ الرابط غير صالح.")
    if port is not None and port not in (80, 443):
        raise UserError("روابط بمنافذ غير قياسية غير مقبولة.")
    if host in ("localhost",) or host.endswith(_BLOCKED_HOST_SUFFIXES):
        raise UserError("هذا الرابط يشير إلى شبكة داخلية، فلا يمكن تحميله.")
    # مضيف على شكل IP مباشر: يجب أن يكون عاماً
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if not ip.is_global:
            raise UserError("هذا الرابط يشير إلى عنوان داخلي أو محجوز، فلا يمكن تحميله.")
        return url
    if "." not in host:
        raise UserError("الرابط بلا مضيف عام واضح، تأكد من نسخه كاملاً.")
    if not _host_is_public(host):
        raise UserError(
            "تعذر التأكد أن مضيف الرابط عام ومتاح؛ قد يكون داخلياً أو غير موجود."
        )
    return url


def assert_cdn_url_public(url: str) -> None:
    """تحقق إضافي قبل جلب رابط CDN جاء من صفحة منصة (مضيفه مقيّد أصلاً بقائمة سماح)."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host or not _host_is_public(host):
        raise UserError("رابط ملف المنصة غير صالح، أوقفت التحميل حفاظاً على الأمان.")


# ------------------------------------------------------------- client IP

def client_ip(request: Request, trust_proxy: bool) -> str:
    """IP العميل لحد المعدل.

    خلف Render يصل الطلب من بروكسي Render، فالعنوان المباشر هو البروكسي لا
    الزائر؛ عندها فقط (TRUST_PROXY=1) نقرأ X-Forwarded-For. نأخذ آخر قيمة فيه
    لأن البروكسي الموثوق يضيف عنوان العميل الحقيقي في النهاية، بينما القيم
    الأولى قد يزوّرها العميل نفسه. دون TRUST_PROXY نتجاهل الترويسة تماماً
    حتى لا يستطيع أحد تجاوز حد المعدل بترويسة مزيّفة عند التشغيل المباشر.
    """
    if trust_proxy:
        forwarded = request.headers.get("x-forwarded-for", "")
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            candidate = parts[-1]
            try:
                return str(ipaddress.ip_address(candidate))
            except ValueError:
                pass
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


# ------------------------------------------------------------- rate limiting

class RateLimiter:
    """نافذة منزلقة ساعة واحدة لكل IP، في الذاكرة فقط (لا تخزين دائم)."""

    def __init__(self, limit_per_hour: int):
        self.limit = limit_per_hour
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and hits[0] <= now - 3600:
                hits.popleft()
            if len(hits) >= self.limit:
                raise UserError(
                    "وصلت إلى حد الاستخدام لهذه الساعة، جرّب بعد قليل.",
                    status_code=429,
                )
            hits.append(now)


# ------------------------------------------------------------- sanitizing

_URL_RE = re.compile(r"https?://\S+")


def strip_urls(text: str) -> str:
    """يحذف أي رابط من نص تقني حتى لا تتسرب روابط CDN موقعة في الردود أو السجلات."""
    return _URL_RE.sub("[رابط محذوف]", text or "")


_UNSAFE_FILENAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def clean_filename(stem: str, ext: str, fallback: str = "nazzilha-video") -> str:
    """اسم ملف نظيف: يبقي العربية والحروف والأرقام، ويحذف رموز المسارات."""
    name = _UNSAFE_FILENAME_RE.sub(" ", stem or "")
    name = re.sub(r"\s+", " ", name).strip(" .")
    if len(name) > 80:
        name = name[:80].rstrip(" .")
    if not name:
        name = fallback
    ext = re.sub(r"[^A-Za-z0-9]", "", ext or "mp4").lower() or "mp4"
    return f"{name}.{ext}"
