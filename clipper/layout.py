"""Fork: a vertical 9:16 layout for streams, worked out per clip from the video itself.

- The facecam fills the top 40 % of the frame, cropped around the face.
- Below it, in the remaining 60 %: the whole chess board (never cropped, scaled to fit) when a
  board is on screen, otherwise the game, cropped to fill and kept clear of the facecam.
- A full-screen camera (just chatting) becomes a 9:16 crop around the face; with neither a face
  nor a board the frame is fitted over a blurred copy of itself.

Everything is found from a few frames of each clip: the face with YuNet, the facecam as the
straight-edged box around it, the board as the biggest 8x8 checker pattern. Facecam and board may
sit anywhere and move between scenes. A detected layout can be corrected per clip in picks.json
(`"layout"`) or saved once per scene in ~/.cache/clipper/layouts.json; boxes there are fractions
of the frame, [left, top, right, bottom]."""
import json
import subprocess
from pathlib import Path

import numpy as np

OUT_W, OUT_H = 1080, 1920
CAM_H = 768                 # 40 % of the height for the facecam
MAIN_H = OUT_H - CAM_H      # 60 % for the board or the game
DETECT_W = 960              # frames are analysed at this width
BOARD_W = 480               # and searched for a board at this one
BOARD_MARGIN = 0.04         # extra room around the board, as a share of its size
SAVED = Path.home() / ".cache" / "clipper" / "layouts.json"


# --- frames ------------------------------------------------------------------------------

def grab(src: str, s: float, e: float, n: int = 6) -> tuple[list[np.ndarray], int, int]:
    """n frames spread over the clip, resized to DETECT_W, plus the source size."""
    import cv2

    cap = cv2.VideoCapture(src)
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    out = []
    span = max(e - s, 0.1)
    for k in range(n):
        cap.set(cv2.CAP_PROP_POS_MSEC, (s + span * (k + 0.5) / n) * 1000)
        ok, frame = cap.read()
        if ok:
            out.append(cv2.resize(frame, (DETECT_W, round(frame.shape[0] * DETECT_W / frame.shape[1]))))
    cap.release()
    return out, w, h


# --- face --------------------------------------------------------------------------------

def face_model() -> Path:
    import urllib.request

    from clipper.render import YUNET

    model = Path.home() / ".cache" / "clipper" / "yunet.onnx"
    if not model.exists():
        model.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(YUNET, model)
    return model


def find_face(frames: list[np.ndarray], avoid=None) -> list[float] | None:
    """The face seen in most frames, as the median [x, y, w, h], or None. Faces inside `avoid`
    (the chess board) don't count."""
    import cv2

    if not frames:
        return None
    h, w = frames[0].shape[:2]
    det = cv2.FaceDetectorYN.create(str(face_model()), "", (w, h), 0.7)
    seen = []  # (frame, x, y, w, h)
    for k, f in enumerate(frames):
        found = det.detect(f)[1]
        for x, y, fw, fh in (found[:, :4] if found is not None else []):
            cx, cy = x + fw / 2, y + fh / 2
            if avoid and avoid[0] <= cx <= avoid[0] + avoid[2] and avoid[1] <= cy <= avoid[1] + avoid[3]:
                continue
            seen.append((k, x, y, fw, fh))
    groups: list[list[tuple]] = []
    for d in seen:
        cx = d[1] + d[3] / 2
        for g in groups:
            if abs(np.median([q[1] + q[3] / 2 for q in g]) - cx) < 0.08 * w:
                g.append(d)
                break
        else:
            groups.append([d])
    best = max(groups, key=lambda g: len({q[0] for q in g}), default=None)
    if not best or len({q[0] for q in best}) < max(2, len(frames) // 3):
        return None
    return [float(np.median([q[i] for q in best])) for i in range(1, 5)]


# --- chess board -------------------------------------------------------------------------

def _patch_means(ii: np.ndarray, xs: np.ndarray, ys: np.ndarray, size: int) -> np.ndarray:
    x0, y0 = xs.astype(int), ys.astype(int)
    x1, y1 = x0 + size, y0 + size
    return (ii[y1, x1] - ii[y0, x1] - ii[y1, x0] + ii[y0, x0]) / (size * size)


def alternation(g: np.ndarray, ii: np.ndarray, x: float, y: float, c: float) -> tuple[float, float]:
    """How clearly the 8x8 cells at (x, y) with cell size c alternate between two colours:
    (separation of the two groups in pooled standard deviations, their difference in grey)."""
    size = max(int(c * 0.14), 1)
    j, i = np.meshgrid(np.arange(8), np.arange(8))
    means = []
    for ox, oy in ((0.12, 0.12), (0.74, 0.12), (0.12, 0.74), (0.74, 0.74)):  # near the corners,
        xs, ys = x + (j + ox) * c, y + (i + oy) * c                            # where pieces rarely are
        if xs.min() < 0 or ys.min() < 0 or xs.max() + size >= g.shape[1] or ys.max() + size >= g.shape[0]:
            return 0.0, 0.0
        means.append(_patch_means(ii, xs, ys, size))
    cell = np.median(means, axis=0)
    odd = (i + j) % 2 == 1
    a, b = cell[~odd], cell[odd]
    diff = abs(a.mean() - b.mean())
    return float(diff / np.sqrt((a.var() + b.var()) / 2 + 4.0)), float(diff)


def _snap(profile: np.ndarray, start: float, c: float) -> tuple[float, float]:
    """Fine-tune where the inner grid lines sit, from a profile of edge strength."""
    best = (-1.0, start, c)
    for cc in np.arange(c - 1.0, c + 1.01, 0.25):
        for x0 in np.arange(start - c / 2, start + c / 2 + 0.01, 0.5):
            pos = x0 + cc * np.arange(1, 8)
            if pos.min() < 0 or pos.max() >= len(profile) - 1:
                continue
            v = np.interp(pos, np.arange(len(profile)), profile).sum()
            if v > best[0]:
                best = (v, x0, cc)
    return best[1], best[2]


def board_in(gray: np.ndarray) -> list[float] | None:
    """The biggest 8x8 checker pattern in one frame (grey, BOARD_W wide) as [x, y, w, h]."""
    import cv2

    g = cv2.GaussianBlur(gray.astype(np.float32), (3, 3), 0)
    hh, ww = g.shape
    best = None
    for c in range(max(6, int(hh * 0.35 / 8)), int(hh / 8) + 2):
        # On a board, the cell one step right or down has the other colour, the one diagonally
        # across the same colour. Averaged over 7x7 cells, flat UI and moving game score low.
        base = g[:-c, :-c]
        m = np.minimum(np.abs(base - g[:-c, c:]), np.abs(base - g[c:, :-c])) - np.abs(base - g[c:, c:])
        k = 7 * c
        if m.shape[0] <= k or m.shape[1] <= k:
            continue
        ii = cv2.integral(m)
        win = ii[k:, k:] - ii[:-k, k:] - ii[k:, :-k] + ii[:-k, :-k]
        y, x = np.unravel_index(int(np.argmax(win)), win.shape)
        score = win[y, x] / (k * k)
        if best is None or score > best[0]:
            best = (score, float(x), float(y), float(c))
    if not best or best[0] < 8:
        return None
    _, x, y, c = best
    gx = np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3))
    gy = np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3))
    rows = slice(int(max(y, 0)), int(min(y + 8 * c, hh)))
    cols = slice(int(max(x, 0)), int(min(x + 8 * c, ww)))
    x, cx = _snap(gx[rows].sum(axis=0), x, c)
    y, cy = _snap(gy[:, cols].sum(axis=1), y, c)
    c = (cx + cy) / 2
    sep, diff = alternation(g, cv2.integral(g), x, y, c)
    if sep < 2.5 or diff < 18:
        return None
    return [x, y, 8 * c, 8 * c]


def find_board(frames: list[np.ndarray]) -> list[float] | None:
    """The chess board seen in most frames, in DETECT_W pixels, or None."""
    import cv2

    boxes = []
    for f in frames:
        small = cv2.resize(f, (BOARD_W, round(f.shape[0] * BOARD_W / f.shape[1])))
        b = board_in(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY))
        if b:
            boxes.append([v * DETECT_W / BOARD_W for v in b])
    if len(boxes) < max(2, (len(frames) + 1) // 2):
        return None
    return [float(np.median([b[i] for b in boxes])) for i in range(4)]


# --- facecam -----------------------------------------------------------------------------

def _lines(cons: np.ndarray, lo: int, hi: int, nearest_first: bool) -> list[int]:
    """Positions in [lo, hi) where an edge runs consistently, merged and ordered by distance."""
    idx = [p for p in range(max(lo, 0), min(hi, len(cons))) if cons[p] >= 0.8]
    merged = []
    for p in idx:
        if merged and p - merged[-1][-1] <= 2:
            merged[-1].append(p)
        else:
            merged.append([p])
    pos = [max(run, key=lambda q: cons[q]) for run in merged]
    return sorted(pos, reverse=nearest_first)


def find_cam(frames: list[np.ndarray], face: list[float], board=None) -> tuple[list[float], bool]:
    """The facecam: the straight-edged box around the face. Returns [x, y, w, h] and whether
    its edges were found (False: a box estimated from the face size)."""
    import cv2

    h, w = frames[0].shape[:2]
    grays = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32) for f in frames]
    # Overlay borders don't move; the median over the frames keeps them and drops most game edges.
    gx = np.median([np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)) for g in grays], axis=0)
    gy = np.median([np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)) for g in grays], axis=0)
    t = 60.0
    fx, fy, fw, fh = face
    vy = slice(int(max(fy - 0.8 * fh, 0)), int(min(fy + 1.8 * fh, h)))
    hx = slice(int(max(fx - 0.8 * fw, 0)), int(min(fx + 1.8 * fw, w)))
    col = (gx[vy] > t).mean(axis=0)
    row = (gy[:, hx] > t).mean(axis=1)
    lefts = _lines(col, 1, int(fx - 0.3 * fw), True)[:4] + [0]
    rights = _lines(col, int(fx + 1.3 * fw), w - 1, False)[:4] + [w]
    tops = _lines(row, 1, int(fy - 0.3 * fh), True)[:4] + [0]
    bottoms = _lines(row, int(fy + 1.3 * fh), h - 1, False)[:4] + [h]

    def support(x0, y0, x1, y1) -> float:
        sides = []
        if x0 > 0:
            sides.append((gx[y0:y1, max(x0 - 1, 0):x0 + 2].max(axis=1) > t).mean())
        if x1 < w:
            sides.append((gx[y0:y1, x1 - 2:x1 + 1].max(axis=1) > t).mean())
        if y0 > 0:
            sides.append((gy[max(y0 - 1, 0):y0 + 2, x0:x1].max(axis=0) > t).mean())
        if y1 < h:
            sides.append((gy[y1 - 2:y1 + 1, x0:x1].max(axis=0) > t).mean())
        return min(sides) if sides else 1.0

    best = None
    for x0 in lefts:
        for x1 in rights:
            for y0 in tops:
                for y1 in bottoms:
                    bw, bh = x1 - x0, y1 - y0
                    if not (0.75 <= bw / bh <= 2.4 and 0.08 <= fw / bw <= 0.65 and 0.1 <= fh / bh <= 0.8):
                        continue
                    if board and _overlap([x0, y0, bw, bh], board) > 0.1 * board[2] * board[3]:
                        continue
                    s = support(x0, y0, x1, y1)
                    if s < 0.6:
                        continue
                    key = (round(s, 1), -bw * bh)  # well supported first, then the tightest
                    if best is None or key > best[0]:
                        best = (key, [float(x0), float(y0), float(bw), float(bh)])
    if best:
        # Step inside the found edges so a drawn frame around the facecam stays out of the crop.
        x0, y0, bw, bh = best[1]
        ix, iy = (4 if x0 > 0 else 0, 4 if x0 + bw < w else 0), (4 if y0 > 0 else 0, 4 if y0 + bh < h else 0)
        ix = (max(ix[0], bw * 0.04 * (ix[0] > 0)), max(ix[1], bw * 0.04 * (ix[1] > 0)))
        iy = (max(iy[0], bh * 0.04 * (iy[0] > 0)), max(iy[1], bh * 0.04 * (iy[1] > 0)))
        return [x0 + ix[0], y0 + iy[0], bw - ix[0] - ix[1], bh - iy[0] - iy[1]], True
    bw = min(4.2 * fw, w)
    bh = min(bw / 1.6, h)
    x0 = min(max(fx + fw / 2 - bw / 2, 0), w - bw)
    y0 = min(max(fy + fh / 2 - 0.42 * bh, 0), h - bh)
    return [x0, y0, bw, bh], False


def _overlap(a, b) -> float:
    ox = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    oy = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    return ox * oy


# --- plan --------------------------------------------------------------------------------

def _frac(box, w, h):
    return [round(box[0] / w, 4), round(box[1] / h, 4), round((box[0] + box[2]) / w, 4),
            round((box[1] + box[3]) / h, 4)]


def _px(frac, w, h):
    x0, y0, x1, y1 = frac
    return [x0 * w, y0 * h, (x1 - x0) * w, (y1 - y0) * h]


def game_window(w: int, h: int, cam) -> list[float]:
    """A full-height window with the shape of the lower area, kept clear of the facecam (and its
    frame) where it fits, as central as possible."""
    gw = min(h * OUT_W / MAIN_H, w)
    pad = 0.015 * w
    near = [cam[0] - pad, cam[1] - pad, cam[2] + 2 * pad, cam[3] + 2 * pad] if cam else None
    best = None
    for x in np.linspace(0, w - gw, 97):
        hit = _overlap([x, 0, gw, h], near) / (gw * h) if near else 0
        cost = hit + (0.2 if hit else 0) + 0.3 * abs(x + gw / 2 - w / 2) / w
        if best is None or cost < best[0]:
            best = (cost, float(x))
    return [best[1], 0.0, gw, float(h)]


def load_saved() -> dict:
    try:
        return json.loads(SAVED.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def plan(src: str, s: float, e: float, override: dict | None = None, saved: dict | None = None) -> dict:
    """The layout for one clip. Boxes are in source pixels as [x, y, w, h]."""
    override = override or {}
    frames, w, h = grab(src, s, e)
    if not frames or w / h <= 9 / 16 + 0.01:  # nothing to read, or already upright: fit it whole
        return {"scene": "none", "cam": None, "face": None, "main": [0, 0, w, h], "fit": True,
                "w": w, "h": h, "found": "nothing"}
    k = w / DETECT_W
    board = find_board(frames)
    face = find_face(frames, avoid=board)
    cam, edges = find_cam(frames, face, board) if face else (None, False)
    to_src = (lambda b: [v * k for v in b] if b else None)
    board, face, cam = to_src(board), to_src(face), to_src(cam)
    scene = "chess" if board else ("game" if face else "none")
    if cam and cam[2] * cam[3] > 0.6 * w * h and not board:
        scene = "talk"
    found = "board" if board else ""
    found += (" + " if found else "") + ("facecam" if edges else "face") if face else ""

    # A facecam saved for this scene wins when the face is inside it, and stands in when no face
    # was seen at all (looking down at the board, away from the desk).
    keep = (saved if saved is not None else load_saved()).get("chess" if board else "game", {})
    if keep.get("cam") and scene != "talk":
        sc = _px(keep["cam"], w, h)
        if face is None:
            scene, cam, found = scene if board else "game", sc, (found + " + " if found else "") + "saved facecam"
        elif sc[0] <= face[0] + face[2] / 2 <= sc[0] + sc[2] and sc[1] <= face[1] + face[3] / 2 <= sc[1] + sc[3]:
            cam, found = sc, found + " (saved facecam)"
    scene = override.get("scene", scene)
    if override.get("cam"):
        cam, found = _px(override["cam"], w, h), found + " (facecam from picks.json)"
    if scene in ("none", "talk") or override.get("cam") is False:
        cam = cam if scene == "talk" else None

    if override.get("main"):
        main = _px(override["main"], w, h)
    elif scene == "chess" and board:
        m = board[2] * BOARD_MARGIN
        x0, y0 = max(board[0] - m, 0), max(board[1] - m, 0)
        x1, y1 = min(board[0] + board[2] + m, w), min(board[1] + board[3] + m, h)
        main = [x0, y0, x1 - x0, y1 - y0]
    elif scene == "game":
        main = game_window(w, h, cam)
    else:
        main = [0.0, 0.0, float(w), float(h)]
    return {"scene": scene, "cam": cam, "face": face, "main": main,
            "fit": scene in ("chess", "none"), "w": w, "h": h, "found": found or "nothing"}


def describe(p: dict) -> dict:
    """The plan in fractions of the frame, the form picks.json and layouts.json use."""
    w, h = p["w"], p["h"]
    return {"scene": p["scene"], "found": p["found"],
            "cam": _frac(p["cam"], w, h) if p["cam"] else None,
            "main": _frac(p["main"], w, h)}


# --- ffmpeg ------------------------------------------------------------------------------

def _even(v: float, least: int = 0) -> int:
    return max(int(round(v / 2)) * 2, least)


def _crop(box, p: dict) -> str:
    """An ffmpeg crop on even pixels that stays inside the frame."""
    x, y = min(_even(box[0]), p["w"] - 2), min(_even(box[1]), p["h"] - 2)
    cw = min(_even(box[2], 2), (p["w"] - x) // 2 * 2)
    ch = min(_even(box[3], 2), (p["h"] - y) // 2 * 2)
    return f"crop={cw}:{ch}:{x}:{y}"


def cam_crop(p: dict) -> list[float]:
    """The part of the facecam that fills the top area: its shape, centred on the face."""
    x, y, bw, bh = p["cam"]
    aspect = OUT_W / CAM_H
    face = p["face"] or [x + bw / 2, y + bh / 2, 0, 0]
    fx, fy = face[0] + face[2] / 2, face[1] + face[3] / 2
    if bw / bh > aspect:
        cw = bh * aspect
        return [min(max(fx - cw / 2, x), x + bw - cw), y, cw, bh]
    ch = bw / aspect
    return [x, min(max(fy - 0.45 * ch, y), y + bh - ch), bw, ch]


def _fit(src_label: str, box, width: int, height: int, out: str, p: dict) -> str:
    """Scale a box to fit width x height without cropping it, over a blurred copy of itself."""
    c = _crop(box, p)
    return (f"[{src_label}]{c},split[{out}b][{out}f];"
            f"[{out}b]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
            f"boxblur=20:2,eq=brightness=-0.12[{out}bg];"
            f"[{out}f]scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2[{out}fg];"
            f"[{out}bg][{out}fg]overlay=(W-w)/2:(H-h)/2")


def graph(p: dict, head: str = "", tail: str = "") -> str:
    """An ffmpeg filter graph that turns the source into the 1080x1920 layout. `head` runs first
    on the source (e.g. a cut), `tail` last on the result (e.g. burned-in captions)."""
    pre = f"{head}," if head else ""
    post = f",{tail}" if tail else ""
    if p["scene"] == "talk" and p["face"]:
        fx = p["face"][0] + p["face"][2] / 2
        cw = min(p["h"] * 9 / 16, p["w"])
        x = min(max(fx - cw / 2, 0), p["w"] - cw)
        return f"{pre}{_crop([x, 0, cw, p['h']], p)},scale={OUT_W}:{OUT_H}{post}"
    if not p["cam"]:
        return f"{pre}null[src];" + _fit("src", p["main"], OUT_W, OUT_H, "m", p) + post
    top = f"[c]{_crop(cam_crop(p), p)},scale={OUT_W}:{CAM_H}[top]"
    if p["fit"]:
        bottom = _fit("m", p["main"], OUT_W, MAIN_H, "x", p) + "[bot]"
    else:
        bottom = f"[m]{_crop(p['main'], p)},scale={OUT_W}:{MAIN_H}[bot]"
    return f"{pre}split[c][m];{top};{bottom};[top][bot]vstack=inputs=2{post}"


def previews(src: str, p: dict, t: float, out: Path, name: str) -> list[Path]:
    """Two pictures to check a layout by eye: the vertical result, and the source frame with what
    was found drawn on it over a 10 % grid."""
    import cv2

    out.mkdir(parents=True, exist_ok=True)
    result = out / f"{name}.jpg"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.3f}", "-i", src, "-frames:v", "1",
                    "-filter_complex", graph(p), "-q:v", "3", str(result)], check=True)
    cap = cv2.VideoCapture(src)
    cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
    ok, frame = cap.read()
    cap.release()
    shots = [result]
    if ok:
        k = DETECT_W / frame.shape[1]
        img = cv2.resize(frame, (DETECT_W, round(frame.shape[0] * k)))
        hh = img.shape[0]
        for i in range(1, 10):
            x, y = int(DETECT_W * i / 10), int(hh * i / 10)
            cv2.line(img, (x, 0), (x, hh), (200, 200, 200), 1)
            cv2.line(img, (0, y), (DETECT_W, y), (200, 200, 200), 1)
            cv2.putText(img, f"{i / 10:.1f}", (x + 2, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (255, 255, 255), 1)
            cv2.putText(img, f"{i / 10:.1f}", (2, y - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (255, 255, 255), 1)
        for box, colour, label in ((p["main"], (0, 165, 255), "board" if p["scene"] == "chess" else "main"),
                                   (p["cam"], (0, 220, 0), "facecam"), (p["face"], (255, 120, 0), "face")):
            if box:
                x0, y0 = int(box[0] * k), int(box[1] * k)
                x1, y1 = int((box[0] + box[2]) * k), int((box[1] + box[3]) * k)
                cv2.rectangle(img, (x0, y0), (x1, y1), colour, 2)
                cv2.putText(img, label, (x0 + 4, y0 + 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, colour, 2)
        found = out / f"{name}-found.jpg"
        cv2.imwrite(str(found), img)
        shots.append(found)
    return shots


def render_clip(src: str, p: dict, s: float, e: float, out: Path, enc: str) -> Path:
    """Seconds s to e of the source in the vertical layout, for editing: no captions, no cuts."""
    quality = ["-preset", "p5", "-cq", "19"] if enc.endswith("nvenc") else ["-preset", "veryfast", "-crf", "18"]
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{s:.3f}", "-t", f"{e - s:.3f}", "-i", src,
                    "-filter_complex", graph(p), "-c:v", enc, *quality, "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)], check=True)
    return out
