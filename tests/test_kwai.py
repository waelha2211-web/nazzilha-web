"""كواي — تركيبات اصطناعية بلا روابط موقعة وبلا شبكة.

صفحة سطح المكتب (مثبت 2026-12-20) خلاصة: الشريحة الأولى هي
الفيديو المطلوب وبعدها مقترحات؛ وإن لم يُعرض الفيديو لمنطقة
الاتصال كانت مقترحات فقط فلا يُستبدل بمقترح أبداً. صفحة الجوال
قشرة بلا MP4 لبعض الفيديوهات.

تشغيل: python3 -m pytest tests/test_kwai.py أو python3 tests/test_kwai.py
"""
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

from app import native, parsers  # noqa: E402
from app.security import DefinitiveError  # noqa: E402

TARGET = "5224888630444410420"
RELATED = "5195896706912340355"
MAIN = "https://aws-br-cdn.kwai.net/v/main.mp4?tag=1"
REL = "https://aws-br-cdn.kwai.net/v/related.mp4?tag=2"

DESKTOP = (
    '<html><head><meta property="og:title" content="kwai-nuxt-pwa-pc">'
    "</head><body>"
    f'<a-video-player id="video-0" src="{MAIN}" '
    'poster="https://aws-br-pic.kwai.net/main.webp" '
    f'photo-id="{TARGET}"></a-video-player>'
    f'<a-video-player id="video-1" src="{REL}" '
    'poster="https://aws-br-pic.kwai.net/related.webp" '
    f'photo-id="{RELATED}"></a-video-player>'
    '<script>u[0]={caption:"عنوان الفيديو",'
    f'photo_id_str:"{TARGET}",main_mv_urls:[{{url:"{MAIN}"}}]}};'
    f'u[1]={{caption:"مقترح",photo_id_str:"{RELATED}",'
    f'main_mv_urls:[{{url:"{REL}"}}]}}</script>'
    "</body></html>"
)
RELATED_ONLY = DESKTOP.replace(TARGET, "5204903905994562025")
SHELL = "<html><title>Make Everyone Shine</title></html>"
SHORT = "https://k.kwai.com/p/DE3MDC2v"
FINAL = f"https://www.kwai.com/@doctorofhearts/video/{TARGET}"


def test_desktop_picks_requested_slide():
    candidate = parsers.parse_kwai_video(DESKTOP, TARGET)
    assert candidate is not None and candidate.url == MAIN
    assert parsers.parse_kwai_thumbnail(DESKTOP, TARGET) == \
        "https://aws-br-pic.kwai.net/main.webp"
    assert parsers.parse_kwai_title(DESKTOP, TARGET) == "عنوان الفيديو"
    assert not parsers.kwai_related_only(DESKTOP, TARGET)


def test_related_only_never_substitutes():
    assert parsers.parse_kwai_video(RELATED_ONLY, TARGET) is None
    assert parsers.kwai_related_only(RELATED_ONLY, TARGET)
    assert parsers.parse_kwai_thumbnail(RELATED_ONLY, TARGET) is None
    assert parsers.parse_kwai_title(RELATED_ONLY, TARGET) is None


def test_shell_and_generic_title():
    assert parsers.parse_kwai_video(SHELL, TARGET) is None
    assert parsers.parse_kwai_title(
        '<meta property="og:title" content="Make Everyone Shine">',
        TARGET) is None


def test_mobile_photo_id_shape():
    assert parsers.kwai_video_id(
        f"https://m.kwai.com/photo/150001648972028/{TARGET}") == TARGET


def _resolve_with_pages(pages):
    """pages: {user_agent: html} مع تتبع إعادة توجيه الرابط القصير."""
    original = native.fetch_page

    def fake_fetch(url, host_check, platform_ar, user_agent=None,
                   is_canceled=lambda: False):
        assert host_check("www.kwai.com")
        return native.Page(pages[user_agent], FINAL)

    native.fetch_page = fake_fetch
    try:
        return native.resolve_kwai(SHORT, lambda: False)
    finally:
        native.fetch_page = original


def test_resolve_short_link_desktop_first():
    resolved = _resolve_with_pages({native._DESKTOP_UA: DESKTOP})
    assert resolved.candidate.url == MAIN
    assert resolved.stem == f"Kwai-{TARGET}"
    assert resolved.title == "عنوان الفيديو"


def test_resolve_related_only_definitive():
    try:
        _resolve_with_pages({native._DESKTOP_UA: RELATED_ONLY,
                             native.BROWSER_UA: SHELL})
    except DefinitiveError as exc:
        assert "ما عرض هالفيديو" in str(exc)
    else:
        raise AssertionError("expected DefinitiveError")


def test_resolve_shell_definitive():
    try:
        _resolve_with_pages({native._DESKTOP_UA: SHELL,
                             native.BROWSER_UA: SHELL})
    except DefinitiveError as exc:
        assert "ما لقيت فيديو عام" in str(exc)
    else:
        raise AssertionError("expected DefinitiveError")


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("kwai tests passed")
