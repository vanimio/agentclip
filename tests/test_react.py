"""Fork: tests for the reaction tags (laugh, shout, swear) and focus mode."""
import subprocess

import numpy as np
import pytest
import torch

from clipper import react
from clipper.handoff import transcript
from clipper.panns import Cnn14Sed


def words(*pairs):
    return [{"s": float(t), "e": float(t) + 0.3, "w": w} for t, w in pairs]


def sents(n, secs=5.0):
    return [{"s": k * secs, "e": (k + 1) * secs, "text": f"line {k}."} for k in range(n)]


def test_swears_find_german_english_and_bleeped_words():
    ws = words((1, "Scheiße!"), (2, "verdammte"), (3, "Fuck,"), (4, "f***"), (5, "Arschloch"),
               (6, "Marsch"), (7, "Mistel"), (8, "Mist!"), (9, "Kacke"), (10, "schön"))
    assert react.swears(ws) == [1.0, 2.0, 3.0, 4.0, 5.0, 8.0, 9.0]


def test_swears_take_extra_words_from_a_file(tmp_path):
    extra = tmp_path / "swears.txt"
    extra.write_text("# meine\nboah\nkrass*\n", encoding="utf-8")
    ws = words((1, "Boah"), (2, "krasser"), (3, "Kraftwerk"))
    assert react.swears(ws) == []
    assert react.swears(ws, extra) == [1.0, 2.0]


def test_marks_keep_strong_reactions_spaced_apart():
    laugh = [0.0] * 200
    laugh[10], laugh[12], laugh[100], laugh[150] = 0.9, 0.8, 0.6, 0.1   # 5 s, 6 s, 50 s, 75 s
    out = react.marks({"laugh": laugh}, [30.0, 31.0, 32.0, 90.0], k=5)
    assert out["laugh"] == [5.0, 50.0]          # 6 s is too close to 5 s, 75 s is too weak
    assert out["swear"][0] in (30.0, 31.0, 32.0) and 90.0 in out["swear"]


def test_focus_shows_only_lines_near_tags_and_keeps_their_numbers():
    text = transcript(sents(100), {"laugh": [250.0], "loud": []}, {"title": "T"}, {}, focus=True)
    assert "[50] 04:10.0-04:15.0 (laugh) line 50." in text
    assert "[44] " in text and "[53] " in text           # 30 s before, 15 s after
    assert "[10] " not in text and "[90] " not in text
    assert "... [0-43] skipped" in text and "... [54-99] skipped" in text
    full = transcript(sents(100), {"laugh": [250.0]}, {"title": "T"}, {})
    assert "[10] " in full and "skipped" not in full


def test_network_matches_the_shape_of_the_original():
    net = Cnn14Sed().eval()
    with torch.no_grad():
        out = net(torch.zeros(2, 10 * 32000))
    assert out.shape == (2, 31, 527)   # one step per 0.32 s
    assert len(net.state_dict()) == 84  # the keys the released checkpoint holds


class Burst(torch.nn.Module):
    """Stands in for the network: says "laughter" wherever the audio is loud."""
    def forward(self, wave):
        steps = (wave.shape[1] // 320 + 1) // 32
        energy = wave[:, : steps * 10240].reshape(wave.shape[0], steps, 10240).abs().mean(-1)
        probs = torch.zeros(wave.shape[0], steps, 527)
        probs[:, :, 16] = (energy > 0.02).float()   # lavfi sine peaks at 1/8
        return probs


def test_listen_puts_reactions_at_the_right_time(tmp_path):
    # 150 s of near-silence with a loud tone from 75 s to 77 s: past the first 60 s chunk.
    path = tmp_path / "vod.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=150", "-af", "volume='if(between(t,75,77),1,0.001)':eval=frame",
                    str(path)], check=True)
    out = react.listen(str(path), net=Burst(), device="cpu")
    laugh = np.array(out["laugh"])
    assert abs(len(laugh) * 0.5 - 150) <= 1
    hot = np.flatnonzero(laugh > 0.5) * 0.5
    assert hot.size and 74 <= hot.min() and hot.max() <= 77.5
    assert max(out["shout"]) == 0


@pytest.mark.parametrize("dur", [0.4, 61.0])
def test_listen_handles_odd_lengths(tmp_path, dur):
    path = tmp_path / "short.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=32000:cl=mono",
                    "-t", str(dur), str(path)], check=True)
    out = react.listen(str(path), net=Burst(), device="cpu")
    assert set(out) == {"laugh", "shout"} and all(v == 0 for v in out["laugh"])
