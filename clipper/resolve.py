"""Fork: the picked clips as a DaVinci Resolve timeline (FCPXML), to cut and finish there.

The timeline holds every pick in the order of picks.json, cut from the original video with a
short handle on each side and a second of space in between. Each clip's hook sits above it as a
title for its first seconds, and the clip is named after its post title. Nothing is rendered: the
timeline points at the original file. In Resolve: File > Import > Timeline..., pick the .fcpxml.

The file follows auto-editor's Resolve export (https://github.com/WyattBlue/auto-editor, public
domain): FCPXML 1.10, one asset for the source, clips on the main storyline. Resolve reads no
markers from FCPXML, so the clip names and titles carry the picks' words instead."""
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

PAD_BEFORE = 0.5  # seconds of handle before each pick, to trim in Resolve
PAD_AFTER = 1.0   # and after it, so a reaction that runs on isn't cut off
SPACE = 1.0       # empty seconds between clips on the timeline
HOOK_SECS = 3.0   # how long the hook title stays on screen
STANDARD_RATES = [Fraction(24000, 1001), Fraction(24), Fraction(25), Fraction(30000, 1001),
                  Fraction(30), Fraction(48), Fraction(50), Fraction(60000, 1001), Fraction(60)]
BASIC_TITLE = ".../Titles.localized/Bumper:Opener.localized/Basic Title.localized/Basic Title.moti"


def timebase(*rates: str) -> Fraction:
    """The frame rate to cut on. Recordings often report odd rates (120/1, 59.94...), so the
    first one close to a standard rate wins; failing that, the first one rounded."""
    parsed = []
    for r in rates:
        try:
            f = Fraction(r)
        except (ValueError, ZeroDivisionError, TypeError):
            continue
        if 1 <= f <= 240:
            parsed.append(f)
    for f in parsed:
        std = min(STANDARD_RATES, key=lambda r: abs(float(f - r)))
        if abs(float(f - std)) < 0.05:
            return std
    return Fraction(round(parsed[0])) if parsed else Fraction(30)


def probe(path: str) -> dict:
    """Frame rate, size, length, audio layout and start timecode of the source video."""
    out = subprocess.run(["ffprobe", "-v", "error", "-of", "json", "-show_entries",
                          "stream=codec_type,width,height,r_frame_rate,avg_frame_rate,channels,sample_rate"
                          ":stream_tags=timecode:format=duration:format_tags=timecode", path],
                         capture_output=True, check=True, text=True).stdout
    info = json.loads(out)
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), {})
    a = next((s for s in streams if s.get("codec_type") == "audio"), {})
    tc = (info.get("format", {}).get("tags", {}).get("timecode")
          or next((s["tags"]["timecode"] for s in streams if s.get("tags", {}).get("timecode")), ""))
    return {
        "fps": timebase(v.get("r_frame_rate"), v.get("avg_frame_rate")),
        "width": int(v.get("width") or 1920), "height": int(v.get("height") or 1080),
        "duration": float(info.get("format", {}).get("duration") or 0),
        "video": bool(v), "audio": bool(a),
        "channels": int(a.get("channels") or 2), "rate": int(a.get("sample_rate") or 48000),
        "timecode": tc,
    }


def tc_frames(tc: str, fps: Fraction) -> int:
    """A start timecode like 01:00:00:00 as frames, non-drop. Empty or odd values are 0."""
    m = re.fullmatch(r"(\d+):(\d+):(\d+)[:;.](\d+)", tc or "")
    if not m:
        return 0
    h, mi, s, f = map(int, m.groups())
    return (h * 3600 + mi * 60 + s) * round(fps) + f


def when(frames: int, fps: Fraction) -> str:
    """FCPXML time for a frame count: a fraction of seconds on the frame grid."""
    return "0s" if frames == 0 else f"{frames * fps.denominator}/{fps.numerator}s"


def smpte(frames: int, fps: Fraction) -> str:
    n = round(fps)
    return f"{frames // (3600 * n):02d}:{frames // (60 * n) % 60:02d}:{frames // n % 60:02d}:{frames % n:02d}"


def _asset(res, aid: str, path: str, start: int, frames: int, info: dict, fps: Fraction):
    asset = ET.SubElement(res, "asset", id=aid, name=Path(path).stem, start=when(start, fps),
                          duration=when(frames, fps), hasVideo="1" if info["video"] else "0", format="r1",
                          hasAudio="1" if info["audio"] else "0", audioSources="1",
                          audioChannels=str(info["channels"]), audioRate=str(info["rate"]))
    ET.SubElement(asset, "media-rep", kind="original-media", src=Path(path).resolve().as_uri())


def timeline(meta: dict, clips: list[dict], out: Path, titles: str = "text",
             language: str | None = None, info: dict | None = None,
             files: list[Path] | None = None, file_info: list[dict] | None = None) -> list[dict]:
    """Write the FCPXML for `clips` (from handoff.clips) to `out`. Returns where each clip landed:
    its timeline and source timecodes. `titles`: "text" for title clips above each clip,
    "subtitles" for a subtitle track instead, "none" for neither.
    `files` (Fork): one rendered file per clip, handles included (the vertical layout); the
    timeline then uses those whole instead of cutting from the source."""
    info = info or probe(meta["path"])
    fps = info["fps"]
    total = round(info["duration"] * fps)
    start0 = tc_frames(info["timecode"], fps)
    if files:
        file_info = file_info or [probe(str(f)) for f in files]
    fmt = file_info[0] if files else info

    root = ET.Element("fcpxml", version="1.10")
    res = ET.SubElement(root, "resources")
    ET.SubElement(res, "format", id="r1", name="FFVideoFormatRateUndefined", frameDuration=when(1, fps),
                  width=str(fmt["width"]), height=str(fmt["height"]), colorSpace="1-1-1 (Rec. 709)")
    pieces = []  # per clip: asset id, start and length in that asset, in frames
    if files:
        for k, (f, fi) in enumerate(zip(files, file_info), 1):
            n = max(round(fi["duration"] * fps), 1)
            _asset(res, f"r{k + 1}", str(f), 0, n, fi, fps)
            pieces.append((f"r{k + 1}", 0, n))
    else:
        _asset(res, "r2", meta["path"], start0, total, info, fps)
        for c in clips:
            s = max(0, round((c["s"] - PAD_BEFORE) * fps))
            e = min(total, round((c["e"] + PAD_AFTER) * fps)) if total else round((c["e"] + PAD_AFTER) * fps)
            pieces.append(("r2", start0 + s, max(e - s, 1)))
    effect = f"r{len(files or [0]) + 2}"
    if titles == "text":
        ET.SubElement(res, "effect", id=effect, name="Basic Title", uid=BASIC_TITLE)

    lib = ET.SubElement(root, "library")
    event = ET.SubElement(lib, "event", name="clipper")
    project = ET.SubElement(event, "project", name=f"{meta['title']} - Clips")
    seq = ET.SubElement(project, "sequence", format="r1", tcStart="0s", tcFormat="NDF",
                        audioLayout="surround" if fmt["channels"] > 2 else "stereo",
                        audioRate="44.1k" if fmt["rate"] == 44100 else "48k")
    spine = ET.SubElement(seq, "spine")

    pos, placed, space = 0, [], round(SPACE * fps)
    for k, c in enumerate(clips, 1):
        ref, begin, dur = pieces[k - 1]
        s = max(0, round((c["s"] - PAD_BEFORE) * fps))  # where it starts in the source
        if k > 1:
            ET.SubElement(spine, "gap", name="Gap", offset=when(pos, fps), duration=when(space, fps))
            pos += space
        name = f"{k:02d} {c.get('post_title') or c.get('title') or ''}".strip()
        clip = ET.SubElement(spine, "asset-clip", ref=ref, name=name, offset=when(pos, fps),
                             start=when(begin, fps), duration=when(dur, fps), tcFormat="NDF")
        hook = (c.get("title") or "").strip()
        if hook and titles != "none":
            # Connected clips sit in their parent's own time, which begins at its start.
            at, length = when(begin, fps), when(min(round(HOOK_SECS * fps), dur), fps)
            style = {"font": "Arial", "fontSize": "90", "fontFace": "Bold", "fontColor": "1 1 1 1",
                     "bold": "1", "alignment": "center"}
            if titles == "text":
                t = ET.SubElement(clip, "title", ref=effect, lane="1", offset=at, name=f"Hook {k:02d}",
                                  start="3600s", duration=length)
            else:  # a subtitle, as auto-editor writes captions for Resolve
                t = ET.SubElement(clip, "caption", lane="1", offset=at, name=hook, duration=length,
                                  role=f"SRT?captionFormat=SRT.{(language or 'en')[:2]}")
                style |= {"fontSize": "63", "backgroundColor": "0 0 0 0.75"}
            ET.SubElement(ET.SubElement(t, "text"), "text-style", ref=f"ts{k}").text = hook
            ET.SubElement(ET.SubElement(t, "text-style-def", id=f"ts{k}"), "text-style", **style)
        placed.append({"at": smpte(pos, fps), "src": smpte(s, fps), "dur": round(float(dur / fps), 1)})
        pos += dur
    seq.set("duration", when(pos, fps))

    ET.indent(root, space="  ")
    out.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n\n'
                   + ET.tostring(root, encoding="unicode") + "\n", encoding="utf-8")
    return placed
