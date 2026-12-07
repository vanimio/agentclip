"""The files Claude reads and writes when it, not Jev, chooses the clips.

`clipper prepare` writes transcript.txt; Claude reads it and writes picks.json;
`clipper render` turns picks.json into clips."""
from clipper.propose import at

# Fork: in focus mode, how much of the transcript to show around each tagged moment. More
# before than after: a laugh or a shout comes after the line that caused it.
FOCUS_BEFORE = 30
FOCUS_AFTER = 15


def stamp(t: float) -> str:
    return f"{int(t // 60):02d}:{t % 60:04.1f}"


def near(sents: list[dict], marks: dict[str, list[float]]) -> set[int]:
    """Indices of the sentences within the focus window of any tagged moment."""
    keep = set()
    for times in marks.values():
        for t in times:
            keep.update(range(at(sents, t - FOCUS_BEFORE), at(sents, t + FOCUS_AFTER) + 1))
    return keep


def transcript(sents: list[dict], marks: dict[str, list[float]], meta: dict, trend: dict[str, float],
               focus: bool = False) -> str:
    """Numbered sentences with timestamps, each tagged with the signals that point at it.
    `focus` keeps only the sentences around tagged moments; indices stay those of the full list."""
    tags: dict[int, set[str]] = {}
    for tag, times in marks.items():
        for t in times:
            tags.setdefault(at(sents, t), set()).add(tag)
    hot = sorted(trend, key=lambda t: -trend[t])[:30]
    head = [
        f"# {meta['title']}",
        f"# channel: {meta.get('channel') or 'n/a'}  |  length: {stamp(sents[-1]['e'])}  |  sentences: {len(sents)}",
        "# tags: replayed = YouTube's most-replayed parts, comments = viewers posted this timestamp,",
        "#       loud = audio energy peak, laugh = laughter, shout = shouting or screaming,",
        "#       swear = swearing (laugh and shout come from the whole soundtrack, so game audio can trigger them)",
        f"# hashtags on popular Shorts about this video: {' '.join('#' + t for t in hot) or 'none found'}",
    ]
    keep = near(sents, marks) if focus else set(range(len(sents)))
    if focus:
        head.append(f"# focus: only the {len(keep)} sentences around tagged moments are shown; "
                    "the numbers are those of the full transcript")
    lines, gap = [], None
    for k, s in enumerate(sents):
        if k not in keep:
            gap = gap if gap is not None else k
            continue
        if gap is not None:
            lines.append(f"... [{gap}-{k - 1}] skipped ({stamp(sents[gap]['s'])}-{stamp(sents[k - 1]['e'])})")
            gap = None
        lines.append(f"[{k}] {stamp(s['s'])}-{stamp(s['e'])}"
                     + (f" ({', '.join(sorted(tags[k]))})" if k in tags else "") + f" {s['text']}")
    if gap is not None:
        lines.append(f"... [{gap}-{len(sents) - 1}] skipped ({stamp(sents[gap]['s'])}-{stamp(sents[-1]['e'])})")
    return "\n".join(head + [""] + lines) + "\n"


def clips(picks: list[dict], sents: list[dict]) -> list[dict]:
    """Picks as written by Claude, made into the clip dicts render() takes."""
    out = []
    for p in picks:
        i, j = int(p["start"]), int(p["end"])
        if not 0 <= i <= j < len(sents):
            raise ValueError(f"pick {p} is outside sentences 0-{len(sents) - 1}")
        out.append({"i": i, "j": j, "s": sents[i]["s"], "e": sents[j]["e"],
                    "title": p.get("hook") or p.get("title", ""), "post_title": p.get("title", ""),
                    "description": p.get("description", ""),
                    "tags": [t.lstrip("#") for t in p.get("hashtags", [])],
                    "layout": p.get("layout")})  # Fork: a correction of the vertical layout
    return out
