"""ستوري/هايلايت إنستغرام — تركيبات اصطناعية بلا روابط موقعة وبلا شبكة.

إنستغرام لا يعرض الستوري مجهولاً حتى للحسابات العامة (مثبت
2026-12-20): الصفحة بلا video_versions/image_versions2 وog:image
صورة الحساب الشخصية. المطلوب صدق: رسالة صريحة، لا صورة شخصية
تُسلَّم كمحتوى، ولا yt-dlp بعده. وإن عُرضت وسائط فعلاً تُنزَّل.

تشغيل: python3 -m pytest tests/ أو python3 tests/test_instagram_story.py
"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import fastapi  # noqa: F401
except ModuleNotFoundError:
    # app.security يستورد Request من fastapi فقط؛ الاختبار لا يحتاجها
    stub = types.ModuleType("fastapi")
    stub.Request = object
    sys.modules["fastapi"] = stub

from app import native, parsers  # noqa: E402
from app.security import DefinitiveError  # noqa: E402

IMG = "https://scontent.cdninstagram.com/v/t51.1-15/{}.jpg"
VID = "https://scontent.cdninstagram.com/v/t50.1-16/{}.mp4"
STORY_URL = ("https://www.instagram.com/stories/samer_4electronic/"
             "4055640287195067074")
HIGHLIGHT_URL = "https://www.instagram.com/stories/highlights/17912345678901234/"

# صفحة ستوري كما تُعرض مجهولاً: og:image صورة الحساب الشخصية فقط
PROFILE_ONLY_PAGE = (
    '<html><head>'
    '<meta property="og:image" content="' + IMG.format("profile_pic_240")
    + '"><meta property="og:title" content="samer_4electronic">'
    '</head><body>{"profile_pic_url":"' + IMG.format("profile_pic_240")
    + '"}</body></html>'
)

VIDEO_PAGE = (
    '<html><head><meta property="og:image" content="'
    + IMG.format("profile_pic_240") + '"></head><body>{'
    '"image_versions2":{"candidates":[{"url":"' + IMG.format("poster")
    + '","width":1080,"height":1920}]},'
    '"video_versions":['
    '{"url":"' + VID.format("story_720") + '","width":720,"height":1280},'
    '{"url":"' + VID.format("story_360") + '","width":360,"height":640}]}'
    '</body></html>'
)

IMAGE_PAGE = (
    '<html><body>{"image_versions2":{"candidates":['
    '{"url":"' + IMG.format("story_small") + '","width":320,"height":568},'
    '{"url":"' + IMG.format("story_big") + '","width":1080,"height":1920}'
    ']}}</body></html>'
)

HIGHLIGHT_PAGE = (
    '<html><body>{'
    '"image_versions2":{"candidates":[{"url":"' + IMG.format("hl_one")
    + '","width":1080,"height":1920}]},'
    '"image_versions2":{"candidates":[{"url":"' + IMG.format("hl_poster")
    + '","width":1080,"height":1920}]},'
    '"video_versions":[{"url":"' + VID.format("hl_two")
    + '","width":720,"height":1280}]}'
    '</body></html>'
)


def _with_page(html):
    """استبدال جلب الصفحة بتركيبة محلية؛ يعيد دالة الاستعادة."""
    original = native.fetch_page
    calls = []

    def fake(url, host_check, platform_ar, user_agent=None,
             is_canceled=lambda: False):
        calls.append(url)
        return native.Page(html, url)

    native.fetch_page = fake
    return calls, lambda: setattr(native, "fetch_page", original)


def test_story_url_shapes_and_canonical():
    assert parsers.instagram_kind(STORY_URL) == "story"
    assert parsers.instagram_kind(STORY_URL + "/") == "story"
    assert parsers.instagram_kind(
        "https://www.instagram.com/stories/samer_4electronic") == "story"
    assert parsers.instagram_kind(
        "https://www.instagram.com/stories/samer_4electronic/") == "story"
    assert parsers.instagram_kind(HIGHLIGHT_URL) == "highlight"
    assert parsers.is_instagram_url(STORY_URL)
    assert parsers.is_instagram_url(HIGHLIGHT_URL)
    assert parsers.instagram_username(STORY_URL) == "samer_4electronic"
    assert parsers.instagram_username(HIGHLIGHT_URL) is None
    assert parsers.instagram_code(STORY_URL) == "4055640287195067074"
    assert parsers.instagram_code(HIGHLIGHT_URL) == "17912345678901234"
    # التتبّع يُنزع واسم المستخدم والمعرّف يبقيان
    assert parsers.instagram_canonical_url(
        STORY_URL + "?igsh=abc&utm_source=share") == STORY_URL + "/"
    assert parsers.instagram_canonical_url(
        "https://instagram.com/stories/samer_4electronic?igsh=abc"
    ) == "https://www.instagram.com/stories/samer_4electronic/"
    assert parsers.instagram_canonical_url(
        HIGHLIGHT_URL + "?igsh=abc") == HIGHLIGHT_URL
    # لا embed للستوري/الهايلايت أبداً
    assert parsers.instagram_embed_url(STORY_URL) is None
    assert parsers.instagram_embed_url(HIGHLIGHT_URL) is None


def test_story_url_rejections():
    bad = [
        "http://www.instagram.com/stories/samer_4electronic/4055640287195067074",
        "https://evilinstagram.com/stories/samer_4electronic/4055640287195067074",
        "https://instagram.com.evil.com/stories/samer_4electronic/4055640287195067074",
        "https://www.instagram.com/stories/highlights/",
        "https://www.instagram.com/stories/highlights",
        "https://www.instagram.com/stories/",
        "https://www.instagram.com/stories/samer_4electronic/notdigits",
        "https://www.instagram.com/stories/samer_4electronic/4055640287195067074/extra",
        "https://www.instagram.com/stories/bad user/4055640287195067074",
        "https://www.instagram.com/s/AbCdEfGhIjK",
    ]
    for url in bad:
        assert parsers.instagram_kind(url) is None, url
        assert not parsers.is_instagram_url(url), url


def test_profile_pic_only_is_definitive_story_message():
    calls, restore = _with_page(PROFILE_ONLY_PAGE)
    try:
        try:
            native.resolve_instagram(STORY_URL, "best", lambda: False)
            raise AssertionError("expected DefinitiveError")
        except DefinitiveError as exc:
            assert exc.message == native._INSTAGRAM_STORY_LOGIN
            assert "تسجيل دخول" in exc.message
            assert "24 ساعة" in exc.message
        assert len(calls) == 1  # جلب واحد، بلا embed
    finally:
        restore()
    # لا وسائط من og:image وحدها، والتصنيف جدار تسجيل دخول لا صورة
    media = parsers.parse_instagram_story_media(PROFILE_ONLY_PAGE)
    assert media["items"] == [] and media["thumbnail"] is None
    assert parsers.instagram_classify_no_video(
        "story", PROFILE_ONLY_PAGE, None) == "LOGIN_WALL"
    assert parsers.instagram_classify_no_video(
        "highlight", PROFILE_ONLY_PAGE, None) == "LOGIN_WALL"
    # ليس نوع فيديو: main.py يعيد رفعه ولا يجرّب yt-dlp بعده
    assert not parsers.instagram_is_video_kind("story")
    assert not parsers.instagram_is_video_kind("highlight")


def test_highlight_message_has_no_24h():
    _calls, restore = _with_page(PROFILE_ONLY_PAGE)
    try:
        try:
            native.resolve_instagram(HIGHLIGHT_URL, "best", lambda: False)
            raise AssertionError("expected DefinitiveError")
        except DefinitiveError as exc:
            assert exc.message == native._INSTAGRAM_HIGHLIGHT_LOGIN
            assert "هايلايت" in exc.message
            assert "تسجيل دخول" in exc.message
            assert "24" not in exc.message
    finally:
        restore()


def test_exposed_story_video_quality_and_mp3():
    _calls, restore = _with_page(VIDEO_PAGE)
    try:
        resolved = native.resolve_instagram(STORY_URL, "best", lambda: False)
        assert resolved.kind == "video"
        assert resolved.candidate.url.endswith("/story_720.mp4")
        assert resolved.stem == (
            "Instagram-story-samer_4electronic-4055640287195067074")
        # الغلاف مصغّر معاينة فقط، لا عنصراً ولا صورة شخصية
        assert resolved.thumbnail.endswith("/poster.jpg")
        resolved = native.resolve_instagram(STORY_URL, "360", lambda: False)
        assert resolved.candidate.url.endswith("/story_360.mp4")
        resolved = native.resolve_instagram(STORY_URL, "mp3", lambda: False)
        assert resolved.candidate.url.endswith("/story_360.mp4")
    finally:
        restore()


def test_exposed_story_image_largest_candidate():
    _calls, restore = _with_page(IMAGE_PAGE)
    try:
        resolved = native.resolve_instagram(STORY_URL, "best", lambda: False)
        assert resolved.kind == "image"
        assert len(resolved.images) == 1
        assert resolved.images[0].url.endswith("/story_big.jpg")
    finally:
        restore()


def test_exposed_highlight_multiple_items_gallery():
    _calls, restore = _with_page(HIGHLIGHT_PAGE)
    try:
        resolved = native.resolve_instagram(
            HIGHLIGHT_URL, "best", lambda: False)
        assert resolved.kind == "gallery"
        assert [i["kind"] for i in resolved.items] == ["image", "video"]
        assert resolved.items[0]["candidate"].url.endswith("/hl_one.jpg")
        assert resolved.items[1]["candidate"].url.endswith("/hl_two.mp4")
        assert resolved.stem == "Instagram-highlight-17912345678901234"
    finally:
        restore()


def test_preview_story_error_and_exposed():
    _calls, restore = _with_page(PROFILE_ONLY_PAGE)
    try:
        try:
            native.native_preview(STORY_URL)
            raise AssertionError("expected DefinitiveError")
        except DefinitiveError as exc:
            assert exc.message == native._INSTAGRAM_STORY_LOGIN
    finally:
        restore()
    _calls, restore = _with_page(VIDEO_PAGE)
    try:
        preview = native.native_preview(STORY_URL)
        assert preview["kind"] == "video" and preview["count"] == 1
        assert preview["video_count"] == 1 and preview["image_count"] == 0
        assert preview["thumbnail"].endswith("/poster.jpg")
        assert "profile_pic" not in preview["thumbnail"]
    finally:
        restore()
    _calls, restore = _with_page(HIGHLIGHT_PAGE)
    try:
        preview = native.native_preview(HIGHLIGHT_URL)
        assert preview["kind"] == "gallery" and preview["count"] == 2
        assert preview["image_count"] == 1 and preview["video_count"] == 1
    finally:
        restore()


def test_reel_and_photo_regression():
    # ريلز بلا فيديو يبقى حجباً، لا صورة غلافه
    assert parsers.instagram_classify_no_video(
        "reel", PROFILE_ONLY_PAGE, None) == "BLOCKED_VIDEO"
    assert parsers.instagram_kind(
        "https://www.instagram.com/reel/AbCdEfGhIjK/") == "reel"
    assert parsers.instagram_embed_url(
        "https://www.instagram.com/reel/AbCdEfGhIjK/"
    ) == "https://www.instagram.com/reel/AbCdEfGhIjK/embed/"
    assert parsers.instagram_kind(
        "https://www.instagram.com/p/DhD3cIuEbri/") == "p"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
