"""بيليبيلي/تمبلر/TED/لينكدإن/9GAG والمحجوبة — تركيبات اصطناعية بلا شبكة.

مثبت حياً 2026-12-25: صفحة بيليبيلي ترد 412 على yt-dlp من مراكز
البيانات فواجهتها العامة المجهولة هي الأساس، وتمبلر 403 على yt-dlp
وصفحة www تعرض og:video، و9GAG يعمل بزاحف فقط، وIMDb/Pexels/
Unsplash/Veoh محجوبة/مدفوعة فتعريف ورسالة حاسمة فقط.

تشغيل: python3 -m pytest tests/test_new_platforms.py
أو python3 tests/test_new_platforms.py
"""
import json
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import fastapi  # noqa: F401
except ModuleNotFoundError:
    stub = types.ModuleType("fastapi")
    stub.Request = object
    sys.modules["fastapi"] = stub

from app import engine, native, parsers  # noqa: E402
from app.security import DefinitiveError  # noqa: E402

BV = "BV1nx411u79K"
VIEW = {
    "code": 0, "message": "OK",
    "data": {
        "bvid": BV, "aid": 15700301, "title": "فيديو تجريبي",
        "pic": "http://i2.hdslb.com/bfs/archive/x.jpg",
        "duration": 80, "cid": 111,
        "rights": {"pay": 0, "ugc_pay": 0, "arc_pay": 0,
                   "is_stein_gate": 0, "free_watch": 0},
        "pages": [
            {"cid": 111, "page": 1, "part": "الأول", "duration": 80,
             "dimension": {"width": 640, "height": 360, "rotate": 0}},
            {"cid": 222, "page": 2, "part": "الثاني", "duration": 40,
             "dimension": {"width": 1280, "height": 720, "rotate": 0}},
        ],
    },
}
PLAY = {
    "code": 0, "message": "OK",
    "data": {"quality": 64, "format": "hdmp4", "accept_quality": [64, 16],
             "durl": [{"order": 1, "length": 40000, "size": 1234567,
                       "url": "https://upos-sz-mirrorcos.bilivideo.com/a/b.mp4?e=1",
                       "backup_url": ["https://evil.example.com/b.mp4"]}]},
}


def _fake_bili_api(view=VIEW, play=PLAY, short_final=None):
    calls = []

    def fake_fetch(url, host_check, platform_ar, user_agent=None,
                   referer=None, cookies=None, accept=None,
                   is_canceled=lambda: False, extra_headers=None):
        calls.append(url)
        if "b23.tv" in url:
            return native.Resource(412, "", short_final or
                                   f"https://www.bilibili.com/video/{BV}", {})
        assert host_check("api.bilibili.com")
        assert user_agent == native._BILI_UA  # متصفح على API يثير 412
        payload = view if "/view?" in url else play
        return native.Resource(200, json.dumps(payload), url, {})

    return fake_fetch, calls


def _with_fake_bili(fn, **kwargs):
    original = native.fetch_resource
    fake, calls = _fake_bili_api(**kwargs)
    native.fetch_resource = fake
    try:
        return fn(), calls
    finally:
        native.fetch_resource = original


def test_bilibili_url_shapes_and_lookalikes():
    assert parsers.bilibili_video_id(
        f"https://www.bilibili.com/video/{BV}?spm_id_from=333&p=2") == ("bvid", BV)
    assert parsers.bilibili_video_id(
        "https://m.bilibili.com/video/av15700301") == ("aid", "15700301")
    assert parsers.bilibili_canonical_url(
        f"https://m.bilibili.com/video/{BV}/?utm_source=x&p=2&vd_source=y") == \
        f"https://www.bilibili.com/video/{BV}?p=2"
    assert parsers.bilibili_part(f"https://www.bilibili.com/video/{BV}?p=abc") == 1
    assert parsers.bilibili_kind("https://b23.tv/AbC123") == "short"
    assert parsers.bilibili_kind(
        "https://www.bilibili.com/bangumi/play/ep288525") == "bangumi"
    assert parsers.bilibili_kind(
        "https://www.bilibili.com/cheese/play/ep1") == "cheese"
    assert parsers.bilibili_kind("https://live.bilibili.com/123") == "live"
    # شبيهات وhttp لا تُقبل فيديو
    assert not parsers.is_bilibili_url(f"https://bilibili.com.evil.com/video/{BV}")
    assert not parsers.is_bilibili_url(f"https://evilbilibili.com/video/{BV}")
    assert not parsers.is_bilibili_url(f"http://www.bilibili.com/video/{BV}")
    assert not parsers.is_bilibili_url("https://www.bilibili.com/video/BVshort")
    assert native.bilibili_definitive(
        "https://www.bilibili.com/bangumi/play/ss123") is not None
    assert native.bilibili_definitive(
        f"https://www.bilibili.com/video/{BV}") is None


def test_bilibili_resolve_part_quality_and_note():
    resolved, calls = _with_fake_bili(lambda: native.resolve_bilibili(
        f"https://www.bilibili.com/video/{BV}?p=2&utm=x", "1080", lambda: False))
    assert resolved.platform == "بيليبيلي"
    assert resolved.candidate.url.startswith(
        "https://upos-sz-mirrorcos.bilivideo.com/")
    assert resolved.candidate.size == 1234567
    assert (resolved.candidate.width, resolved.candidate.height) == (1280, 720)
    assert resolved.duration == 40
    assert "p02" in resolved.title and "الثاني" in resolved.title
    assert "720p" in resolved.note  # سقف المجهول يُقال صراحة
    assert resolved.thumbnail == "https://i2.hdslb.com/bfs/archive/x.jpg"
    assert any("cid=222" in c and "qn=80" in c for c in calls)


def test_bilibili_short_link_and_bangumi_redirect():
    resolved, _ = _with_fake_bili(lambda: native.resolve_bilibili(
        "https://b23.tv/AbC123", "360", lambda: False))
    assert resolved.candidate is not None
    bangumi_view = json.loads(json.dumps(VIEW))
    bangumi_view["data"]["redirect_url"] = \
        "https://www.bilibili.com/bangumi/play/ep288525"
    try:
        _with_fake_bili(lambda: native.resolve_bilibili(
            f"https://www.bilibili.com/video/{BV}", "best", lambda: False),
            view=bangumi_view)
    except DefinitiveError as exc:
        assert "bangumi" in str(exc)
    else:
        raise AssertionError("expected DefinitiveError")


def test_bilibili_paid_geo_and_part_range_definitive():
    paid = json.loads(json.dumps(VIEW))
    paid["data"]["rights"]["ugc_pay"] = 1
    for view, url, needle in (
        (paid, f"https://www.bilibili.com/video/{BV}", "مدفوع"),
        ({"code": -404, "message": "x"},
         f"https://www.bilibili.com/video/{BV}", "بلد الخادم"),
        (VIEW, f"https://www.bilibili.com/video/{BV}?p=9", "أجزاء فقط"),
    ):
        try:
            _with_fake_bili(lambda: native.resolve_bilibili(
                url, "best", lambda: False), view=view)
        except DefinitiveError as exc:
            assert needle in str(exc), str(exc)
        else:
            raise AssertionError("expected DefinitiveError")


def test_bilibili_media_allowlist():
    assert parsers.is_allowed_bilibili_media(
        "https://upos-hz-mirrorakam.akamaized.net/a/b.mp4?e=1")
    assert parsers.is_allowed_bilibili_media(
        "https://xy123x456x789xy.bilivideo.com/a/b.mp4")
    assert not parsers.is_allowed_bilibili_media(
        "https://evil.akamaized.net/a/b.mp4")
    assert not parsers.is_allowed_bilibili_media(
        "http://upos-sz.bilivideo.com/a/b.mp4")
    assert not parsers.is_allowed_bilibili_media(
        "https://upos-sz.bilivideo.com.evil.com/a/b.mp4")


TUMBLR_PAGE = (
    '<html><head>'
    '<meta property="og:title" content="Post by @blog · 1 video">'
    '<meta property="og:image" content="https://64.media.tumblr.com/x_smart1.jpg">'
    '<meta property="og:video" content="https://va.media.tumblr.com/x_720.mp4">'
    '<meta property="og:video:width" content="1280">'
    '<meta property="og:video:height" content="720">'
    "</head></html>"
)
TUMBLR_EXTERNAL = TUMBLR_PAGE.replace(
    "https://va.media.tumblr.com/x_720.mp4",
    "https://www.youtube.com/watch?v=abc")


def _with_fake_tumblr(html, fn):
    original = native.fetch_page

    def fake_fetch(url, host_check, platform_ar, user_agent=None,
                   is_canceled=lambda: False):
        assert url == "https://www.tumblr.com/blog/123456789"
        assert host_check("www.tumblr.com")
        return native.Page(html, url)

    native.fetch_page = fake_fetch
    try:
        return fn()
    finally:
        native.fetch_page = original


def test_tumblr_shapes_lookalikes_and_resolve():
    assert parsers.tumblr_post(
        "https://blog.tumblr.com/post/123456789/slug?utm=x") == ("blog", "123456789")
    assert parsers.tumblr_canonical_url(
        "https://blog.tumblr.com/post/123456789/slug") == \
        "https://www.tumblr.com/blog/123456789"
    assert not parsers.is_tumblr_url("https://tumblr.com.evil.com/blog/123456789")
    assert not parsers.is_tumblr_url("http://www.tumblr.com/blog/123456789")
    assert not parsers.is_tumblr_url("https://www.tumblr.com/blog")
    resolved = _with_fake_tumblr(TUMBLR_PAGE, lambda: native.resolve_tumblr(
        "https://blog.tumblr.com/post/123456789", lambda: False))
    assert resolved.platform == "تمبلر"
    assert resolved.candidate.url == "https://va.media.tumblr.com/x_720.mp4"
    assert (resolved.candidate.width, resolved.candidate.height) == (1280, 720)
    try:
        _with_fake_tumblr(TUMBLR_EXTERNAL, lambda: native.resolve_tumblr(
            "https://www.tumblr.com/blog/123456789", lambda: False))
    except DefinitiveError as exc:
        assert "youtube.com" in str(exc)
    else:
        raise AssertionError("expected DefinitiveError")


def test_ted_linkedin_9gag_shapes():
    assert parsers.ted_kind("https://www.ted.com/talks/some_talk") == "talk"
    assert parsers.ted_kind("https://embed.ted.com/talks/some_talk") == "talk"
    assert parsers.ted_kind("https://www.ted.com/series/x") == "series"
    assert parsers.ted_kind("https://www.ted.com/playlists/1/x") == "playlist"
    assert not parsers.is_ted_url("https://ted.com.evil.com/talks/x")
    assert not parsers.is_ted_url("http://www.ted.com/talks/x")
    assert parsers.linkedin_kind(
        "https://www.linkedin.com/posts/a_b-activity-123-4Gu7") == "post"
    assert parsers.linkedin_kind(
        "https://www.linkedin.com/feed/update/urn:li:activity:123/") == "post"
    assert parsers.linkedin_kind(
        "https://www.linkedin.com/learning/course/welcome") == "learning"
    assert parsers.linkedin_kind("https://www.linkedin.com/in/someone") == "other"
    assert not parsers.is_linkedin_url("https://linkedin.com.evil.com/posts/x-1-abcd")
    assert parsers.is_9gag_url("https://9gag.com/gag/ae5Ag7B?utm=x")
    assert not parsers.is_9gag_url("https://9gag.com/u/someone")
    assert not parsers.is_9gag_url("http://9gag.com/gag/ae5Ag7B")
    assert not parsers.is_9gag_url("https://9gag.com.evil.com/gag/ae5Ag7B")


def test_blocked_platforms_recognition():
    assert parsers.blocked_platform(
        "https://www.imdb.com/video/vi3516832537") == "imdb"
    assert parsers.blocked_platform(
        "https://www.imdb.com/title/tt1234567/") == "imdb"
    assert parsers.blocked_platform(
        "https://www.pexels.com/video/x-5572858/") == "pexels"
    assert parsers.blocked_platform(
        "https://www.pexels.com/photo/x-2103864/") == "pexels"
    assert parsers.blocked_platform(
        "https://unsplash.com/photos/1ebnqIz-lNM") == "unsplash"
    assert parsers.blocked_platform(
        "https://www.veoh.com/watch/v123abc") == "veoh"
    assert parsers.blocked_platform("https://www.imdb.com.evil.com/video/vi1") is None
    assert parsers.blocked_platform("https://www.pexels.com/search/cat/") is None


def test_engine_labels_and_error_mapping():
    assert engine.platform_label(f"https://www.bilibili.com/video/{BV}") == "بيليبيلي"
    assert engine.platform_label("https://b23.tv/AbC123") == "بيليبيلي"
    assert engine.platform_label("https://blog.tumblr.com/post/1") == "تمبلر"
    assert engine.platform_label("https://www.ted.com/talks/x") == "TED"
    assert engine.platform_label("https://www.linkedin.com/posts/x") == "لينكدإن"
    assert engine.platform_label("https://9gag.com/gag/ae5Ag7B") == "9GAG"
    assert engine.platform_label("https://www.imdb.com/video/vi1") == "آي إم دي بي"
    err = engine.map_ytdlp_error(
        Exception("HTTP Error 412: Precondition Failed"), "بيليبيلي")
    assert isinstance(err, DefinitiveError) and "412" in err.message
    err = engine.map_ytdlp_error(
        Exception("The given url does not contain a video"), "9GAG")
    assert isinstance(err, DefinitiveError)
    opts = {}
    engine._platform_ydl_tweaks("https://9gag.com/gag/ae5Ag7B", opts)
    assert opts["http_headers"]["User-Agent"] == engine.GOOGLEBOT_UA
    # تقدير حجم HLS من معدل البت (TED)
    size = engine._approx_size({
        "duration": 100,
        "requested_formats": [{"tbr": 800}, {"tbr": 64}]})
    assert size == int((800 + 64) * 1000 / 8 * 100)


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("new platforms tests passed")
