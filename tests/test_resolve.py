"""Fork: tests for the DaVinci Resolve timeline export."""
import xml.etree.ElementTree as ET
from fractions import Fraction

from clipper import resolve

INFO = {"fps": Fraction(60), "width": 1920, "height": 1080, "duration": 600.0, "video": True,
        "audio": True, "channels": 2, "rate": 48000, "timecode": ""}
CLIPS = [
    {"s": 100.0, "e": 120.0, "title": "Der Läufer war einfach weg", "post_title": "Ein Zug, alles vorbei"},
    {"s": 0.2, "e": 10.0, "title": 'Schach & "Logik" <passt>', "post_title": ""},
]


def seconds(t: str) -> float:
    return float(Fraction(t[:-1])) if t != "0s" else 0.0


def build(tmp_path, clips=CLIPS, **kw):
    out = tmp_path / "clips.fcpxml"
    placed = resolve.timeline({"path": str(tmp_path / "vod.mp4"), "title": "Mein Stream"}, clips, out,
                              info=kw.pop("info", INFO), **kw)
    return ET.parse(out).getroot(), placed


def test_timebase_prefers_standard_rates():
    assert resolve.timebase("60/1", "60/1") == 60
    assert resolve.timebase("30/1") == 30 and resolve.timebase("25/1") == 25   # not 29.97 / 23.976
    assert resolve.timebase("120/1", "59999/1001") == Fraction(60000, 1001)
    assert resolve.timebase("30000/1001") == Fraction(30000, 1001)
    assert resolve.timebase("0/0", "57/1") == 57
    assert resolve.timebase(None) == 30


def test_times_sit_on_the_frame_grid():
    assert resolve.when(0, Fraction(60)) == "0s"
    assert resolve.when(90, Fraction(60)) == "90/60s"
    assert resolve.when(30, Fraction(30000, 1001)) == "30030/30000s"
    assert resolve.smpte(60 * 3725 + 7, Fraction(60)) == "01:02:05:07"
    assert resolve.tc_frames("01:00:00:10", Fraction(25)) == 90010


def test_timeline_cuts_each_pick_with_handles_and_space(tmp_path):
    root, placed = build(tmp_path)
    assert root.get("version") == "1.10"
    assert root.find("resources/asset/media-rep").get("src").startswith("file://")
    spine = root.find(".//spine")
    kinds = [el.tag for el in spine]
    assert kinds == ["asset-clip", "gap", "asset-clip"]
    first, gap, second = spine
    assert seconds(first.get("start")) == 99.5 and seconds(first.get("duration")) == 21.5
    assert seconds(second.get("start")) == 0.0          # the handle stops at the video's start
    # Back to back with the gap: each offset is where the one before it ends.
    assert seconds(gap.get("offset")) == 21.5 and seconds(second.get("offset")) == 22.5
    assert seconds(root.find(".//sequence").get("duration")) == 22.5 + 11.0
    assert first.get("name") == "01 Ein Zug, alles vorbei"
    assert second.get("name") == '02 Schach & "Logik" <passt>'   # no post title: the hook
    assert placed[1]["at"] == "00:00:22:30" and placed[0]["src"] == "00:01:39:30"


def test_hooks_become_titles_in_their_clips_time(tmp_path):
    root, _ = build(tmp_path)
    first = root.find(".//spine/asset-clip")
    title = first.find("title")
    assert title.get("offset") == first.get("start") and seconds(title.get("duration")) == 3.0
    assert title.get("ref") == root.find("resources/effect").get("id")
    texts = [el.text for el in root.iter("text-style") if el.text]
    assert texts == ["Der Läufer war einfach weg", 'Schach & "Logik" <passt>']


def test_hooks_can_be_subtitles_or_left_out(tmp_path):
    root, _ = build(tmp_path, titles="subtitles", language="de")
    caption = root.find(".//spine/asset-clip/caption")
    assert caption.get("role") == "SRT?captionFormat=SRT.de" and root.find("resources/effect") is None
    root, _ = build(tmp_path, titles="none")
    assert root.find(".//title") is None and root.find(".//caption") is None


def test_ntsc_rate_and_source_timecode_shift_the_media_times(tmp_path):
    info = INFO | {"fps": Fraction(30000, 1001), "timecode": "01:00:00:00"}
    root, _ = build(tmp_path, clips=CLIPS[:1], info=info)
    clip = root.find(".//spine/asset-clip")
    assert root.find("resources/format").get("frameDuration") == "1001/30000s"
    assert root.find("resources/asset").get("start") == resolve.when(108000, info["fps"])
    assert abs(seconds(clip.get("start")) - (3600 * 1.001 + 99.5)) < 0.05
