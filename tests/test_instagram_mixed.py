"""كاروسيل إنستغرام مختلط (صور وفيديو) — تركيبات اصطناعية بلا روابط موقعة.

تشغيل: python3 -m pytest tests/ أو python3 tests/test_instagram_mixed.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import parsers  # noqa: E402

IMG = "https://scontent.cdninstagram.com/v/t51.1-15/{}.jpg"
VID = "https://scontent.cdninstagram.com/v/t50.1-16/{}.mp4"


def image_child(name, w=1080, h=1350):
    return (
        '{"__typename":"XIGPolarisImageMedia","image_versions2":'
        '{"candidates":[{"url":"' + IMG.format(name) + '","width":'
        + str(w) + ',"height":' + str(h) + '},'
        '{"url":"' + IMG.format(name + "_small") + '","width":320,'
        '"height":400}]}}'
    )


def video_child(name):
    return (
        '{"__typename":"XIGPolarisVideoMedia",'
        '"image_versions2":{"candidates":[{"url":"'
        + IMG.format(name + "_poster") + '","width":1080,"height":1350}]},'
        '"video_versions":['
        '{"url":"' + VID.format(name + "_720") + '","width":720,"height":1280},'
        '{"url":"' + VID.format(name + "_360") + '","width":360,"height":640}]}'
    )


def page(*children):
    return (
        '<html><script>{"carousel_media":[' + ",".join(children)
        + '],"image_versions2":{"candidates":[{"url":"'
        + IMG.format("cover_dup") + '","width":1080,"height":1350}]}}'
        "</script></html>"
    )


def test_mixed_carousel_all_items_in_order():
    html = page(image_child("a"), video_child("b"), image_child("c"))
    media = parsers.parse_instagram_media(html, target_tier=0)
    assert media["carousel"] and media["missing"] == 0
    assert [i["kind"] for i in media["items"]] == ["image", "video", "image"]
    # أكبر مرشح صورة، وأفضل فيديو، والغلاف المكرر خارج المصفوفة غائب
    assert media["items"][0]["candidate"].url.endswith("/a.jpg")
    assert media["items"][1]["candidate"].url.endswith("/b_720.mp4")
    assert all("cover_dup" not in i["candidate"].url for i in media["items"])
    assert all("poster" not in i["candidate"].url for i in media["items"])


def test_mixed_carousel_quality_tier_and_mp3():
    html = page(video_child("b"))
    media = parsers.parse_instagram_media(html, target_tier=360)
    assert media["items"][0]["candidate"].url.endswith("/b_360.mp4")
    media = parsers.parse_instagram_media(html, audio_only=True)
    assert media["items"][0]["candidate"].url.endswith("/b_360.mp4")


def test_pure_image_carousel_regression():
    html = page(image_child("a"), image_child("c"))
    media = parsers.parse_instagram_media(html)
    assert [i["kind"] for i in media["items"]] == ["image", "image"]
    legacy = parsers.parse_instagram_images(html)
    assert len(legacy["images"]) == 2 and legacy["video_children"] == 0


def test_blocked_video_child_counts_missing_not_poster():
    blocked = (
        '{"__typename":"XIGPolarisVideoMedia",'
        '"image_versions2":{"candidates":[{"url":"'
        + IMG.format("poster") + '","width":1080,"height":1350}]}}'
    )
    media = parsers.parse_instagram_media(page(image_child("a"), blocked))
    assert [i["kind"] for i in media["items"]] == ["image"]
    assert media["missing"] == 1


def test_single_photo_and_no_carousel():
    html = (
        '<html>{"image_versions2":{"candidates":[{"url":"'
        + IMG.format("one") + '","width":1080,"height":1080}]}}</html>'
    )
    media = parsers.parse_instagram_media(html)
    assert not media["carousel"]
    assert [i["kind"] for i in media["items"]] == ["image"]


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
