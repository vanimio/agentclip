"""Fork: tests for the vertical layout (facecam on top, board or game below)."""
import cv2
import numpy as np
import pytest

from clipper import layout

W, H = layout.DETECT_W, 540  # frames are analysed at this size


def board_frame(x, y, size, light, dark, seed=0):
    rng = np.random.default_rng(seed)
    img = np.full((H, W, 3), (22, 24, 26), np.uint8)
    cv2.rectangle(img, (10, 40), (int(x) - 20, 500), (40, 43, 46), -1)      # move list panel
    for i in range(10):
        cv2.putText(img, f"{i + 1}. e4 e5", (20, 70 + 40 * i), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (210, 210, 210), 1)
    c = size / 8
    for r in range(8):
        for q in range(8):
            colour = light if (r + q) % 2 == 0 else dark
            x0, y0 = int(round(x + q * c)), int(round(y + r * c))
            cv2.rectangle(img, (x0, y0), (int(round(x + (q + 1) * c)) - 1, int(round(y + (r + 1) * c)) - 1), colour, -1)
            if r in (0, 1, 6, 7) or rng.random() < 0.15:  # pieces
                cv2.circle(img, (int(x0 + c / 2), int(y0 + c / 2)), int(c * 0.35),
                           (240, 240, 240) if r > 3 else (25, 25, 25), -1)
    return img


def small_grey(img):
    small = cv2.resize(img, (layout.BOARD_W, round(img.shape[0] * layout.BOARD_W / img.shape[1])))
    return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)


@pytest.mark.parametrize("x, y, size, light, dark", [
    (260, 25, 490, (181, 217, 240), (99, 136, 181)),   # lichess brown, nearly full height
    (520, 200, 250, (208, 236, 235), (86, 149, 119)),  # chess.com green, small and low
    (40, 60, 400, (200, 200, 200), (90, 90, 90)),      # grey theme at the left edge
])
def test_board_is_found_whole(x, y, size, light, dark):
    box = layout.board_in(small_grey(board_frame(x, y, size, light, dark)))
    assert box is not None
    k = W / layout.BOARD_W
    got = [v * k for v in box]
    tol = 0.025 * size
    assert abs(got[0] - x) < tol and abs(got[1] - y) < tol and abs(got[2] - size) < 2 * tol


def test_no_board_in_gameplay_or_plain_ui():
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    game = np.dstack([127 + 120 * np.sin(xx / 45), 127 + 120 * np.sin(yy / 35), 127 + 120 * np.sin((xx + yy) / 60)])
    assert layout.board_in(small_grey(game.astype(np.uint8))) is None
    ui = np.full((H, W, 3), 30, np.uint8)
    for i in range(12):
        cv2.putText(ui, "Chat message number %d" % i, (20, 30 + 40 * i), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (220, 220, 220), 2)
    assert layout.board_in(small_grey(ui)) is None


def cam_frames(box, border, n=4):
    """Frames with moving game content and a facecam at `box`, a light 'face' inside it."""
    out = []
    x0, y0, x1, y1 = box
    for t in range(n):
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        img = np.dstack([127 + 120 * np.sin(xx / 40 + t), 127 + 120 * np.sin(yy / 30 - t),
                         127 + 100 * np.sin((xx - yy) / 50 + 2 * t)]).astype(np.uint8)
        img[y0:y1, x0:x1] = (70, 85, 100)
        cx, cy = (x0 + x1) // 2 + 2 * t, (y0 + y1) // 2
        cv2.ellipse(img, (cx, cy), (22, 30), 0, 0, 360, (150, 170, 210), -1)
        if border:
            cv2.rectangle(img, (x0 - 2, y0 - 2), (x1 + 1, y1 + 1), (240, 240, 240), 2)
        out.append(img)
    return out


@pytest.mark.parametrize("border", [True, False])
def test_facecam_is_the_box_around_the_face(border):
    box = (20, 360, 260, 520)   # bottom left, 240 x 160
    frames = cam_frames(box, border)
    face = [(box[0] + box[2]) / 2 - 22, (box[1] + box[3]) / 2 - 30, 44, 60]
    cam, edges = layout.find_cam(frames, face)
    assert edges
    assert abs(cam[0] - box[0]) < 14 and abs(cam[1] - box[1]) < 14
    assert abs(cam[0] + cam[2] - box[2]) < 14 and abs(cam[1] + cam[3] - box[3]) < 14


def test_facecam_falls_back_to_the_face_size():
    frames = [np.full((H, W, 3), 90, np.uint8) for _ in range(3)]   # no edges anywhere
    face = [400.0, 200.0, 40.0, 54.0]
    cam, edges = layout.find_cam(frames, face)
    assert not edges
    assert cam[0] <= face[0] and cam[1] <= face[1]
    assert cam[0] + cam[2] >= face[0] + face[2] and cam[1] + cam[3] >= face[1] + face[3]


def test_game_window_keeps_clear_of_the_facecam():
    w, h = 1920, 1080
    win = layout.game_window(w, h, None)
    assert abs(win[0] + win[2] / 2 - w / 2) < 30 and win[3] == h
    assert abs(win[2] / win[3] - layout.OUT_W / layout.MAIN_H) < 0.01
    cam = [30, 700, 500, 340]
    win = layout.game_window(w, h, cam)
    assert win[0] >= cam[0] + cam[2]


def plan(**kw):
    p = {"scene": "chess", "cam": [1440.0, 80.0, 440.0, 250.0], "face": [1630.0, 180.0, 70.0, 90.0],
         "main": [485.0, 65.0, 950.0, 950.0], "fit": True, "w": 1920, "h": 1080, "found": "board + facecam"}
    return p | kw


def test_top_crop_has_the_top_area_shape_and_stays_in_the_facecam():
    x, y, cw, ch = layout.cam_crop(plan())
    assert abs(cw / ch - layout.OUT_W / layout.CAM_H) < 0.01
    assert 1440 <= x and x + cw <= 1880 and 80 <= y and y + ch <= 330
    assert x <= 1630 + 35 <= x + cw   # the face is in it


def test_graphs_for_each_scene():
    split = layout.graph(plan(), head="select='1'", tail="ass=x.ass")
    assert split.startswith("select='1',split[c][m]") and "vstack=inputs=2,ass=x.ass" in split
    assert f"scale={layout.OUT_W}:{layout.CAM_H}" in split and "force_original_aspect_ratio=decrease" in split
    for crop in [c for c in split.split(",") if c.startswith("[c]crop=") or c.startswith("crop=")]:
        assert all(int(v) % 2 == 0 for v in crop.split("=")[1].split(":"))
    game = layout.graph(plan(scene="game", fit=False, main=[540.0, 0.0, 1012.0, 1080.0]))
    assert f"crop=1012:1080:540:0,scale={layout.OUT_W}:{layout.MAIN_H}" in game
    edge = layout.graph(plan(scene="game", fit=False, main=[910.0, 0.0, 1012.0, 1080.0]))
    assert "crop=1010:1080:910:0" in edge   # a box 2 px past the edge is cut back inside the frame
    talk = layout.graph(plan(scene="talk", cam=[0, 0, 1920, 1080]))
    assert talk.endswith(f"scale={layout.OUT_W}:{layout.OUT_H}") and "split" not in talk
    alone = layout.graph(plan(cam=None))
    assert "vstack" not in alone and "boxblur" in alone


def test_plan_takes_corrections_and_saved_facecams(monkeypatch):
    frames = [np.zeros((H, W, 3), np.uint8)]
    monkeypatch.setattr(layout, "grab", lambda src, s, e, n=6: (frames, 1920, 1080))
    monkeypatch.setattr(layout, "find_board", lambda f: [242.5, 50.0, 440.0, 440.0])
    monkeypatch.setattr(layout, "find_face", lambda f, avoid=None: None)   # looking down at the board
    saved = {"chess": {"cam": [0.75, 0.07, 0.98, 0.3]}}
    p = layout.plan("vod.mp4", 0, 10, saved=saved)
    assert p["scene"] == "chess" and "saved facecam" in p["found"]
    assert [round(v) for v in p["cam"]] == [1440, 76, 442, 248]
    p = layout.plan("vod.mp4", 0, 10, saved={})
    assert p["cam"] is None   # no face, nothing saved: the board alone
    p = layout.plan("vod.mp4", 0, 10, override={"cam": [0.0, 0.0, 0.25, 0.3]}, saved={})
    assert [round(v) for v in p["cam"]] == [0, 0, 480, 324] and "picks.json" in p["found"]
    assert layout.describe(p)["cam"] == [0.0, 0.0, 0.25, 0.3]
