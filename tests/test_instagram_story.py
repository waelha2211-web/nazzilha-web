"""ستوري/هايلايت إنستغرام — تركيبات اصطناعية بلا روابط موقعة وبلا شبكة.

محاولة ضيف نظيفة بلا حساب (bootstrap ثم web_profile_info ثم
reels_media) فوق علامات الصفحة: إن عرض إنستغرام الوسائط نُزّلت،
وإلا رسالة عربية صريحة. og:image صورة الحساب الشخصية فلا تُسلَّم
ولا تُعايَن أبداً، ولا yt-dlp بعد الخطأ الحاسم.

تشغيل: python3 -m pytest tests/ أو python3 tests/test_instagram_story.py
"""
import json
import sys
import tempfile
import types
import zipfile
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


# ---------------------------------------------------------- guest fixtures

def _profile_obj(private=False, uid="123456789"):
    return {"data": {"user": {
        "id": uid, "is_private": private,
        "username": "samer_4electronic",
        "profile_pic_url": IMG.format("profile_pic_240"),
    }}, "status": "ok"}


def _image_item(pk, tag):
    return {"pk": pk, "media_type": 1, "image_versions2": {"candidates": [
        {"url": IMG.format(tag + "_small"), "width": 320, "height": 568},
        {"url": IMG.format(tag + "_big"), "width": 1080, "height": 1920},
    ]}}


def _video_item(pk, tag, size=0):
    return {"pk": pk, "media_type": 2, "video_duration": 7.5,
            "image_versions2": {"candidates": [
                {"url": IMG.format(tag + "_poster"),
                 "width": 1080, "height": 1920}]},
            "video_versions": [
                {"url": VID.format(tag + "_720"), "width": 720,
                 "height": 1280, "size": size},
                {"url": VID.format(tag + "_360"), "width": 360,
                 "height": 640, "size": size // 2 if size else 0},
            ]}


def _reels_obj(items):
    return {"reels_media": [{"id": "reel", "items": items}],
            "status": "ok"}


_REQUIRE_LOGIN = (401, {"message": "require_login", "status": "fail"})


def _with_guest(profile=None, reels=None, boot_status=200):
    """محاكاة طلبات الضيف؛ يعيد (calls, restore). بلا شبكة أبداً.

    profile/reels: (status, obj) أو reels قاموس مضيف -> (status, obj).
    الافتراضي require_login كما يرد على مراكز البيانات غالباً.
    """
    original = native._ig_guest_get
    calls = []

    def fake(url, cookies, referer, extra_headers, is_canceled):
        calls.append({"url": url, "cookies": dict(cookies),
                      "referer": referer, "headers": extra_headers})
        if url == "https://www.instagram.com/":
            cookies.update(mid="guest-mid", csrftoken="guest-csrf")
            return native.Resource(boot_status, "<html></html>", url,
                                   cookies)
        if "web_profile_info" in url:
            status, obj = profile or _REQUIRE_LOGIN
        elif "reels_media" in url:
            if isinstance(reels, dict):
                host = "i.instagram.com" if "//i." in url \
                    else "www.instagram.com"
                status, obj = reels.get(host, _REQUIRE_LOGIN)
            else:
                status, obj = reels or _REQUIRE_LOGIN
        else:  # pragma: no cover - أي رابط آخر خطأ في التنفيذ
            raise AssertionError("unexpected guest url: " + url)
        text = obj if isinstance(obj, str) else json.dumps(obj)
        return native.Resource(status, text, url, cookies)

    native._ig_guest_get = fake
    return calls, lambda: setattr(native, "_ig_guest_get", original)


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
    guest_calls, restore_guest = _with_guest()
    calls, restore = _with_page(PROFILE_ONLY_PAGE)
    try:
        try:
            native.resolve_instagram(STORY_URL, "best", lambda: False)
            raise AssertionError("expected DefinitiveError")
        except DefinitiveError as exc:
            assert exc.message == native._INSTAGRAM_STORY_LOGIN
            assert "حاولنا" in exc.message
            assert "تسجيل دخول" in exc.message
            assert "24 ساعة" in exc.message
        assert len(calls) == 1  # صفحة واحدة، بلا embed
        # الضيف: bootstrap ثم profile رفض، فلا reels أصلاً
        assert len(guest_calls) == 2
        assert "web_profile_info" in guest_calls[1]["url"]
    finally:
        restore()
        restore_guest()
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
    guest_calls, restore_guest = _with_guest()
    _calls, restore = _with_page(PROFILE_ONLY_PAGE)
    try:
        try:
            native.resolve_instagram(HIGHLIGHT_URL, "best", lambda: False)
            raise AssertionError("expected DefinitiveError")
        except DefinitiveError as exc:
            assert exc.message == native._INSTAGRAM_HIGHLIGHT_LOGIN
            assert "هايلايت" in exc.message
            assert "تسجيل دخول" in exc.message
            assert "حاولنا" in exc.message
            assert "24" not in exc.message
        # هايلايت بلا profile؛ reels على i. ثم www مرة واحدة لكل
        reel_urls = [c["url"] for c in guest_calls
                     if "reels_media" in c["url"]]
        assert len(reel_urls) == 2
        assert "//i.instagram.com/" in reel_urls[0]
        assert "//www.instagram.com/" in reel_urls[1]
        assert "reel_ids=highlight:17912345678901234" in reel_urls[0]
    finally:
        restore()
        restore_guest()


def test_exposed_story_video_quality_and_mp3():
    _guest, restore_guest = _with_guest()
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
        restore_guest()


def test_exposed_story_image_largest_candidate():
    _guest, restore_guest = _with_guest()
    _calls, restore = _with_page(IMAGE_PAGE)
    try:
        resolved = native.resolve_instagram(STORY_URL, "best", lambda: False)
        assert resolved.kind == "image"
        assert len(resolved.images) == 1
        assert resolved.images[0].url.endswith("/story_big.jpg")
    finally:
        restore()
        restore_guest()


def test_exposed_highlight_multiple_items_gallery():
    _guest, restore_guest = _with_guest()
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
        restore_guest()


def test_preview_story_error_and_exposed():
    _guest, restore_guest = _with_guest()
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
        restore_guest()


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


# ------------------------------------------------------------- guest flow

def test_guest_profile_and_media_id_match_quality():
    items = [_image_item("111", "one"),
             _video_item("4055640287195067074_123456789", "two"),
             _image_item("333", "three")]
    calls, restore = _with_guest(
        profile=(200, _profile_obj()),
        reels=(200, _reels_obj(items)))
    try:
        resolved = native.resolve_instagram(STORY_URL, "best",
                                            lambda: False)
        # العنصر المطابق وحده (pk_userid)، بأفضل جودة وغلافه مصغّر
        assert resolved.kind == "video"
        assert resolved.candidate.url.endswith("/two_720.mp4")
        assert resolved.thumbnail.endswith("/two_poster.jpg")
        assert "profile_pic" not in resolved.thumbnail
        resolved = native.resolve_instagram(STORY_URL, "360",
                                            lambda: False)
        assert resolved.candidate.url.endswith("/two_360.mp4")
        resolved = native.resolve_instagram(STORY_URL, "mp3",
                                            lambda: False)
        assert resolved.candidate.url.endswith("/two_360.mp4")
        # ترتيب الطلبات وترويساتها وكوكيز الجلسة من bootstrap
        first = calls[:3]
        assert first[0]["url"] == "https://www.instagram.com/"
        assert "web_profile_info/?username=samer_4electronic" \
            in first[1]["url"]
        assert first[1]["referer"] == \
            "https://www.instagram.com/samer_4electronic/"
        assert first[1]["headers"]["X-IG-App-ID"] == "936619743392459"
        assert first[1]["cookies"].get("mid") == "guest-mid"
        assert first[1]["cookies"].get("csrftoken") == "guest-csrf"
        assert first[2]["url"].startswith(
            "https://i.instagram.com/api/v1/feed/reels_media/"
            "?reel_ids=123456789")
        assert first[2]["headers"]["X-IG-App-ID"] == "936619743392459"
        # نجاح i. يعني لا بديل www
        assert not any("//www.instagram.com/api/" in c["url"]
                       for c in calls if "reels_media" in c["url"])
    finally:
        restore()


def test_guest_username_only_all_items_and_preview():
    items = [_image_item("111", "one"), _video_item("222", "two"),
             _image_item("333", "three")]
    calls, restore = _with_guest(
        profile=(200, _profile_obj()),
        reels=(200, _reels_obj(items)))
    url = "https://www.instagram.com/stories/samer_4electronic/"
    try:
        resolved = native.resolve_instagram(url, "best", lambda: False)
        assert resolved.kind == "gallery"
        assert [i["kind"] for i in resolved.items] == \
            ["image", "video", "image"]
        assert [i["position"] for i in resolved.items] == [1, 2, 3]
        assert resolved.items[0]["candidate"].url.endswith("/one_big.jpg")
        assert resolved.items[1]["candidate"].url.endswith("/two_720.mp4")
        assert "ZIP" in resolved.note and "3" in resolved.note
        # MP3: أصغر فيديو للاستخراج والصور بأكبر مرشح كما هي
        resolved = native.resolve_instagram(url, "mp3", lambda: False)
        assert resolved.items[1]["candidate"].url.endswith("/two_360.mp4")
        assert resolved.items[0]["candidate"].url.endswith("/one_big.jpg")
        preview = native.native_preview(url)
        assert preview["kind"] == "gallery" and preview["count"] == 3
        assert preview["image_count"] == 2
        assert preview["video_count"] == 1
        assert preview["thumbnail"].endswith("/one_big.jpg")
        assert "profile_pic" not in preview["thumbnail"]
    finally:
        restore()


def test_guest_id_not_found_delivers_all_current_with_note():
    items = [_image_item("111", "one"), _video_item("222", "two")]
    _calls, restore = _with_guest(
        profile=(200, _profile_obj()),
        reels=(200, _reels_obj(items)))
    try:
        resolved = native.resolve_instagram(STORY_URL, "best",
                                            lambda: False)
        assert resolved.kind == "gallery"
        assert len(resolved.items) == 2
        assert "ما عاد" in resolved.note and "ZIP" in resolved.note
    finally:
        restore()


def test_guest_highlight_skips_profile():
    items = [_video_item("111", "hlone"), _image_item("222", "hltwo")]
    calls, restore = _with_guest(reels=(200, _reels_obj(items)))
    try:
        resolved = native.resolve_instagram(HIGHLIGHT_URL, "best",
                                            lambda: False)
        assert resolved.kind == "gallery"
        assert [i["position"] for i in resolved.items] == [1, 2]
        assert resolved.thumbnail.endswith("/hlone_poster.jpg")
        assert not any("web_profile_info" in c["url"] for c in calls)
        assert any("reel_ids=highlight:17912345678901234" in c["url"]
                   for c in calls)
        preview = native.native_preview(HIGHLIGHT_URL)
        assert preview["count"] == 2 and preview["video_count"] == 1
        assert preview["image_count"] == 1
    finally:
        restore()


def test_guest_private_account_definitive_no_reels():
    calls, restore = _with_guest(
        profile=(200, _profile_obj(private=True)))
    page_calls, restore_page = _with_page(VIDEO_PAGE)
    try:
        try:
            native.resolve_instagram(STORY_URL, "best", lambda: False)
            raise AssertionError("expected DefinitiveError")
        except DefinitiveError as exc:
            assert exc.message == native._INSTAGRAM_PRIVATE
            assert "خاص" in exc.message
        assert not any("reels_media" in c["url"] for c in calls)
        assert page_calls == []  # الخاص حاسم: لا صفحة بعده
    finally:
        restore_page()
        restore()


def test_guest_require_login_both_hosts_then_fallback_message():
    items = []
    calls, restore = _with_guest(
        profile=(200, _profile_obj()),
        reels={"i.instagram.com": _REQUIRE_LOGIN,
               "www.instagram.com": _REQUIRE_LOGIN})
    _page, restore_page = _with_page(PROFILE_ONLY_PAGE)
    try:
        try:
            native.resolve_instagram(STORY_URL, "best", lambda: False)
            raise AssertionError("expected DefinitiveError")
        except DefinitiveError as exc:
            assert "حاولنا، وإنستغرام ما عرض الوسائط دون تسجيل دخول" \
                in exc.message
        reel_urls = [c["url"] for c in calls if "reels_media" in c["url"]]
        assert len(reel_urls) == 2  # i. ثم www مرة واحدة، بلا حلقة
        assert items == []
    finally:
        restore_page()
        restore()


def test_guest_429_stops_immediately():
    # 429 عند profile: لا reels ولا صفحة
    calls, restore = _with_guest(profile=(429, {"message": "rate"}))
    page_calls, restore_page = _with_page(VIDEO_PAGE)
    try:
        try:
            native.native_preview(STORY_URL)
            raise AssertionError("expected DefinitiveError")
        except DefinitiveError as exc:
            assert "429" in exc.message and "حاولنا" in exc.message
        assert len(calls) == 2
        assert page_calls == []
    finally:
        restore_page()
        restore()
    # 429 عند reels على i.: لا بديل www
    calls, restore = _with_guest(
        profile=(200, _profile_obj()),
        reels={"i.instagram.com": (429, {"message": "rate"}),
               "www.instagram.com": (200, _reels_obj(
                   [_image_item("1", "x")]))})
    try:
        try:
            native.resolve_instagram(STORY_URL, "best", lambda: False)
            raise AssertionError("expected DefinitiveError")
        except DefinitiveError as exc:
            assert "429" in exc.message
        reel_urls = [c["url"] for c in calls if "reels_media" in c["url"]]
        assert len(reel_urls) == 1
    finally:
        restore()
    # 429 عند bootstrap نفسه
    calls, restore = _with_guest(boot_status=429)
    try:
        try:
            native.resolve_instagram(HIGHLIGHT_URL, "best",
                                     lambda: False)
            raise AssertionError("expected DefinitiveError")
        except DefinitiveError as exc:
            assert "429" in exc.message
        assert len(calls) == 1
    finally:
        restore()


def test_guest_www_variant_once_when_i_inconclusive():
    calls, restore = _with_guest(
        profile=(200, _profile_obj()),
        reels={"i.instagram.com": _REQUIRE_LOGIN,
               "www.instagram.com": (200, _reels_obj(
                   [_image_item("4055640287195067074", "only")]))})
    try:
        resolved = native.resolve_instagram(STORY_URL, "best",
                                            lambda: False)
        assert resolved.kind == "image"
        assert resolved.images[0].url.endswith("/only_big.jpg")
        reel_urls = [c["url"] for c in calls if "reels_media" in c["url"]]
        assert len(reel_urls) == 2
    finally:
        restore()


def test_guest_lookalike_media_rejected_positions_kept():
    evil_video = {"pk": "111", "media_type": 2, "video_versions": [
        {"url": "https://scontent.cdninstagram.com.evil.com/x.mp4",
         "width": 720, "height": 1280},
        {"url": "http://scontent.cdninstagram.com/x.mp4",
         "width": 720, "height": 1280},
        {"url": "https://evilfbcdn.net/x.mp4",
         "width": 720, "height": 1280},
    ], "image_versions2": {"candidates": [
        {"url": "https://instagram.com.evil.com/pic.jpg",
         "width": 1080, "height": 1920}]}}
    good = _image_item("222", "good")
    media = parsers.parse_instagram_reels_media(
        _reels_obj([evil_video, good]))
    assert media["total"] == 2 and media["missing"] == 1
    assert [i["position"] for i in media["items"]] == [2]
    assert media["items"][0]["candidate"].url.endswith("/good_big.jpg")
    # معرّف مستخدم غير رقمي لا يُبنى عليه رابط
    assert parsers.parse_instagram_profile_info(
        _profile_obj(uid="123;evil")) is None
    info = parsers.parse_instagram_profile_info(
        _profile_obj(private=True))
    assert info == {"id": "123456789", "is_private": True,
                    "username": "samer_4electronic"}


def test_guest_preview_size_and_real_thumbnail():
    _calls, restore = _with_guest(
        profile=(200, _profile_obj()),
        reels=(200, _reels_obj([
            _video_item("4055640287195067074", "sized", size=12345)])))
    try:
        preview = native.native_preview(STORY_URL)
        assert preview["kind"] == "video" and preview["count"] == 1
        assert preview["thumbnail"].endswith("/sized_poster.jpg")
        assert preview["approx_size"] == 12345
        assert preview["duration"] == 7.5
    finally:
        restore()


def _import_main_with_stubs():
    """استيراد app.main ببدائل خفيفة إن غابت fastapi محلياً."""
    if "app.main" in sys.modules:
        return sys.modules["app.main"]
    try:
        import fastapi
        if not hasattr(fastapi, "FastAPI"):
            raise ModuleNotFoundError("fastapi stub only")
    except ModuleNotFoundError:
        fastapi_stub = types.ModuleType("fastapi")

        class _FastAPI:
            def __init__(self, **_kw):
                pass

            def _decorator(self, *_a, **_kw):
                return lambda fn: fn

            middleware = _decorator
            exception_handler = _decorator
            get = _decorator
            post = _decorator

        fastapi_stub.FastAPI = _FastAPI
        fastapi_stub.Request = object
        concurrency = types.ModuleType("fastapi.concurrency")
        concurrency.run_in_threadpool = lambda fn, *a: fn(*a)
        exceptions = types.ModuleType("fastapi.exceptions")

        class _ValidationError(Exception):
            pass

        exceptions.RequestValidationError = _ValidationError
        responses = types.ModuleType("fastapi.responses")
        responses.FileResponse = object
        responses.JSONResponse = object
        pydantic_stub = types.ModuleType("pydantic")
        pydantic_stub.BaseModel = object
        starlette_stub = types.ModuleType("starlette")
        background = types.ModuleType("starlette.background")
        background.BackgroundTask = object
        sys.modules.update({
            "fastapi": fastapi_stub,
            "fastapi.concurrency": concurrency,
            "fastapi.exceptions": exceptions,
            "fastapi.responses": responses,
            "pydantic": pydantic_stub,
            "starlette": starlette_stub,
            "starlette.background": background,
        })
    from app import main
    return main


def test_all_items_zip_original_positions_partial_and_mp3():
    main = _import_main_with_stubs()
    from app import engine
    from app.security import CanceledError, UserError

    def fake_image(candidate, referer, dest, platform, progress,
                   is_canceled, deadline):
        from PIL import Image
        Image.new("RGB", (8, 8), (10, 20, 30)).save(dest, "JPEG")
        return dest

    originals = (native.download_image, native.download_direct,
                 engine.probe_media, engine.extract_mp3)
    try:
        native.download_image = fake_image
        engine.probe_media = lambda path: (0, 0, 5.0)

        def fake_mp3(source, dest, is_canceled, deadline):
            dest.write_bytes(b"mp3-bytes")
            return dest

        engine.extract_mp3 = fake_mp3

        def item(kind, tag, position):
            cand = parsers.Candidate(
                (IMG if kind == "image" else VID).format(tag),
                1080, 1920, "jpg" if kind == "image" else "")
            return {"kind": kind, "candidate": cand,
                    "position": position}

        # فشل العنصر الوسطي: الباقي يُسلَّم بأرقامه الأصلية 1 و3
        def failing_direct(*_a, **_kw):
            raise UserError("تعذر")

        native.download_direct = failing_direct
        with tempfile.TemporaryDirectory() as tmp:
            job = main.Job("t1", STORY_URL, "best")
            job.dir_path = Path(tmp)
            resolved = native.Resolved(
                None, STORY_URL, "Instagram-story-x", "إنستغرام",
                kind="gallery",
                items=[item("image", "a", 1), item("video", "b", 2),
                       item("image", "c", 3)])
            output, filename, note = main._image_download(
                job, resolved, 1e18)
            assert filename.endswith(".zip")
            with zipfile.ZipFile(output) as zf:
                assert zf.namelist() == ["Instagram-story-x-1.jpg",
                                         "Instagram-story-x-3.jpg"]
            assert "2 من 3" in note

        # MP3: الفيديو صوت والصور تبقى، في ZIP واحد
        def fake_direct(candidate, referer, dest, platform, progress,
                        is_canceled, deadline):
            dest.write_bytes(b"mp4-bytes")
            return dest

        native.download_direct = fake_direct
        with tempfile.TemporaryDirectory() as tmp:
            job = main.Job("t2", STORY_URL, "mp3")
            job.dir_path = Path(tmp)
            resolved = native.Resolved(
                None, STORY_URL, "Instagram-story-y", "إنستغرام",
                kind="gallery",
                items=[item("image", "a", 1), item("video", "b", 2)])
            output, _filename, note = main._image_download(
                job, resolved, 1e18)
            with zipfile.ZipFile(output) as zf:
                assert zf.namelist() == ["Instagram-story-y-1.jpg",
                                         "Instagram-story-y-2.mp3"]
            assert "MP3" in note

        # إلغاء بين العناصر يوقف فعلاً
        with tempfile.TemporaryDirectory() as tmp:
            job = main.Job("t3", STORY_URL, "best")
            job.dir_path = Path(tmp)

            def canceling_image(*args, **kwargs):
                out = fake_image(*args, **kwargs)
                job.cancel_event.set()
                return out

            native.download_image = canceling_image
            resolved = native.Resolved(
                None, STORY_URL, "Instagram-story-z", "إنستغرام",
                kind="gallery",
                items=[item("image", "a", 1), item("image", "c", 2)])
            try:
                main._image_download(job, resolved, 1e18)
                raise AssertionError("expected CanceledError")
            except CanceledError:
                pass
    finally:
        (native.download_image, native.download_direct,
         engine.probe_media, engine.extract_mp3) = originals


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
