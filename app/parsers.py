"""محلّلات إنستغرام وThreads وسناب شات ولايكي وكواي وفيميو وديلي موشن —
الثلاثة الأولى منقولة من محلّلات أندرويد في ~/workspace/nazzilha-app
(InstagramParser/ThreadsParser/SnapchatParser) بنفس التصنيف وقوائم مضيفات
CDN المسموحة، والبقية على النمط نفسه (صفحة جوال/إعدادات مشغّل/بيانات
وصفية) لأن yt-dlp لا يملك مستخرج كواي، وفيميو وديلي موشن يحجبانه دون
تسجيل دخول أو بصمة متصفح. دوال نصية صرفة قابلة للاختبار.
"""
from __future__ import annotations

import html as html_lib
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse


@dataclass
class Candidate:
    url: str
    width: int = 0
    height: int = 0
    ext: str = ""  # امتداد الصورة إن عُرف (jpg/png/webp/gif)
    size: int = 0  # حجم الملف بالبايت إن أعلنته المنصة، وإلا 0

    @property
    def effective_size(self) -> int:
        """الضلع الأقصر: مقياس «720p» الحقيقي للفيديو العمودي."""
        if self.width > 0 and self.height > 0:
            return min(self.width, self.height)
        return max(self.width, self.height)


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def _path_parts(url: str) -> list[str]:
    try:
        path = urlparse(url).path or ""
    except ValueError:
        return []
    return [p for p in path.split("/") if p]


def _safe(value: str, pattern: str = r"[^A-Za-z0-9_-]") -> str | None:
    cleaned = re.sub(pattern, "", value or "")
    return cleaned or None


# --------------------------------------------------------------- Threads

def is_threads_host(host: str | None) -> bool:
    h = (host or "").lower()
    return (
        h == "threads.com" or h.endswith(".threads.com")
        or h == "threads.net" or h.endswith(".threads.net")
    )


def is_threads_url(url: str) -> bool:
    if urlparse(url).scheme != "https" or not is_threads_host(_host(url)):
        return False
    path = urlparse(url).path or ""
    return (
        path.startswith("/share/") or path.startswith("/t/")
        or (path.startswith("/@") and "/post/" in path)
    )


def threads_post_id(url: str) -> str | None:
    parts = _path_parts(url)
    for i in range(len(parts) - 1):
        if parts[i] in ("post", "t", "share"):
            return _safe(parts[i + 1])
    return None


def threads_username(url: str) -> str | None:
    for part in _path_parts(url):
        if part.startswith("@") and len(part) > 1:
            return _safe(part[1:], r"[^A-Za-z0-9_.-]")
    return None


def threads_looks_like_login_wall(html: str) -> bool:
    h = (html or "").lower()
    return (
        "/accounts/login" in h or '"login"' in h
        or "log in to threads" in h or "تسجيل الدخول" in h
    )


# --------------------------------------------------------------- Instagram

def is_instagram_host(host: str | None) -> bool:
    h = (host or "").lower()
    return h == "instagram.com" or h.endswith(".instagram.com")


_IG_USERNAME_RE = re.compile(r"^[A-Za-z0-9._]{1,30}$")
_IG_MEDIA_ID_RE = re.compile(r"^\d{5,25}$")
_IG_HIGHLIGHT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{5,32}$")


def instagram_kind(url: str) -> str | None:
    """'reel'/'p'/'tv'/'story'/'highlight' أو None.

    الستوري: stories/<username>[/<media_id>]، والهايلايت:
    stories/highlights/<id>. أشكال أخرى (أجزاء زائدة، معرّف غير
    رقمي للستوري، http، مضيف شبيه) لا تُعرف هنا فتقع في رسالة
    الروابط المدعومة الصريحة، لا في تخمين.
    """
    if urlparse(url).scheme != "https" or not is_instagram_host(_host(url)):
        return None
    parts = _path_parts(url)
    if len(parts) < 2:
        return None
    if parts[0] in ("reel", "reels"):
        return "reel"
    if parts[0] in ("p", "tv"):
        return parts[0]
    if parts[0] == "stories":
        if len(parts) == 3 and parts[1] == "highlights" \
                and _IG_HIGHLIGHT_ID_RE.match(parts[2]):
            return "highlight"
        if parts[1] != "highlights" \
                and _IG_USERNAME_RE.match(parts[1]) \
                and parts[1].strip(".") \
                and (len(parts) == 2
                     or (len(parts) == 3
                         and _IG_MEDIA_ID_RE.match(parts[2]))):
            return "story"
    return None


def instagram_username(url: str) -> str | None:
    """اسم مستخدم الستوري من الرابط، أو None لغيره (الهايلايت بلا اسم)."""
    if instagram_kind(url) != "story":
        return None
    return _path_parts(url)[1]


def instagram_code(url: str) -> str | None:
    """رمز المنشور/المعرّف لاسم الملف: كود reel/p/tv، معرّف الستوري
    الرقمي (أو اسم المستخدم إن غاب)، ومعرّف الهايلايت."""
    kind = instagram_kind(url)
    if kind is None:
        return None
    parts = _path_parts(url)
    if kind == "story":
        return parts[2] if len(parts) == 3 else parts[1]
    if kind == "highlight":
        return parts[2]
    return _safe(parts[1]) if len(parts) >= 2 else None


def is_instagram_url(url: str) -> bool:
    return instagram_kind(url) is not None and instagram_code(url) is not None


def instagram_canonical_url(url: str) -> str | None:
    """الرابط القياسي بلا معاملات تتبّع، حافظاً اسم المستخدم والمعرّف."""
    kind, code = instagram_kind(url), instagram_code(url)
    if not kind or not code:
        return None
    if kind == "story":
        username = instagram_username(url)
        parts = _path_parts(url)
        if len(parts) == 3:
            return (f"https://www.instagram.com/stories/"
                    f"{username}/{code}/")
        return f"https://www.instagram.com/stories/{username}/"
    if kind == "highlight":
        return f"https://www.instagram.com/stories/highlights/{code}/"
    return f"https://www.instagram.com/{kind}/{code}/"


def instagram_embed_url(url: str) -> str | None:
    # الستوري والهايلايت بلا صفحة embed (404) — لا تُجرَّب أبداً
    if instagram_kind(url) not in ("reel", "p", "tv"):
        return None
    canonical = instagram_canonical_url(url)
    return canonical + "embed/" if canonical else None


def instagram_is_video_kind(kind: str | None) -> bool:
    return kind in ("reel", "tv")


def _instagram_has_images(html: str | None) -> bool:
    if not html:
        return False
    return (
        '"image_versions"' in html or "og:image" in html
        or '"display_url"' in html
    )


def _instagram_looks_like_login_wall(html: str | None) -> bool:
    if not html:
        return False
    h = html.lower()
    return (
        "/accounts/login" in h or "log in to instagram" in h
        or "تسجيل الدخول" in h
    )


def instagram_classify_no_video(
    kind: str | None, page_html: str | None, embed_html: str | None
) -> str:
    """تصنيف غياب الفيديو: PHOTO_POST / BLOCKED_VIDEO / LOGIN_WALL / UNKNOWN.

    فقط /p/ قد يكون منشور صور؛ /reel/ و/tv/ فيديو بالتعريف وصفحة الريلز
    تحمل دائماً og:image، فغياب الفيديو عنها يعني حجباً لا صورة.
    الستوري والهايلايت مقفلان بتسجيل الدخول حتى للحسابات العامة،
    وog:image فيهما صورة الحساب الشخصية — ليست محتوى أبداً.
    """
    if instagram_is_video_kind(kind):
        return "BLOCKED_VIDEO"
    if kind in ("story", "highlight"):
        return "LOGIN_WALL"
    if kind == "p" and (_instagram_has_images(page_html)
                         or _instagram_has_images(embed_html)):
        return "PHOTO_POST"
    if (_instagram_looks_like_login_wall(page_html)
            or _instagram_looks_like_login_wall(embed_html)):
        return "LOGIN_WALL"
    return "UNKNOWN"


# --------------------------------------------------------------- Snapchat

def is_snapchat_host(host: str | None) -> bool:
    h = (host or "").lower()
    return h == "snapchat.com" or h.endswith(".snapchat.com")


def is_snapchat_url(url: str) -> bool:
    return is_snapchat_host(_host(url))


def snapchat_is_video_url(url: str) -> bool:
    if not is_snapchat_host(_host(url)):
        return False
    parts = _path_parts(url)
    if len(parts) >= 2 and parts[0] in ("t", "spotlight"):
        return True
    return len(parts) >= 3 and parts[0].startswith("@") and parts[1] == "spotlight"


def snapchat_is_account_url(url: str) -> bool:
    if not is_snapchat_host(_host(url)):
        return False
    parts = _path_parts(url)
    if len(parts) >= 2 and parts[0] == "add":
        return True
    return len(parts) == 1 and parts[0].startswith("@")


def snapchat_canonical_url(url: str) -> str | None:
    if not is_snapchat_host(_host(url)):
        return None
    path = urlparse(url).path or "/"
    return "https://www.snapchat.com" + path


def snapchat_username(url: str) -> str | None:
    parts = _path_parts(url) if is_snapchat_host(_host(url)) else []
    for i, part in enumerate(parts):
        if part.startswith("@") and len(part) > 1:
            return _safe(part[1:], r"[^A-Za-z0-9_.-]")
        if part == "add" and i + 1 < len(parts):
            return _safe(parts[i + 1], r"[^A-Za-z0-9_.-]")
    return None


def snapchat_video_id(url: str) -> str | None:
    parts = _path_parts(url) if is_snapchat_host(_host(url)) else []
    for i in range(len(parts) - 1):
        if parts[i] in ("spotlight", "t"):
            found = _safe(parts[i + 1], r"[^A-Za-z0-9_.-]")
            return found[:32] if found else None
    return None


# --------------------------------------------------------------- Likee

_LIKEE_HOSTS = ("likee.video", "www.likee.video", "l.likee.video")
_LIKEE_ONELINK_HOST = "likee.onelink.me"
# مضيفا وسائط لايكي المثبتان من صفحة فيديو حقيقية — مضيفان بعينهما،
# لا *.like.video ولا أي مضيف آخر يذكره HTML.
_LIKEE_VIDEO_HOST = "video.like.video"
_LIKEE_THUMB_HOST = "videosnap.like.video"
_LIKEE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def is_likee_host(host: str | None) -> bool:
    return (host or "").lower() in _LIKEE_HOSTS


def is_likee_onelink_host(host: str | None) -> bool:
    return (host or "").lower() == _LIKEE_ONELINK_HOST


def is_likee_page_host(host: str | None) -> bool:
    """مضيفات صفحات لايكي المسموحة أثناء الجلب وإعادة التوجيه."""
    return is_likee_host(host) or is_likee_onelink_host(host)


def likee_video_id(url: str) -> str | None:
    """معرّف الفيديو من /v/<id> أو /@user/video/<id> أو /<id>/video/<id>."""
    if not is_likee_host(_host(url)):
        return None
    parts = _path_parts(url)
    if len(parts) == 2 and parts[0] == "v" and _LIKEE_ID_RE.match(parts[1]):
        return parts[1]
    if len(parts) == 3 and parts[1] == "video" and _LIKEE_ID_RE.match(parts[2]):
        first = parts[0]
        if first.startswith("@") and len(first) > 1:
            return parts[2]
        if _LIKEE_ID_RE.match(first):
            return parts[2]
    return None


def likee_username(url: str) -> str | None:
    if not is_likee_host(_host(url)):
        return None
    parts = _path_parts(url)
    if len(parts) == 3 and parts[0].startswith("@") and parts[1] == "video":
        return _safe(parts[0][1:], r"[^A-Za-z0-9_.-]")
    return None


def is_likee_url(url: str) -> bool:
    if urlparse(url).scheme != "https":
        return False
    if is_likee_onelink_host(_host(url)):
        return len(_path_parts(url)) >= 1
    return likee_video_id(url) is not None


def likee_canonical_url(url: str) -> str | None:
    """رابط الصفحة بلا query (تتبّع المشاركة) وعلى مضيف لايكي نفسه."""
    if likee_video_id(url) is None:
        return None
    path = urlparse(url).path or "/"
    return "https://likee.video" + path


def is_allowed_likee_media(url: str) -> bool:
    """فقط https MP4 على video.like.video بعينه."""
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return False
    if (parsed.hostname or "").lower() != _LIKEE_VIDEO_HOST:
        return False
    return (parsed.path or "").lower().endswith(".mp4")


def is_allowed_likee_thumbnail(url: str) -> bool:
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and (parsed.hostname or "").lower() == _LIKEE_THUMB_HOST
    )


def parse_likee_video(html: str | None) -> Candidate | None:
    """MP4 من og:video (أو بدائله) إن كان على مضيف وسائط لايكي المسموح."""
    if not html:
        return None
    for prop in ("og:video:secure_url", "og:video:url", "og:video"):
        raw = parse_og_tag(html, prop)
        if not raw:
            continue
        url = unescape_json(raw)
        if not is_allowed_likee_media(url):
            continue
        width = parse_og_tag(html, "og:video:width") or ""
        height = parse_og_tag(html, "og:video:height") or ""
        return Candidate(
            url,
            int(width) if width.isdigit() else 0,
            int(height) if height.isdigit() else 0,
        )
    return None


def parse_likee_thumbnail(html: str | None) -> str | None:
    raw = parse_og_tag(html, "og:image") if html else None
    if raw and is_allowed_likee_thumbnail(raw):
        return raw
    return None


_LIKEE_PAGE_URL_RE = re.compile(
    r"https://(?:www\.|l\.)?likee\.video/(?:v/[A-Za-z0-9_-]+"
    r"|@[^/\s\"'<>]+/video/[A-Za-z0-9_-]+"
    r"|[A-Za-z0-9_-]+/video/[A-Za-z0-9_-]+)"
)
_LIKEE_DEEP_ID_RE = re.compile(
    r"(?:videoId|video_id|postId|post_id)=([A-Za-z0-9_-]{2,64})"
)


def parse_likee_onelink_target(html: str | None) -> str | None:
    """وجهة فيديو لايكي من صفحة onelink الوسيطة، إن حملت واحدة أصلاً.

    روابط onelink العامة (تفتح التطبيق/المتجر) لا تحمل معرّف فيديو،
    فتعيد None. لا نثق إلا برابط صفحة لايكي صريح أو معرّف فيديو في
    رابط عميق، ونبني الرابط النهائي بأنفسنا على likee.video.
    """
    if not html:
        return None
    text = html_lib.unescape(html).replace("\\/", "/")
    m = _LIKEE_PAGE_URL_RE.search(text)
    if m and likee_video_id(m.group(0)) is not None:
        return likee_canonical_url(m.group(0))
    m = _LIKEE_DEEP_ID_RE.search(text)
    if m:
        return f"https://likee.video/v/{m.group(1)}"
    return None


# --------------------------------------------------------------- Kwai

# مضيفات صفحات كواي بعينها (لا *.kwai.com مفتوحاً): الصفحة الرئيسية
# والجوال والروابط القصيرة. المثبت حياً 2026-12-19 هو
# kwai.com/@user/video/<id>؛ البقية تُتتبَّع بإعادة توجيه داخل هذه
# المضيفات فقط ثم تُحلَّل الصفحة النهائية.
_KWAI_PAGE_HOSTS = (
    "kwai.com", "www.kwai.com", "m.kwai.com", "k.kwai.com",
    "kw.ai", "s.kw.ai", "kwai-video.com", "www.kwai-video.com",
)
_KWAI_SHORT_HOSTS = ("k.kwai.com", "s.kw.ai", "kwai-video.com",
                     "www.kwai-video.com")
_KWAI_ID_RE = re.compile(r"^\d{5,25}$")
_KWAI_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")


def is_kwai_host(host: str | None) -> bool:
    return (host or "").lower() in _KWAI_PAGE_HOSTS


def kwai_video_id(url: str) -> str | None:
    """معرّف الفيديو من /@user/video/<id> أو /video/<id> أو /photo/<id>."""
    if not is_kwai_host(_host(url)):
        return None
    parts = _path_parts(url)
    if (len(parts) == 3 and parts[0].startswith("@") and len(parts[0]) > 1
            and parts[1] == "video" and _KWAI_ID_RE.match(parts[2])):
        return parts[2]
    if len(parts) == 2 and parts[0] in ("video", "photo") \
            and _KWAI_ID_RE.match(parts[1]):
        return parts[1]
    # m.kwai.com/photo/<user_id>/<photo_id> (وجهة الرابط القصير)
    if len(parts) == 3 and parts[0] == "photo" \
            and _KWAI_ID_RE.match(parts[2]):
        return parts[2]
    return None


def kwai_username(url: str) -> str | None:
    if not is_kwai_host(_host(url)):
        return None
    parts = _path_parts(url)
    if len(parts) == 3 and parts[0].startswith("@") and parts[1] == "video":
        return _safe(parts[0][1:], r"[^A-Za-z0-9_.-]")
    return None


def is_kwai_url(url: str) -> bool:
    """رابط فيديو كواي أو رابط قصير قد يحوّل إليه (لا حساب/خلاصة/بث)."""
    if urlparse(url).scheme != "https" or not is_kwai_host(_host(url)):
        return False
    if kwai_video_id(url) is not None:
        return True
    host = _host(url)
    parts = _path_parts(url)
    if host in _KWAI_SHORT_HOSTS:
        return (len(parts) == 2 and parts[0] == "p"
                and bool(_KWAI_CODE_RE.match(parts[1])))
    if host == "kw.ai":
        return len(parts) == 1 and bool(_KWAI_CODE_RE.match(parts[0]))
    return False


def kwai_canonical_url(url: str) -> str | None:
    """رابط الصفحة بلا query تتبّع، على مضيف كواي نفسه."""
    if not is_kwai_url(url):
        return None
    parsed = urlparse(url)
    return f"https://{parsed.hostname}{parsed.path}"


def is_allowed_kwai_media(url: str) -> bool:
    """فقط https MP4 على kwai.net أو نطاق فرعي منه (CDN كواي المثبت)."""
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    if host != "kwai.net" and not host.endswith(".kwai.net"):
        return False
    return (parsed.path or "").lower().endswith(".mp4")


def is_allowed_kwai_thumbnail(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (
        host == "kwai.net" or host.endswith(".kwai.net")
        or host == "kwai.com" or host.endswith(".kwai.com")
    )


_KWAI_MP4_RE = re.compile(
    r"https://[A-Za-z0-9.-]*kwai\.net/[^\s\"'<>\\]+?\.mp4"
    r"(?:\?[^\s\"'<>\\]*)?",
    re.IGNORECASE,
)


_KWAI_PLAYER_RE = re.compile(r"<a-video-player\b[^>]*>", re.IGNORECASE)
_KWAI_ATTR_RE = {
    name: re.compile(name + r'="([^"]*)"')
    for name in ("photo-id", "src", "poster")
}
_KWAI_STRUCTURED_RE = re.compile(r'photo_id_str\s*:\s*\\?"(\d{5,25})')
_KWAI_GENERIC_TITLES = ("kwai-nuxt-pwa-pc", "Make Everyone Shine")


def _kwai_slides(html: str) -> list[dict]:
    """شرائح صفحة سطح المكتب: [{id, src, poster}] بترتيب الصفحة."""
    slides = []
    for tag in _KWAI_PLAYER_RE.findall(html or ""):
        found = {}
        for name, pattern in _KWAI_ATTR_RE.items():
            m = pattern.search(tag)
            found[name] = html_lib.unescape(m.group(1)) if m else None
        if found["photo-id"] and found["src"]:
            slides.append({"id": found["photo-id"], "src": found["src"],
                           "poster": found["poster"]})
    return slides


def _kwai_structured(html: str) -> list[tuple[str, int]]:
    """[(photo_id, offset)] من كائنات الخلاصة المضمّنة."""
    return [(m.group(1), m.start())
            for m in _KWAI_STRUCTURED_RE.finditer(html or "")]


def kwai_related_only(html: str | None, target_id: str | None) -> bool:
    """الصفحة خلاصة مقترحات فقط: الفيديو المطلوب غير معروض لهذا
    الاتصال (مقيد بمنطقة غالباً)؛ لا يُستبدل بمقترح أبداً."""
    if not html or not target_id:
        return False
    slides = _kwai_slides(html)
    if slides:
        return all(slide["id"] != target_id for slide in slides)
    objects = _kwai_structured(html)
    return bool(objects) and all(pid != target_id for pid, _ in objects)


def parse_kwai_video(html: str | None,
                     target_id: str | None = None) -> Candidate | None:
    """MP4 الفيديو المطلوب من صفحة كواي.

    صفحة سطح المكتب (مثبت 2026-12-20) تضمّن خلاصة: الشريحة الأولى
    هي الفيديو المطلوب (photo-id/photo_id_str + main_mv_urls) وبعدها
    مقترحات؛ وإن لم يُعرض الفيديو لمنطقة الاتصال كانت الخلاصة
    مقترحات فقط، فالاختيار بمطابقة المعرّف حصراً ولا يؤخذ أول MP4.
    صفحة بلا شرائح منظمة (شكل الجوال الأقدم): og:video ثم أول MP4
    صالح على CDN كواي.
    """
    if not html:
        return None
    slides = _kwai_slides(html)
    if slides:
        for slide in slides:
            if target_id is None or slide["id"] == target_id:
                url = unescape_json(slide["src"])
                return Candidate(url) if is_allowed_kwai_media(url) else None
        return None
    objects = _kwai_structured(html)
    if objects:
        text = html_lib.unescape(html).replace("\\/", "/")
        for pid, offset in objects:
            if target_id is not None and pid != target_id:
                continue
            window = text[offset:offset + 8000]
            key = window.find("main_mv_urls")
            if key >= 0:
                m = _KWAI_MP4_RE.search(window, key)
                if m and is_allowed_kwai_media(m.group(0)):
                    return Candidate(m.group(0).rstrip(").,;"))
            if target_id is not None:
                return None
        if target_id is not None:
            return None
    for prop in ("og:video:secure_url", "og:video:url", "og:video"):
        raw = parse_og_tag(html, prop)
        if raw and is_allowed_kwai_media(unescape_json(raw)):
            width = parse_og_tag(html, "og:video:width") or ""
            height = parse_og_tag(html, "og:video:height") or ""
            return Candidate(
                unescape_json(raw),
                int(width) if width.isdigit() else 0,
                int(height) if height.isdigit() else 0,
            )
    text = html_lib.unescape(html).replace("\\/", "/")
    for m in _KWAI_MP4_RE.finditer(text):
        url = m.group(0).rstrip(").,;")
        if is_allowed_kwai_media(url):
            return Candidate(url)
    return None


def parse_kwai_thumbnail(html: str | None,
                         target_id: str | None = None) -> str | None:
    """مصغّر الفيديو المطلوب: poster شريحته، وإلا og:image."""
    if not html:
        return None
    slides = _kwai_slides(html)
    if slides:
        for slide in slides:
            if target_id is None or slide["id"] == target_id:
                poster = slide["poster"]
                return poster if poster and \
                    is_allowed_kwai_thumbnail(poster) else None
        return None
    raw = parse_og_tag(html, "og:image")
    if raw and is_allowed_kwai_thumbnail(raw):
        return raw
    return None


def parse_kwai_title(html: str | None,
                     target_id: str | None = None) -> str | None:
    """عنوان الفيديو المطلوب: caption المنظم، وإلا og:title غير العام."""
    if not html or kwai_related_only(html, target_id):
        return None
    if target_id:
        for pid, offset in _kwai_structured(html):
            if pid != target_id:
                continue
            window = html[max(0, offset - 4000):offset]
            m = None
            for m in re.finditer(r'caption\s*:\s*"((?:[^"\\]|\\.)*)"',
                                 window):
                pass
            if m:
                caption = unescape_json(m.group(1)).strip()
                if caption:
                    return caption
            break
    title = parse_og_tag(html, "og:title")
    if title and title.strip() not in _KWAI_GENERIC_TITLES:
        return title.strip()
    return None


# --------------------------------------------------------------- Vimeo

_VIMEO_ID_RE = re.compile(r"^\d{5,15}$")
_VIMEO_HASH_RE = re.compile(r"^[A-Za-z0-9]{6,32}$")


def is_vimeo_host(host: str | None) -> bool:
    h = (host or "").lower()
    return h == "vimeo.com" or h.endswith(".vimeo.com")


def vimeo_video_id(url: str) -> str | None:
    """معرّف فيميو من /<id>[/<hash>] أو player/video/<id> أو قناة/مجموعة."""
    if not is_vimeo_host(_host(url)):
        return None
    parts = _path_parts(url)
    if not parts:
        return None
    if _host(url) == "player.vimeo.com":
        if len(parts) >= 2 and parts[0] == "video" \
                and _VIMEO_ID_RE.match(parts[1]):
            return parts[1]
        return None
    if _VIMEO_ID_RE.match(parts[0]):
        return parts[0]
    # /channels/<name>/<id> ، /groups/<name>/videos/<id> ،
    # /album/<id>/video/<id> ، /video/<id>
    if parts[-1] and _VIMEO_ID_RE.match(parts[-1]) and len(parts) >= 2 \
            and parts[0] in ("channels", "groups", "album", "video",
                             "showcase"):
        return parts[-1]
    return None


def vimeo_hash(url: str) -> str | None:
    """بصمة الرابط غير المدرج: /<id>/<hash> أو ?h=<hash>."""
    if not is_vimeo_host(_host(url)):
        return None
    parsed = urlparse(url)
    parts = _path_parts(url)
    if len(parts) >= 2 and _VIMEO_ID_RE.match(parts[0]) \
            and _VIMEO_HASH_RE.match(parts[1]):
        return parts[1]
    for pair in (parsed.query or "").split("&"):
        if pair.startswith("h=") and _VIMEO_HASH_RE.match(pair[2:]):
            return pair[2:]
    return None


def is_vimeo_url(url: str) -> bool:
    return (urlparse(url).scheme == "https"
            and vimeo_video_id(url) is not None)


def _vimeo_media_host(host: str) -> bool:
    return (
        host == "vimeocdn.com" or host.endswith(".vimeocdn.com")
        or host == "akamaized.net" or host.endswith(".akamaized.net")
        or host == "vimeo.com" or host.endswith(".vimeo.com")
    )


def is_allowed_vimeo_media(url: str) -> bool:
    """MP4 تقدمي من CDN فيميو المعروف فقط."""
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and _vimeo_media_host((parsed.hostname or "").lower())
        and (parsed.path or "").lower().endswith(".mp4")
    )


def is_allowed_vimeo_hls(url: str) -> bool:
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and _vimeo_media_host((parsed.hostname or "").lower())
        and ".m3u8" in (parsed.path or "").lower()
    )


def is_allowed_vimeo_thumbnail(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (
        host == "vimeocdn.com" or host.endswith(".vimeocdn.com")
    )


def _classify_block_text(text: str) -> str | None:
    """تصنيف نص حجب من المنصة: password/private/domain/geo أو None."""
    t = (text or "").lower()
    if "password" in t:
        return "password"
    if any(k in t for k in ("domain", "embed", "not allowed on this site")):
        return "domain"
    if any(k in t for k in ("geo", "country", "region")):
        return "geo"
    if any(k in t for k in ("private", "not public", "permission")):
        return "private"
    return None


def parse_vimeo_config(config: object) -> dict:
    """تحليل إعدادات مشغّل فيميو (player.../config) دون اختراع بيانات.

    يعيد: title/duration/thumbnail/progressive (مرشحو MP4 بأبعادهم)/
    hls_url/error_kind (password|private|domain|geo|None).
    """
    out: dict = {
        "title": None, "duration": None, "thumbnail": None,
        "progressive": [], "hls_url": None, "error_kind": None,
    }
    if not isinstance(config, dict):
        return out
    video = config.get("video") if isinstance(config.get("video"), dict) else {}
    request = config.get("request") \
        if isinstance(config.get("request"), dict) else {}
    files = request.get("files") \
        if isinstance(request.get("files"), dict) else {}

    title = video.get("title")
    if isinstance(title, str) and title.strip():
        out["title"] = title.strip()
    duration = video.get("duration")
    if isinstance(duration, (int, float)) and duration > 0:
        out["duration"] = float(duration)
    thumbs = video.get("thumbs")
    if isinstance(thumbs, dict):
        best_key, best_url = -1, None
        for key, value in thumbs.items():
            if not isinstance(value, str) \
                    or not is_allowed_vimeo_thumbnail(value):
                continue
            try:
                size = int(str(key).split("x")[0])
            except ValueError:
                size = 0
            if size <= 1280 and size > best_key:
                best_key, best_url = size, value
        out["thumbnail"] = best_url
    if out["thumbnail"] is None:
        thumb_url = video.get("thumbnail_url")
        if isinstance(thumb_url, str) \
                and is_allowed_vimeo_thumbnail(thumb_url):
            out["thumbnail"] = thumb_url

    progressive = files.get("progressive")
    if isinstance(progressive, list):
        for entry in progressive:
            if not isinstance(entry, dict):
                continue
            url = entry.get("url")
            if not isinstance(url, str) or not is_allowed_vimeo_media(url):
                continue
            width = entry.get("width")
            height = entry.get("height")
            out["progressive"].append(Candidate(
                url,
                int(width) if isinstance(width, (int, float)) else 0,
                int(height) if isinstance(height, (int, float)) else 0,
            ))
    hls = files.get("hls")
    if isinstance(hls, dict):
        cdns = hls.get("cdns")
        urls: list[str] = []
        if isinstance(cdns, dict):
            default = hls.get("default_cdn")
            ordered = [cdns.get(default)] if isinstance(default, str) else []
            ordered += [v for k, v in cdns.items() if k != default]
            for cdn in ordered:
                if isinstance(cdn, dict) and isinstance(cdn.get("url"), str):
                    urls.append(cdn["url"])
        if isinstance(hls.get("url"), str):
            urls.append(hls["url"])
        for url in urls:
            if is_allowed_vimeo_hls(url):
                out["hls_url"] = url
                break

    if not out["progressive"] and not out["hls_url"]:
        # لا ملفات: صنّف السبب من حقول الحجب الصريحة فقط، لا من العنوان
        privacy = video.get("privacy") \
            if isinstance(video.get("privacy"), dict) else {}
        texts = [
            str(config.get("error") or ""),
            str(config.get("message") or ""),
            str(privacy.get("view") or ""),
            str(privacy.get("embed") or ""),
        ]
        for text in texts:
            kind = _classify_block_text(text)
            if kind:
                out["error_kind"] = kind
                break
            if text.strip().lower() in ("disable", "nobody", "users"):
                out["error_kind"] = "private"
                break
    return out


# --------------------------------------------------------------- Dailymotion

_DM_ID_RE = re.compile(r"^[A-Za-z0-9]{4,16}$")


def is_dailymotion_host(host: str | None) -> bool:
    h = (host or "").lower()
    return (
        h == "dailymotion.com" or h.endswith(".dailymotion.com")
        or h == "dai.ly"
    )


def dailymotion_video_id(url: str) -> str | None:
    """معرّف ديلي موشن من /video/<id>[_slug] أو dai.ly/<id> أو مشغّل."""
    if not is_dailymotion_host(_host(url)):
        return None
    parsed = urlparse(url)
    if _host(url) == "dai.ly":
        parts = _path_parts(url)
        if len(parts) == 1 and _DM_ID_RE.match(parts[0]):
            return parts[0]
        return None
    parts = _path_parts(url)
    for i in range(len(parts) - 1):
        if parts[i] == "video":
            candidate = parts[i + 1].split("_")[0]
            if _DM_ID_RE.match(candidate):
                return candidate
    # geo.dailymotion.com/player.html?video=<id> وأشكال /player/<x>.html
    if parts and parts[-1].endswith(".html"):
        for pair in (parsed.query or "").split("&"):
            if pair.startswith("video="):
                candidate = pair[len("video="):].split("_")[0]
                if _DM_ID_RE.match(candidate):
                    return candidate
    return None


def is_dailymotion_playlist_url(url: str) -> bool:
    if not is_dailymotion_host(_host(url)):
        return False
    parts = _path_parts(url)
    return bool(parts) and parts[0] == "playlist"


def is_dailymotion_url(url: str) -> bool:
    return (urlparse(url).scheme == "https"
            and dailymotion_video_id(url) is not None)


def is_allowed_dailymotion_hls(url: str) -> bool:
    """قائمة HLS رئيسية من CDN ديلي موشن المعروف فقط."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return (
        parsed.scheme == "https"
        and (host == "dmcdn.net" or host.endswith(".dmcdn.net")
             or host == "dailymotion.com"
             or host.endswith(".dailymotion.com"))
        and ".m3u8" in (parsed.path or "").lower()
    )


def is_allowed_dailymotion_thumbnail(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (
        host == "dmcdn.net" or host.endswith(".dmcdn.net")
        or host == "dailymotion.com" or host.endswith(".dailymotion.com")
    )


def parse_dailymotion_metadata(meta: object) -> dict:
    """تحليل بيانات ديلي موشن الوصفية (/player/metadata/video/<id>).

    يعيد: title/duration/thumbnail/master_url/error_kind. لا أرقام
    مخترعة: الغائب يبقى None.
    """
    out: dict = {
        "title": None, "duration": None, "thumbnail": None,
        "master_url": None, "error_kind": None,
    }
    if not isinstance(meta, dict):
        return out
    title = meta.get("title")
    if isinstance(title, str) and title.strip():
        out["title"] = title.strip()
    duration = meta.get("duration")
    if isinstance(duration, (int, float)) and duration > 0:
        out["duration"] = float(duration)
    for key in ("thumbnail_720_url", "thumbnail_480_url",
                "thumbnail_1080_url", "thumbnail_240_url",
                "thumbnail_url"):
        value = meta.get(key)
        if isinstance(value, str) and is_allowed_dailymotion_thumbnail(value):
            out["thumbnail"] = value
            break
    if out["thumbnail"] is None:
        thumbs = meta.get("thumbnails")
        if isinstance(thumbs, dict):
            for key in ("720", "480", "1080", "240"):
                value = thumbs.get(key)
                if isinstance(value, str) \
                        and is_allowed_dailymotion_thumbnail(value):
                    out["thumbnail"] = value
                    break

    qualities = meta.get("qualities")
    if isinstance(qualities, dict):
        auto = qualities.get("auto")
        entries = auto if isinstance(auto, list) else []
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("url"), str) \
                    and is_allowed_dailymotion_hls(entry["url"]):
                out["master_url"] = entry["url"]
                break

    error = meta.get("error")
    texts: list[str] = []
    if isinstance(error, dict):
        texts += [str(error.get(k) or "")
                  for k in ("code", "title", "message", "type")]
    elif isinstance(error, str):
        texts.append(error)
    for key, value in meta.items():
        lowered = str(key).lower()
        if value and any(k in lowered for k in
                         ("password", "private", "geo", "blocked")):
            texts.append(lowered)
    for text in texts:
        kind = _classify_block_text(text)
        if kind:
            out["error_kind"] = kind
            break
    if out["error_kind"] is None and texts and any(t.strip() for t in texts):
        out["error_kind"] = "blocked"
    return out


# ------------------------------------------------- page parsing (shared)

_WIDTH_RE = re.compile(r'"width"\s*:\s*(\d+)')
_HEIGHT_RE = re.compile(r'"height"\s*:\s*(\d+)')


def unescape_json(s: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(s):
        c = s[i]
        if c != "\\" or i + 1 >= len(s):
            out.append(c)
            i += 1
            continue
        nxt = s[i + 1]
        i += 2
        if nxt == "n":
            out.append("\n")
        elif nxt == "t":
            out.append("\t")
        elif nxt == "r":
            out.append("\r")
        elif nxt == "b":
            out.append("\b")
        elif nxt == "f":
            out.append("\f")
        elif nxt == "u" and i + 4 <= len(s):
            try:
                out.append(chr(int(s[i:i + 4], 16)))
                i += 4
            except ValueError:
                out.append("u")
        else:  # \/ \\ \" وغيرها: الحرف نفسه
            out.append(nxt)
    return "".join(out)


def _string_field(obj: str, field: str) -> str | None:
    """قيمة حقل نصي خاماً (ما زالت مهرّبة JSON)، بمسح يدوي لا regex مرتد."""
    key = obj.find(f'"{field}"')
    if key < 0:
        return None
    colon = obj.find(":", key + len(field) + 2)
    if colon < 0:
        return None
    start = colon + 1
    while start < len(obj) and obj[start].isspace():
        start += 1
    if start >= len(obj) or obj[start] != '"':
        return None
    out: list[str] = []
    escaped = False
    for ch in obj[start + 1:]:
        if escaped:
            out.append("\\" + ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == '"':
            return "".join(out)
        else:
            out.append(ch)
    return None


def _matching_bracket(s: str, open_at: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    in_string = False
    escaped = False
    for i in range(open_at, len(s)):
        c = s[i]
        if in_string:
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == '"':
                in_string = False
            continue
        if c == '"':
            in_string = True
        elif c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return i
    return -1


def is_allowed_cdn_mp4(url: str) -> bool:
    """فقط https MP4 على cdninstagram/fbcdn، دون static/rsrc placeholder."""
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    cdn = (
        host == "cdninstagram.com" or host.endswith(".cdninstagram.com")
        or host == "fbcdn.net" or host.endswith(".fbcdn.net")
    )
    if not cdn or host == "static.cdninstagram.com":
        return False
    path = (parsed.path or "").lower()
    if "rsrc.php" in path:
        return False
    return path.endswith(".mp4")


def parse_video_versions(html: str | None) -> list[Candidate]:
    """مرشحو MP4 من أول مصفوفة video_versions تعطي روابط صالحة (أول فيديو)."""
    if not html:
        return []
    search_from = 0
    while True:
        key = html.find('"video_versions"', search_from)
        if key < 0:
            return []
        open_at = html.find("[", key)
        if open_at < 0:
            return []
        close = _matching_bracket(html, open_at, "[", "]")
        if close < 0:
            return []
        found = _parse_candidate_array(html[open_at:close + 1])
        if found:
            return found
        search_from = close + 1


def _parse_candidate_array(array_json: str) -> list[Candidate]:
    by_url: dict[str, Candidate] = {}
    i = 0
    while i < len(array_json):
        open_at = array_json.find("{", i)
        if open_at < 0:
            break
        close = _matching_bracket(array_json, open_at, "{", "}")
        if close < 0:
            break
        obj = array_json[open_at:close + 1]
        i = close + 1
        raw = _string_field(obj, "url")
        if raw is None:
            continue
        url = unescape_json(raw)
        if not is_allowed_cdn_mp4(url):
            continue
        width_m = _WIDTH_RE.search(obj)
        height_m = _HEIGHT_RE.search(obj)
        if url not in by_url:
            by_url[url] = Candidate(
                url,
                int(width_m.group(1)) if width_m else 0,
                int(height_m.group(1)) if height_m else 0,
            )
    return list(by_url.values())


def _escaped_url_after_key(html: str, key: str, max_gap: int = 64) -> str | None:
    at = html.find(key)
    if at < 0:
        return None
    start = html.find("https", at)
    if start < 0 or start - at > max_gap:
        return None
    out: list[str] = []
    i = start
    while i < len(html):
        c = html[i]
        if c == '"' or c.isspace() or c == "<":
            break
        if c == "\\" and i + 1 < len(html) and html[i + 1] == '"':
            break
        out.append(c)
        i += 1
    return "".join(out) or None


def _meta_content(html: str, prop: str) -> str | None:
    at = html.find(f'property="{prop}"')
    if at < 0:
        at = html.find(f"property='{prop}'")
    if at < 0:
        return None
    tag_start = html.rfind("<", 0, at)
    tag_end = html.find(">", at)
    if tag_start < 0 or tag_end < 0:
        return None
    tag = html[tag_start:tag_end + 1]
    content = tag.find('content="')
    if content < 0:
        return None
    start = content + len('content="')
    end = tag.find('"', start)
    return tag[start:end] if end >= 0 else None


def parse_instagram_embed_video(html: str | None) -> Candidate | None:
    """MP4 وحيد من صفحة embed: حقل video_url أو og:video."""
    if not html:
        return None
    raw = _string_field(html, "video_url")
    if raw is not None:
        url = unescape_json(raw)
        if is_allowed_cdn_mp4(url):
            return Candidate(url)
    escaped = _escaped_url_after_key(html, "video_url")
    if escaped is not None:
        url = escaped
        for _ in range(3):
            if "\\/" not in url:
                break
            url = unescape_json(url)
        url = url.rstrip("\\")
        if is_allowed_cdn_mp4(url):
            return Candidate(url)
    og = _meta_content(html, "og:video") or _meta_content(html, "og:video:url")
    if og:
        url = unescape_json(og.replace("&amp;", "&"))
        if is_allowed_cdn_mp4(url):
            return Candidate(url)
    return None


def is_allowed_snap_media(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    return host == "sc-cdn.net" or host.endswith(".sc-cdn.net")


def parse_snapchat_content_url(html: str | None) -> Candidate | None:
    """أول contentUrl صالح من JSON-LD على *.sc-cdn.net فقط.

    مسارات سناب CDN بلا امتداد .mp4 ففحص المضيف هو البوابة، والأبعاد من
    حقلي width/height السابقين في JSON-LD إن وُجدا.
    """
    if not html:
        return None
    search_from = 0
    while True:
        key = html.find("contentUrl", search_from)
        if key < 0:
            return None
        search_from = key + len("contentUrl")
        raw = _escaped_url_after_key_from(html, key + len("contentUrl"), 16)
        if raw is None:
            continue
        url = raw
        for _ in range(3):
            if "\\" not in url:
                break
            url = unescape_json(url)
        url = url.rstrip("\\")
        if not is_allowed_snap_media(url):
            continue
        width = _last_int_before(_WIDTH_RE, html, key)
        height = _last_int_before(_HEIGHT_RE, html, key)
        return Candidate(url, width, height)


def _escaped_url_after_key_from(html: str, from_at: int, max_gap: int) -> str | None:
    start = html.find("https", from_at)
    if start < 0 or start - from_at > max_gap:
        return None
    out: list[str] = []
    i = start
    while i < len(html):
        c = html[i]
        if c == '"' or c.isspace() or c == "<":
            break
        if c == "\\" and i + 1 < len(html) and html[i + 1] == '"':
            break
        out.append(c)
        i += 1
    return "".join(out) or None


def _last_int_before(pattern: re.Pattern, html: str, before: int) -> int:
    window = html[max(0, before - 4096):before]
    value = 0
    for m in pattern.finditer(window):
        try:
            value = int(m.group(1))
        except ValueError:
            value = 0
    return value


def select_candidate(
    candidates: list[Candidate], target_tier: int, smallest: bool
) -> Candidate | None:
    """أكبر مرشح لـbest، أو الأنسب لدرجة (1080/720/360)، أو الأصغر لـMP3."""
    if not candidates:
        return None
    best: Candidate | None = None
    for cand in candidates:
        size = cand.effective_size
        if size <= 0:
            continue
        if smallest:
            if best is None or size < best.effective_size:
                best = cand
        elif target_tier <= 0:
            if best is None or size > best.effective_size:
                best = cand
        elif size <= target_tier:
            if (best is None or best.effective_size > target_tier
                    or size > best.effective_size):
                best = cand
        elif best is None:
            best = cand
        elif best.effective_size > target_tier and size < best.effective_size:
            best = cand
    return best if best is not None else candidates[0]


# --------------------------------------------------------------- og tags

def parse_og_tag(html: str | None, prop: str) -> str | None:
    if not html:
        return None
    pattern = re.compile(
        r"<meta[^>]+(?:property|name)=[\"']" + re.escape(prop)
        + r"[\"'][^>]+content=[\"']([^\"']+)[\"']",
        re.IGNORECASE,
    )
    m = pattern.search(html)
    if not m:
        pattern = re.compile(
            r"<meta[^>]+content=[\"']([^\"']+)[\"'][^>]+(?:property|name)=[\"']"
            + re.escape(prop) + r"[\"']",
            re.IGNORECASE,
        )
        m = pattern.search(html)
    if not m:
        return None
    return html_lib.unescape(m.group(1)).strip() or None


def parse_html_title(html: str | None) -> str | None:
    if not html:
        return None
    m = re.search(r"<title[^>]*>([^<]+)</title>", html, re.IGNORECASE)
    if not m:
        return None
    return html_lib.unescape(m.group(1)).strip() or None


# --------------------------------------------------------------- Pinterest

# نطاقات بينترست القطرية المعروفة (كما في مستخرج yt-dlp) + pin.it القصير.
_PINTEREST_TLDS = (
    "com", "fr", "de", "ch", "jp", "cl", "ca", "it", "co.uk", "nz", "ru",
    "com.au", "at", "pt", "co.kr", "es", "com.mx", "dk", "ph", "th",
    "com.uy", "co", "nl", "info", "kr", "ie", "vn", "com.vn", "ec", "mx",
    "in", "pe", "co.at", "hu", "co.in", "co.nz", "id", "com.ec", "com.py",
    "tw", "be", "uk", "com.bo", "com.pe",
)
_PIN_ID_RE = re.compile(r"^\d{5,25}$")
_IMAGE_EXTS = ("jpg", "jpeg", "png", "webp", "gif")


def is_pinterest_host(host: str | None) -> bool:
    h = (host or "").lower()
    if h == "pin.it":
        return True
    return any(
        h == f"pinterest.{tld}" or h.endswith(f".pinterest.{tld}")
        for tld in _PINTEREST_TLDS
    )


def is_pinterest_short_url(url: str) -> bool:
    """رابط pin.it القصير: يُتتبَّع داخل مضيفات بينترست فقط."""
    if urlparse(url).scheme != "https" or _host(url) != "pin.it":
        return False
    parts = _path_parts(url)
    return len(parts) == 1 and bool(re.match(r"^[A-Za-z0-9_-]{4,64}$", parts[0]))


def pinterest_pin_id(url: str) -> str | None:
    """معرّف الدبوس من /pin/<id>/ أو /pin/<slug>--<id>/."""
    if not is_pinterest_host(_host(url)) or _host(url) == "pin.it":
        return None
    parts = _path_parts(url)
    if len(parts) >= 2 and parts[0] == "pin":
        tail = parts[1].rsplit("--", 1)[-1]
        if _PIN_ID_RE.match(tail):
            return tail
    return None


def is_pinterest_url(url: str) -> bool:
    return (urlparse(url).scheme == "https"
            and (pinterest_pin_id(url) is not None
                 or is_pinterest_short_url(url)))


def _pinimg_host(host: str) -> bool:
    return host == "pinimg.com" or host.endswith(".pinimg.com")


def is_allowed_pinterest_media(url: str) -> bool:
    """فقط https MP4 على *.pinimg.com (CDN بينترست المثبت)."""
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and _pinimg_host((parsed.hostname or "").lower())
        and (parsed.path or "").lower().endswith(".mp4")
    )


def is_allowed_pinterest_hls(url: str) -> bool:
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and _pinimg_host((parsed.hostname or "").lower())
        and ".m3u8" in (parsed.path or "").lower()
    )


def is_allowed_pinterest_image(url: str) -> bool:
    parsed = urlparse(url)
    path = (parsed.path or "").lower()
    return (
        parsed.scheme == "https"
        and _pinimg_host((parsed.hostname or "").lower())
        and any(path.endswith("." + ext) for ext in _IMAGE_EXTS)
    )


def _image_ext(url: str) -> str:
    path = (urlparse(url).path or "").lower()
    for ext in _IMAGE_EXTS:
        if path.endswith("." + ext):
            return "jpg" if ext == "jpeg" else ext
    return ""


def _pinterest_best_image(images: object) -> Candidate | None:
    """أكبر صورة من قاموس images (orig أولاً إن وُجدت وصالحت)."""
    if not isinstance(images, dict):
        return None
    ordered = [images.get("orig")] + list(images.values())
    best: Candidate | None = None
    for entry in ordered:
        if not isinstance(entry, dict):
            continue
        url = entry.get("url")
        if not isinstance(url, str) or not is_allowed_pinterest_image(url):
            continue
        width = entry.get("width")
        height = entry.get("height")
        cand = Candidate(
            url,
            int(width) if isinstance(width, (int, float)) else 0,
            int(height) if isinstance(height, (int, float)) else 0,
            _image_ext(url),
        )
        if entry is images.get("orig"):
            return cand
        if best is None or cand.width * cand.height > best.width * best.height:
            best = cand
    return best


def _pinterest_video_list(video_list: object) -> tuple[list[Candidate], str | None, float | None]:
    """(مرشحو MP4، رابط HLS، المدة بالثواني) من video_list بينترست."""
    candidates: list[Candidate] = []
    hls_url = None
    duration = None
    if not isinstance(video_list, dict):
        return candidates, hls_url, duration
    seen: set[str] = set()
    for format_id, entry in video_list.items():
        if not isinstance(entry, dict):
            continue
        url = entry.get("url")
        if not isinstance(url, str) or url in seen:
            continue
        raw_duration = entry.get("duration")
        if isinstance(raw_duration, (int, float)) and raw_duration > 0:
            duration = float(raw_duration) / 1000.0
        if is_allowed_pinterest_media(url):
            seen.add(url)
            width, height = entry.get("width"), entry.get("height")
            candidates.append(Candidate(
                url,
                int(width) if isinstance(width, (int, float)) else 0,
                int(height) if isinstance(height, (int, float)) else 0,
            ))
        elif hls_url is None and is_allowed_pinterest_hls(url):
            hls_url = url
    return candidates, hls_url, duration


def parse_pinterest_pin(data: object) -> dict:
    """تحليل بيانات دبوس بينترست (PinResource) دون اختراع.

    يعيد: kind (video|image|gallery|embed|none)، title، thumbnail،
    duration، video_candidates، hls_url، images (مرشحو صور مرتبة)،
    embed_domain، note (ملاحظة صدق للمختلط/القصصي).
    دبوس القصة/الفكرة (story_pin_data): تُجمع وسائط كتله كلها؛ صور
    فقط = ألبوم، فيديو وحيد = فيديو، مختلط = الصور مع ملاحظة صريحة
    (أو أول فيديو إن لم توجد صور). الكاروسيل (carousel_data) كل صوره.
    """
    out: dict = {
        "kind": "none", "title": None, "thumbnail": None, "duration": None,
        "video_candidates": [], "hls_url": None, "images": [],
        "embed_domain": None, "note": "",
    }
    if not isinstance(data, dict):
        return out
    for key in ("title", "grid_title"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            out["title"] = value.strip()
            break
    cover = _pinterest_best_image(data.get("images"))
    if cover is not None:
        out["thumbnail"] = cover.url

    embed = data.get("embed")
    domain = str(data.get("domain") or "")
    if isinstance(embed, dict) and isinstance(embed.get("src"), str) \
            and domain.lower() != "uploaded by user":
        out["kind"] = "embed"
        out["embed_domain"] = _host(embed["src"]) or domain or None
        return out

    videos = data.get("videos")
    video_list = videos.get("video_list") if isinstance(videos, dict) else None
    candidates, hls_url, duration = _pinterest_video_list(video_list)
    if candidates or hls_url:
        out.update(kind="video", video_candidates=candidates,
                   hls_url=hls_url, duration=duration)
        return out

    # كاروسيل بينترست: كل خاناته بالترتيب، إزالة المكرر بالمسار
    carousel = data.get("carousel_data")
    slots = carousel.get("carousel_slots") if isinstance(carousel, dict) else None
    if isinstance(slots, list) and slots:
        images: list[Candidate] = []
        seen_paths: set[str] = set()
        for slot in slots:
            if not isinstance(slot, dict):
                continue
            cand = _pinterest_best_image(slot.get("images"))
            if cand is None:
                continue
            path = urlparse(cand.url).path or cand.url
            if path in seen_paths:
                continue
            seen_paths.add(path)
            images.append(cand)
        if images:
            out.update(kind="gallery" if len(images) > 1 else "image",
                       images=images)
            return out

    # دبوس قصة/فكرة: وسائط كل الصفحات والكتل
    story = data.get("story_pin_data")
    pages = story.get("pages") if isinstance(story, dict) else None
    if isinstance(pages, list) and pages:
        images = []
        seen_paths = set()
        story_videos: list[Candidate] = []
        story_hls = None
        story_duration = None
        for page in pages:
            blocks = page.get("blocks") if isinstance(page, dict) else None
            if not isinstance(blocks, list):
                continue
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                block_video = block.get("video")
                block_list = (block_video.get("video_list")
                              if isinstance(block_video, dict) else None)
                cands, hls, dur = _pinterest_video_list(block_list)
                story_videos.extend(cands)
                story_hls = story_hls or hls
                story_duration = story_duration or dur
                block_image = block.get("image")
                cand = _pinterest_best_image(
                    block_image.get("images")
                    if isinstance(block_image, dict) else None)
                if cand is not None:
                    path = urlparse(cand.url).path or cand.url
                    if path not in seen_paths:
                        seen_paths.add(path)
                        images.append(cand)
        if images and (story_videos or story_hls):
            out.update(
                kind="gallery" if len(images) > 1 else "image",
                images=images,
                note=("هذا دبوس قصة/فكرة مختلط (صور وفيديو)؛ نزّلنا "
                      "الصور كلها، والفيديو داخله لم يُضمَّن."),
            )
            return out
        if images:
            out.update(kind="gallery" if len(images) > 1 else "image",
                       images=images)
            return out
        if story_videos or story_hls:
            out.update(kind="video", video_candidates=story_videos,
                       hls_url=story_hls, duration=story_duration)
            return out

    if cover is not None:
        out.update(kind="image", images=[cover])
    return out


# --------------------------------------------------------------- Reddit

def is_reddit_host(host: str | None) -> bool:
    h = (host or "").lower()
    return (
        h == "reddit.com" or h.endswith(".reddit.com")
        or h in ("redd.it", "v.redd.it", "i.redd.it", "preview.redd.it",
                 "external-preview.redd.it")
    )


def reddit_post_id(url: str) -> str | None:
    """معرّف المنشور من /r/<sub>/comments/<id> أو /comments/<id> أو redd.it/<id>."""
    host = _host(url)
    if not is_reddit_host(host) or host in ("v.redd.it", "i.redd.it",
                                            "preview.redd.it",
                                            "external-preview.redd.it"):
        return None
    parts = _path_parts(url)
    if host == "redd.it":
        if len(parts) == 1 and re.match(r"^[A-Za-z0-9]{4,16}$", parts[0]):
            return parts[0]
        return None
    for i in range(len(parts) - 1):
        if parts[i] == "comments" and re.match(r"^[A-Za-z0-9]{4,16}$", parts[i + 1]):
            return parts[i + 1]
    return None


def reddit_video_id(url: str) -> str | None:
    """معرّف v.redd.it المباشر إن كان الرابط نفسه رابط فيديو ريديت."""
    if _host(url) != "v.redd.it":
        return None
    parts = _path_parts(url)
    if parts and re.match(r"^[A-Za-z0-9]{4,32}$", parts[0]):
        return parts[0]
    return None


def is_reddit_direct_image(url: str) -> bool:
    return _host(url) == "i.redd.it" and is_allowed_reddit_image(url)


def is_reddit_url(url: str) -> bool:
    if urlparse(url).scheme != "https":
        return False
    return (reddit_post_id(url) is not None
            or reddit_video_id(url) is not None
            or is_reddit_direct_image(url))


def is_allowed_reddit_media(url: str) -> bool:
    """فقط https MP4 على v.redd.it بعينه."""
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and (parsed.hostname or "").lower() == "v.redd.it"
        and (parsed.path or "").lower().endswith(".mp4")
    )


def is_allowed_reddit_hls(url: str) -> bool:
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and (parsed.hostname or "").lower() == "v.redd.it"
        and ".m3u8" in (parsed.path or "").lower()
    )


def is_allowed_reddit_image(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()
    return (
        parsed.scheme == "https"
        and host in ("i.redd.it", "preview.redd.it",
                     "external-preview.redd.it")
        and any(path.endswith("." + ext) for ext in _IMAGE_EXTS)
    )


def _reddit_gallery_images(post: dict) -> list[Candidate]:
    """صور المعرض بترتيب gallery_data من media_metadata (الأصلية s)."""
    gallery = post.get("gallery_data")
    items = gallery.get("items") if isinstance(gallery, dict) else None
    metadata = post.get("media_metadata")
    if not isinstance(items, list) or not isinstance(metadata, dict):
        return []
    images: list[Candidate] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        media_id = item.get("media_id")
        entry = metadata.get(media_id) if isinstance(media_id, str) else None
        if not isinstance(entry, dict) or entry.get("status") not in (None, "valid"):
            continue
        source = entry.get("s")
        if not isinstance(source, dict):
            continue
        url = source.get("u") or source.get("gif")
        if not isinstance(url, str):
            continue
        url = html_lib.unescape(url)
        if not is_allowed_reddit_image(url):
            continue
        path = urlparse(url).path or url
        if path in seen:
            continue
        seen.add(path)
        width, height = source.get("x"), source.get("y")
        images.append(Candidate(
            url,
            int(width) if isinstance(width, (int, float)) else 0,
            int(height) if isinstance(height, (int, float)) else 0,
            _image_ext(url),
        ))
    return images


def parse_reddit_post(post: object) -> dict:
    """تحليل منشور ريديت (من .json) دون اختراع ودون تجاوز قيود العمر.

    يعيد: kind (video|image|gallery|link|text|nsfw|removed|none)،
    title، thumbnail، duration، hls_url، fallback (مرشح MP4)، images،
    link_domain. المنشور المعاد نشره (crosspost) يُحلَّل من أصله.
    """
    out: dict = {
        "kind": "none", "title": None, "thumbnail": None, "duration": None,
        "hls_url": None, "fallback": None, "images": [], "link_domain": None,
    }
    if not isinstance(post, dict):
        return out
    parents = post.get("crosspost_parent_list")
    if isinstance(parents, list) and parents and isinstance(parents[0], dict):
        merged = dict(parents[0])
        if post.get("title"):
            merged["title"] = post["title"]
        return parse_reddit_post(merged)
    title = post.get("title")
    if isinstance(title, str) and title.strip():
        out["title"] = title.strip()
    thumb = post.get("thumbnail")
    if isinstance(thumb, str) and is_allowed_reddit_image(thumb):
        out["thumbnail"] = thumb
    if post.get("over_18"):
        out["kind"] = "nsfw"
        return out
    if post.get("removed_by_category") or post.get("author") == "[deleted]":
        out["kind"] = "removed"
        return out

    for media_key in ("secure_media", "media"):
        media = post.get(media_key)
        reddit_video = media.get("reddit_video") if isinstance(media, dict) else None
        if isinstance(reddit_video, dict):
            hls = reddit_video.get("hls_url")
            fallback = reddit_video.get("fallback_url")
            duration = reddit_video.get("duration")
            if isinstance(duration, (int, float)) and duration > 0:
                out["duration"] = float(duration)
            if isinstance(hls, str) and is_allowed_reddit_hls(hls):
                out["hls_url"] = hls
            if isinstance(fallback, str) and is_allowed_reddit_media(fallback):
                width, height = reddit_video.get("width"), reddit_video.get("height")
                out["fallback"] = Candidate(
                    fallback,
                    int(width) if isinstance(width, (int, float)) else 0,
                    int(height) if isinstance(height, (int, float)) else 0,
                )
            if out["hls_url"] or out["fallback"]:
                out["kind"] = "video"
                return out

    images = _reddit_gallery_images(post)
    if images:
        out.update(kind="gallery" if len(images) > 1 else "image",
                   images=images)
        if out["thumbnail"] is None:
            out["thumbnail"] = images[0].url
        return out

    dest = post.get("url_overridden_by_dest") or post.get("url")
    if isinstance(dest, str) and dest:
        if is_allowed_reddit_image(dest):
            out.update(kind="image", images=[Candidate(dest, ext=_image_ext(dest))])
            if out["thumbnail"] is None:
                out["thumbnail"] = dest
            return out
        video_id = reddit_video_id(dest)
        if video_id:
            out.update(kind="video",
                       hls_url=f"https://v.redd.it/{video_id}/HLSPlaylist.m3u8")
            return out
        if not post.get("is_self"):
            out.update(kind="link", link_domain=_host(dest) or None)
            return out
    if post.get("is_self"):
        out["kind"] = "text"
    return out


def extract_reddit_post(payload: object) -> dict | None:
    """أول منشور من رد .json (قائمة [منشور، تعليقات] أو Listing)."""
    def from_listing(node: object) -> dict | None:
        if isinstance(node, dict):
            data = node.get("data")
            if isinstance(data, dict):
                children = data.get("children")
                if isinstance(children, list):
                    for child in children:
                        if isinstance(child, dict) \
                                and isinstance(child.get("data"), dict) \
                                and child.get("kind") == "t3":
                            return child["data"]
                if node.get("kind") == "t3":
                    return data
        return None

    if isinstance(payload, list):
        for node in payload:
            found = from_listing(node)
            if found is not None:
                return found
        return None
    return from_listing(payload)


# ------------------------------------------------- Instagram photo posts

def is_allowed_cdn_image(url: str) -> bool:
    """فقط https صورة على cdninstagram/fbcdn، دون static/rsrc placeholder."""
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    cdn = (
        host == "cdninstagram.com" or host.endswith(".cdninstagram.com")
        or host == "fbcdn.net" or host.endswith(".fbcdn.net")
    )
    if not cdn or host == "static.cdninstagram.com":
        return False
    path = (parsed.path or "").lower()
    if "rsrc.php" in path:
        return False
    return any(path.endswith("." + ext) for ext in _IMAGE_EXTS)


def _largest_image_candidate(array_json: str) -> Candidate | None:
    """أكبر مرشح صورة من مصفوفة candidates داخل image_versions2."""
    best: Candidate | None = None
    i = 0
    while i < len(array_json):
        open_at = array_json.find("{", i)
        if open_at < 0:
            break
        close = _matching_bracket(array_json, open_at, "{", "}")
        if close < 0:
            break
        obj = array_json[open_at:close + 1]
        i = close + 1
        raw = _string_field(obj, "url")
        if raw is None:
            continue
        url = unescape_json(raw)
        if not is_allowed_cdn_image(url):
            continue
        width_m = _WIDTH_RE.search(obj)
        height_m = _HEIGHT_RE.search(obj)
        cand = Candidate(
            url,
            int(width_m.group(1)) if width_m else 0,
            int(height_m.group(1)) if height_m else 0,
            _image_ext(url),
        )
        if best is None or cand.width * cand.height > best.width * best.height:
            best = cand
    return best


def _image_versions2_candidate(html: str, start: int = 0) -> Candidate | None:
    """أكبر صورة من أول image_versions2 بعد الموضع start."""
    key = html.find('"image_versions2"', start)
    if key < 0:
        return None
    cand_key = html.find('"candidates"', key)
    if cand_key < 0 or cand_key - key > 256:
        return None
    open_at = html.find("[", cand_key)
    if open_at < 0:
        return None
    close = _matching_bracket(html, open_at, "[", "]")
    if close < 0:
        return None
    return _largest_image_candidate(html[open_at:close + 1])


def parse_instagram_media(
    html: str | None, target_tier: int = 0, audio_only: bool = False,
) -> dict:
    """عناصر منشور /p/ المعروضة كلها بالترتيب: صور وفيديو مختلطاً.

    يعيد {"items": [{"kind": "image"|"video", "candidate": Candidate}],
    "missing": أطفال بلا وسائط معروضة, "carousel": bool}.
    أطفال الكاروسيل يُقرأون من carousel_media فقط مقسّمين بعلامة
    __typename كما في التطبيق (غلاف المنشور المكرر خارج المصفوفة لا
    يُحسب): طفل الفيديو من video_versions بدرجة الجودة المطلوبة، وطفل
    الصورة بأكبر مرشحي image_versions2. طفل بلا رابط معروض يُعدّ
    missing ولا تُستبدل صورته المصغرة بفيديوه المحجوب. بلا كاروسيل:
    صورة مفردة من أول image_versions2، وإلا og:image احتياطاً أصغر.
    """
    out: dict = {"items": [], "missing": 0, "carousel": False}
    if not html:
        return out
    key = html.find('"carousel_media"')
    if key >= 0:
        open_at = html.find("[", key)
        if open_at >= 0:
            close = _matching_bracket(html, open_at, "[", "]")
            if close >= 0:
                array = html[open_at:close + 1]
                items: list[dict] = []
                seen_paths: set[str] = set()
                missing = 0
                marker = '"__typename":"XIGPolaris'
                search_from = 0
                while True:
                    at = array.find(marker, search_from)
                    if at < 0:
                        break
                    nxt = array.find(marker, at + len(marker))
                    child = array[at:nxt if nxt >= 0 else len(array)]
                    search_from = at + len(marker)
                    video_child = child.startswith(
                        '"__typename":"XIGPolarisVideoMedia"')
                    cand: Candidate | None = None
                    kind = "image"
                    if video_child:
                        kind = "video"
                        cand = select_candidate(
                            parse_video_versions(child),
                            target_tier, audio_only)
                    else:
                        cand = _image_versions2_candidate(child)
                        if cand is None and '"video_versions"' in child:
                            kind = "video"
                            cand = select_candidate(
                                parse_video_versions(child),
                                target_tier, audio_only)
                    if cand is None:
                        missing += 1
                        continue
                    path = urlparse(cand.url).path or cand.url
                    if path in seen_paths:
                        continue
                    seen_paths.add(path)
                    items.append({"kind": kind, "candidate": cand})
                if items or missing:
                    out.update(items=items, missing=missing, carousel=True)
                    return out
    single = _image_versions2_candidate(html)
    if single is not None:
        out["items"] = [{"kind": "image", "candidate": single}]
        return out
    og = parse_og_tag(html, "og:image")
    if og and is_allowed_cdn_image(unescape_json(og)):
        url = unescape_json(og)
        out["items"] = [{
            "kind": "image",
            "candidate": Candidate(url, ext=_image_ext(url)),
        }]
    return out


def parse_instagram_images(html: str | None) -> dict:
    """صور المنشور فقط وعدد أطفال الفيديو (توافق للمسارات القديمة)."""
    media = parse_instagram_media(html)
    return {
        "images": [i["candidate"] for i in media["items"]
                   if i["kind"] == "image"],
        "video_children": sum(
            1 for i in media["items"] if i["kind"] == "video"),
    }


def parse_instagram_story_media(
    html: str | None, target_tier: int = 0, audio_only: bool = False,
) -> dict:
    """وسائط ستوري/هايلايت المعروضة فعلاً في الصفحة، إن عُرضت أصلاً.

    يعيد {"items": [{"kind","candidate"}...], "thumbnail": url|None}.
    المصدر الوحيد: مصفوفات video_versions (بدرجة الجودة/MP3) وأكبر
    مرشحي image_versions2 — أبداً og:image، فهي في صفحة الستوري
    صورة الحساب الشخصية لا المحتوى (مثبت 2026-12-20: صفحة ستوري
    حساب عام بلا أي video_versions/image_versions2 وog:image صورة
    شخصية 240×240). صورة تسبق فيديو مباشرة هي غلافه فلا تُحسب
    عنصراً مستقلاً (تصلح مصغّراً للمعاينة فقط)، والمكرر بالمسار
    يُدمج. عدة عناصر معروضة فعلاً (هايلايت) تبقى كلها بالترتيب.
    """
    out: dict = {"items": [], "thumbnail": None}
    if not html:
        return out
    events: list[tuple[int, str, Candidate]] = []

    search_from = 0
    seen_video_sets: set[tuple[str, ...]] = set()
    while True:
        key = html.find('"video_versions"', search_from)
        if key < 0:
            break
        search_from = key + len('"video_versions"')
        open_at = html.find("[", key)
        if open_at < 0:
            break
        close = _matching_bracket(html, open_at, "[", "]")
        if close < 0:
            break
        candidates = _parse_candidate_array(html[open_at:close + 1])
        if not candidates:
            continue
        identity = tuple(sorted(
            urlparse(c.url).path or c.url for c in candidates))
        if identity in seen_video_sets:
            continue
        seen_video_sets.add(identity)
        chosen = select_candidate(candidates, target_tier, audio_only)
        if chosen is not None:
            events.append((key, "video", chosen))

    search_from = 0
    seen_image_paths: set[str] = set()
    while True:
        key = html.find('"image_versions2"', search_from)
        if key < 0:
            break
        search_from = key + len('"image_versions2"')
        cand = _image_versions2_candidate(html, key)
        if cand is None:
            continue
        path = urlparse(cand.url).path or cand.url
        if path in seen_image_paths:
            continue
        seen_image_paths.add(path)
        events.append((key, "image", cand))

    events.sort(key=lambda e: e[0])
    items: list[dict] = []
    for index, (_pos, kind, cand) in enumerate(events):
        if kind == "image" and index + 1 < len(events) \
                and events[index + 1][1] == "video":
            # غلاف الفيديو التالي، لا صورة مستقلة
            if out["thumbnail"] is None:
                out["thumbnail"] = cand.url
            continue
        items.append({"kind": kind, "candidate": cand})
        if kind == "image" and out["thumbnail"] is None:
            out["thumbnail"] = cand.url
    out["items"] = items
    return out


# ------------------------------------------- Instagram guest story JSON
# ردود JSON من واجهة إنستغرام العامة كضيف (بلا تسجيل دخول وبلا حسابات):
# web_profile_info لحل اسم المستخدم، وreels_media لعناصر الستوري/الهايلايت.
# دوال نقية على dict مفكوك؛ روابط الوسائط لا تمر إلا من قوائم سماح
# cdninstagram/fbcdn نفسها (https وامتداد صريح)، فلا مضيف شبيه ولا
# صورة شخصية (profile_pic_url لا تُقرأ هنا أصلاً).

def _json_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def parse_instagram_profile_info(data) -> dict | None:
    """{id, is_private, username} من web_profile_info، أو None إن غاب.

    المعرّف رقمي حصراً قبل استعماله في أي رابط لاحق؛ غير الرقمي يُرفض
    كأنه غائب فلا يُبنى رابط من قيمة غير موثوقة.
    """
    if not isinstance(data, dict):
        return None
    user = (data.get("data") or {}).get("user") \
        if isinstance(data.get("data"), dict) else None
    if not isinstance(user, dict):
        return None
    user_id = str(user.get("id") or "")
    if not user_id.isdigit():
        return None
    username = user.get("username")
    return {
        "id": user_id,
        "is_private": bool(user.get("is_private")),
        "username": username if isinstance(username, str) else None,
    }


def _guest_image_candidate(item: dict) -> Candidate | None:
    """أكبر مرشحي image_versions2.candidates المسموحين، أو None."""
    versions = item.get("image_versions2")
    candidates = versions.get("candidates") \
        if isinstance(versions, dict) else None
    if not isinstance(candidates, list):
        return None
    best: Candidate | None = None
    for cand in candidates:
        if not isinstance(cand, dict):
            continue
        url = cand.get("url")
        if not isinstance(url, str) or not is_allowed_cdn_image(url):
            continue
        parsed_cand = Candidate(
            url,
            _json_int(cand.get("width")),
            _json_int(cand.get("height")),
            _image_ext(url),
            max(0, _json_int(cand.get("size"))),
        )
        if best is None or (parsed_cand.width * parsed_cand.height
                            > best.width * best.height):
            best = parsed_cand
    return best


def _guest_video_candidates(item: dict) -> list[Candidate]:
    versions = item.get("video_versions")
    if not isinstance(versions, list):
        return []
    out: list[Candidate] = []
    seen: set[str] = set()
    for cand in versions:
        if not isinstance(cand, dict):
            continue
        url = cand.get("url")
        if not isinstance(url, str) or not is_allowed_cdn_mp4(url) \
                or url in seen:
            continue
        seen.add(url)
        out.append(Candidate(
            url,
            _json_int(cand.get("width")),
            _json_int(cand.get("height")),
            "",
            max(0, _json_int(cand.get("size"))),
        ))
    return out


def parse_instagram_reels_media(
    data, target_tier: int = 0, audio_only: bool = False,
) -> dict:
    """عناصر reels_media[0].items كلها بالترتيب الأصلي.

    يعيد {"items": [{"kind", "candidate", "position", "pk", "thumbnail",
    "duration"}], "missing": عدد بلا وسائط مسموحة, "total": الكل}.
    position هو موضع العنصر الأصلي (1..n) فيبقى ترقيم ZIP صحيحاً حتى
    لو تعذر عنصر وسطي. الفيديو (media_type 2 أو video_versions) بدرجة
    الجودة المطلوبة/الأصغر لـMP3 وغلافه مصغّر فقط؛ الصورة بأكبر مرشح.
    عنصر فيديو بلا رابط مسموح يُعدّ missing ولا يُستبدل بغلافه.
    """
    out: dict = {"items": [], "missing": 0, "total": 0}
    if not isinstance(data, dict):
        return out
    reels = data.get("reels_media")
    if not isinstance(reels, list) or not reels \
            or not isinstance(reels[0], dict):
        return out
    raw_items = reels[0].get("items")
    if not isinstance(raw_items, list):
        return out
    out["total"] = len(raw_items)
    for position, item in enumerate(raw_items, start=1):
        if not isinstance(item, dict):
            out["missing"] += 1
            continue
        pk = str(item.get("pk") or item.get("id") or "")
        poster = _guest_image_candidate(item)
        is_video = _json_int(item.get("media_type")) == 2 \
            or bool(item.get("video_versions"))
        if is_video:
            chosen = select_candidate(
                _guest_video_candidates(item), target_tier, audio_only)
            if chosen is None:
                out["missing"] += 1
                continue
            out["items"].append({
                "kind": "video",
                "candidate": chosen,
                "position": position,
                "pk": pk,
                "thumbnail": poster.url if poster else None,
                "duration": item.get("video_duration")
                if isinstance(item.get("video_duration"), (int, float))
                else None,
            })
        else:
            if poster is None:
                out["missing"] += 1
                continue
            out["items"].append({
                "kind": "image",
                "candidate": poster,
                "position": position,
                "pk": pk,
                "thumbnail": poster.url,
                "duration": None,
            })
    return out


def instagram_guest_require_login(status: int, data, text: str = "") -> bool:
    """هل الرد طلب تسجيل دخول صريح (401/403 أو require_login)؟"""
    if status in (401, 403):
        return True
    if isinstance(data, dict):
        message = str(data.get("message") or "").lower()
        if "require_login" in message or "login_required" in message:
            return True
        if data.get("require_login") is True:
            return True
    lowered = (text or "").lower()
    return "require_login" in lowered or "login_required" in lowered


# --------------------------------------------------------------- Bilibili
#
# صفحة www.bilibili.com ترد 412 (حماية روبوتات) على yt-dlp من مراكز
# البيانات (مثبت حياً 2026-12-25 محلياً وعلى Render)، فالمسار الأساسي
# واجهة بيليبيلي العامة المجهولة (view + playurl بلا كوكيز/تسجيل دخول)
# وyt-dlp احتياطاً عند فشل غير حاسم. الأنمي (bangumi) والدورات المدفوعة
# (cheese) والبث والحسابات رسائل حاسمة سريعة، ومتعدد الأجزاء جزء واحد
# فقط بحسب ?p= (الافتراضي الأول).

_BILIBILI_PAGE_HOSTS = ("bilibili.com", "www.bilibili.com", "m.bilibili.com")
_BILI_BV_RE = re.compile(r"^[Bb][Vv]([0-9A-Za-z]{10})$")
_BILI_AV_RE = re.compile(r"^[Aa][Vv](\d{1,18})$")
_B23_CODE_RE = re.compile(r"^[A-Za-z0-9]{4,32}$")


def is_bilibili_host(host: str | None) -> bool:
    """أي مضيف bilibili.com (لرسائل الروابط غير المدعومة أيضاً)."""
    h = (host or "").lower()
    return h == "bilibili.com" or h.endswith(".bilibili.com") or h == "b23.tv"


def is_b23_host(host: str | None) -> bool:
    return (host or "").lower() == "b23.tv"


def bilibili_video_id(url: str) -> tuple[str, str] | None:
    """('bvid', 'BV…') أو ('aid', '123') من /video/<id>، وإلا None."""
    if _host(url) not in _BILIBILI_PAGE_HOSTS:
        return None
    parts = _path_parts(url)
    if len(parts) != 2 or parts[0] != "video":
        return None
    m = _BILI_BV_RE.match(parts[1])
    if m:
        return ("bvid", "BV" + m.group(1))
    m = _BILI_AV_RE.match(parts[1])
    if m:
        return ("aid", m.group(1))
    return None


def bilibili_part(url: str) -> int:
    """رقم الجزء من ?p= (1 افتراضياً؛ غير الصالح يُتجاهل لا يُخمَّن)."""
    try:
        raw = parse_qs(urlparse(url).query).get("p", [""])[-1]
    except ValueError:
        return 1
    if raw.isdigit():
        part = int(raw)
        if 1 <= part <= 1000:
            return part
    return 1


def bilibili_kind(url: str) -> str | None:
    """'video'/'short'/'bangumi'/'cheese'/'live'/'other' أو None لغير بيليبيلي."""
    host = _host(url)
    if not is_bilibili_host(host):
        return None
    if urlparse(url).scheme != "https":
        return "other"
    if host == "b23.tv":
        parts = _path_parts(url)
        if len(parts) == 1 and _B23_CODE_RE.match(parts[0]):
            return "short"
        return "other"
    if host == "live.bilibili.com":
        return "live"
    parts = _path_parts(url)
    if bilibili_video_id(url) is not None:
        return "video"
    if parts and parts[0] == "bangumi":
        return "bangumi"
    if parts and parts[0] in ("cheese", "course"):
        return "cheese"
    return "other"


def is_bilibili_url(url: str) -> bool:
    return bilibili_kind(url) in ("video", "short")


def bilibili_canonical_url(url: str) -> str | None:
    """رابط www نظيف بلا تتبّع، مع ?p= إن كان أكبر من 1."""
    found = bilibili_video_id(url)
    if not found or urlparse(url).scheme != "https":
        return None
    kind, video_id = found
    shown = video_id if kind == "bvid" else "av" + video_id
    part = bilibili_part(url)
    suffix = f"?p={part}" if part > 1 else ""
    return f"https://www.bilibili.com/video/{shown}{suffix}"


def is_allowed_bilibili_media(url: str) -> bool:
    """https MP4 من CDN بيليبيلي المثبت فقط (bilivideo أو مرآة Akamai)."""
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    cdn = (
        host.endswith(".bilivideo.com") or host.endswith(".bilivideo.cn")
        or bool(re.match(r"^upos-[a-z0-9-]+\.akamaized\.net$", host))
    )
    return cdn and (parsed.path or "").lower().endswith(".mp4")


def is_allowed_bilibili_thumbnail(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (
        host == "hdslb.com" or host.endswith(".hdslb.com"))


# --------------------------------------------------------------- Tumblr
#
# yt-dlp يتلقى 403 من تمبلر (مثبت حياً 2026-12-25) وصفحة المدونة
# الفرعية 403 أيضاً، لكن صفحة www.tumblr.com/<blog>/<id> بمتصفح سطح
# مكتب تعرض og:video من *.media.tumblr.com للفيديو المستضاف عندها.
# التضمين الخارجي (يوتيوب/ديلي موشن…) يُسمّى ولا يُنزَّل بصمت.

_TUMBLR_RESERVED = ("www", "api", "embed", "static", "assets", "safe")
_TUMBLR_BLOG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,31}$")
_TUMBLR_ID_RE = re.compile(r"^\d{5,25}$")


def is_tumblr_host(host: str | None) -> bool:
    h = (host or "").lower()
    return h == "tumblr.com" or h.endswith(".tumblr.com")


def tumblr_post(url: str) -> tuple[str, str] | None:
    """(المدونة، معرّف المنشور) من صيغ www والمدونة الفرعية، وإلا None."""
    host = _host(url)
    if not is_tumblr_host(host):
        return None
    parts = _path_parts(url)
    if host in ("tumblr.com", "www.tumblr.com"):
        if len(parts) >= 2 and _TUMBLR_BLOG_RE.match(parts[0]) \
                and parts[0].lower() not in _TUMBLR_RESERVED \
                and _TUMBLR_ID_RE.match(parts[1]):
            return (parts[0].lower(), parts[1])
        return None
    blog = host[: -len(".tumblr.com")]
    if blog in _TUMBLR_RESERVED or not _TUMBLR_BLOG_RE.match(blog):
        return None
    if len(parts) >= 2 and parts[0] in ("post", "video") \
            and _TUMBLR_ID_RE.match(parts[1]):
        return (blog, parts[1])
    if len(parts) >= 1 and _TUMBLR_ID_RE.match(parts[0]):
        return (blog, parts[0])
    return None


def is_tumblr_url(url: str) -> bool:
    return urlparse(url).scheme == "https" and tumblr_post(url) is not None


def tumblr_canonical_url(url: str) -> str | None:
    found = tumblr_post(url)
    if not found or urlparse(url).scheme != "https":
        return None
    blog, post_id = found
    return f"https://www.tumblr.com/{blog}/{post_id}"


def is_allowed_tumblr_media(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return (
        parsed.scheme == "https"
        and (host == "media.tumblr.com" or host.endswith(".media.tumblr.com"))
        and (parsed.path or "").lower().endswith(".mp4")
    )


def is_allowed_tumblr_thumbnail(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (
        host == "media.tumblr.com" or host.endswith(".media.tumblr.com"))


def parse_tumblr_page(html: str | None) -> dict:
    """عنوان/مصغّر/مرشح فيديو مستضاف/رابط تضمين خارجي من og: فقط."""
    out: dict = {"title": None, "thumbnail": None, "candidate": None,
                 "external": None}
    if not html:
        return out
    out["title"] = parse_og_tag(html, "og:title") or parse_html_title(html)
    thumb = parse_og_tag(html, "og:image")
    if thumb and is_allowed_tumblr_thumbnail(thumb):
        out["thumbnail"] = thumb
    video = parse_og_tag(html, "og:video") or parse_og_tag(html, "og:video:url")
    if video and is_allowed_tumblr_media(video):
        width = parse_og_tag(html, "og:video:width") or ""
        height = parse_og_tag(html, "og:video:height") or ""
        out["candidate"] = Candidate(
            video,
            int(width) if width.isdigit() else 0,
            int(height) if height.isdigit() else 0,
        )
    elif video and video.startswith("https://"):
        # تضمين خارجي: يُحفظ مضيفه فقط لتسميته في الرسالة، لا الرابط كاملاً
        out["external"] = _host(video) or None
    return out


# ------------------------------------------- TED / LinkedIn / 9GAG (yt-dlp)

def is_ted_host(host: str | None) -> bool:
    h = (host or "").lower()
    return h == "ted.com" or h.endswith(".ted.com")


def ted_kind(url: str) -> str | None:
    """'talk'/'series'/'playlist'/'other' أو None لغير TED."""
    host = _host(url)
    if not is_ted_host(host):
        return None
    if urlparse(url).scheme != "https":
        return "other"
    parts = _path_parts(url)
    if host in ("embed.ted.com", "embed-ssl.ted.com"):
        return "talk" if len(parts) >= 2 and parts[0] == "talks" else "other"
    if host not in ("ted.com", "www.ted.com") or not parts:
        return "other"
    if parts[0] == "talks" and len(parts) >= 2:
        return "talk"
    if parts[0] == "series":
        return "series"
    if parts[0] == "playlists":
        return "playlist"
    return "other"


def is_ted_url(url: str) -> bool:
    return ted_kind(url) == "talk"


def is_linkedin_host(host: str | None) -> bool:
    h = (host or "").lower()
    return h == "linkedin.com" or h.endswith(".linkedin.com")


def linkedin_kind(url: str) -> str | None:
    """'post'/'learning'/'event'/'other' أو None لغير لينكدإن."""
    host = _host(url)
    if not is_linkedin_host(host):
        return None
    if urlparse(url).scheme != "https" or host not in ("linkedin.com", "www.linkedin.com"):
        return "other"
    parts = _path_parts(url)
    if not parts:
        return "other"
    if parts[0] == "posts" and len(parts) >= 2:
        return "post"
    if parts[0] == "feed" and len(parts) >= 3 and parts[1] == "update" \
            and parts[2].startswith("urn:li:activity:"):
        return "post"
    if parts[0] == "learning":
        return "learning"
    if parts[0] == "events":
        return "event"
    return "other"


def is_linkedin_url(url: str) -> bool:
    return linkedin_kind(url) == "post"


def is_9gag_host(host: str | None) -> bool:
    h = (host or "").lower()
    return h == "9gag.com" or h.endswith(".9gag.com")


_9GAG_ID_RE = re.compile(r"^[A-Za-z0-9]{5,16}$")


def gag_id(url: str) -> str | None:
    if _host(url) not in ("9gag.com", "www.9gag.com"):
        return None
    parts = _path_parts(url)
    if len(parts) == 2 and parts[0] == "gag" and _9GAG_ID_RE.match(parts[1]):
        return parts[1]
    return None


def is_9gag_url(url: str) -> bool:
    return urlparse(url).scheme == "https" and gag_id(url) is not None


# --------------------------- منصات محجوبة من خادم الويب (تعريف + رسالة فقط)
#
# مثبت حياً 2026-12-25 من شبكة مركز بيانات: IMDb يرد 202 (WAF) ومستخرج
# yt-dlp مكسور عنده، وPexels تحدي Cloudflare ‏403، وUnsplash حماية
# Anubis ‏401/403، وVeoh صفحاته 404/مدفوعة. لا تجاوز ولا كوكيز ولا
# مفاتيح API: تعريف بالرابط ورسالة عربية حاسمة سريعة بدل تعليق/فشل غامض.

def blocked_platform(url: str) -> str | None:
    """'imdb'/'pexels'/'unsplash'/'veoh' إن كان رابط محتوى منها، وإلا None."""
    host = _host(url)
    parts = _path_parts(url)
    if host in ("imdb.com", "www.imdb.com", "m.imdb.com"):
        if parts and parts[0] in ("video", "videoplayer", "title"):
            return "imdb"
        return None
    if host in ("pexels.com", "www.pexels.com"):
        if parts and parts[0] in ("video", "photo"):
            return "pexels"
        return None
    if host in ("unsplash.com", "www.unsplash.com"):
        if parts and parts[0] in ("photos", "videos"):
            return "unsplash"
        return None
    if host in ("veoh.com", "www.veoh.com"):
        if parts and parts[0] in ("watch", "videos"):
            return "veoh"
        return None
    return None
