"""Fork: how the streamer reacts, not what the audience does.

Laughter and shouting come from the audio, swearing from the transcript. Each becomes a tag in
transcript.txt next to `loud`, so Claude sees where something happened even when chat was quiet.

The audio model is PANNs Cnn14 (see clipper/panns.py), trained on AudioSet. It runs on the
whole soundtrack, so game audio, music and alerts can trigger it too; that works well enough
when the voice is louder than the game. Claude still judges every tagged line."""
import hashlib
import json
import pickle
import re
import subprocess
import urllib.request
from pathlib import Path

import numpy as np

from clipper.perceive import HOP
from clipper.propose import peaks

# AudioSet class indices, from metadata/class_labels_indices.csv in the PANNs repository.
CLASSES = {
    "laugh": [16, 18, 19, 20, 21],      # Laughter, Giggle, Snicker, Belly laugh, Chuckle/chortle
    "shout": [8, 9, 10, 11, 12, 14],    # Shout, Bellow, Whoop, Yell, Battle cry, Screaming
}
# A per-step probability above this counts as a lead. Claude decides whether it's a clip.
MIN_SCORE = {"laugh": 0.25, "shout": 0.25}

CHUNK = 60  # seconds of audio per forward pass
BATCH = 4

CKPT_NAME = "Cnn14_DecisionLevelMax_mAP=0.385.pth"
CKPT_URL = "https://zenodo.org/records/3987831/files/Cnn14_DecisionLevelMax_mAP%3D0.385.pth?download=1"
RECORD_API = "https://zenodo.org/api/records/3987831"
CACHE = Path.home() / ".cache" / "clipper"
WEIGHTS = CACHE / "cnn14_sed.pt"  # the network weights alone, loaded with weights_only=True

# Common swearing in German and English. `*` at the end matches the start of a word, so
# "scheiß*" also finds "Scheißegal". Add your own words in swears.txt, one per line.
SWEARS = """
scheiß* scheis* verdammt* verflucht* verflixt* verfickt* fick* kack* mist dreck drecks*
arsch* fuck* shit* bullshit damn* goddamn* crap wtf
""".split()


def _get(url: str, timeout: float = 60):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "clipper"}),
                                  timeout=timeout)


def zenodo_md5() -> str | None:
    """The checkpoint's md5 as listed on its Zenodo record, or None if that can't be read."""
    try:
        with _get(RECORD_API, timeout=30) as r:
            files = json.load(r).get("files") or []
    except (OSError, ValueError):
        return None
    if isinstance(files, dict):  # newer API shape
        files = files.get("entries") or []
        files = list(files.values()) if isinstance(files, dict) else files
    for f in files:
        if f.get("key") == CKPT_NAME and str(f.get("checksum", "")).startswith("md5:"):
            return f["checksum"][4:]
    return None


def weights() -> Path:
    """The network weights, downloaded once (about 310 MB) from the PANNs record on Zenodo."""
    if WEIGHTS.exists():
        return WEIGHTS
    import torch

    CACHE.mkdir(parents=True, exist_ok=True)
    raw = CACHE / (CKPT_NAME + ".part")
    print("downloading the laughter/shouting model (about 310 MB, only once)...", flush=True)
    md5 = hashlib.md5()
    with _get(CKPT_URL) as r, open(raw, "wb") as f:
        while block := r.read(1 << 20):
            f.write(block)
            md5.update(block)
    expected = zenodo_md5()
    if expected and md5.hexdigest() != expected:
        raw.unlink()
        raise RuntimeError("the downloaded model doesn't match its checksum; run prepare again")
    try:
        ckpt = torch.load(raw, map_location="cpu", weights_only=True)
    except pickle.UnpicklingError:
        # The released checkpoint also stores the training sampler's numpy state, which the
        # safe loader refuses. Unpickle it fully only if it matched the md5 Zenodo lists for
        # the PANNs authors' record; keep just the weights so later loads stay safe.
        if not expected:
            raw.unlink()
            raise RuntimeError("couldn't verify the model download against Zenodo; run prepare again")
        ckpt = torch.load(raw, map_location="cpu", weights_only=False)
    torch.save(ckpt["model"], WEIGHTS)
    raw.unlink()
    return WEIGHTS


def pcm_chunks(path: str, seconds: int = CHUNK):
    """The audio as 32 kHz mono float chunks, streamed so a long VOD never sits in memory whole."""
    from clipper.panns import SR

    proc = subprocess.Popen(["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", str(SR),
                             "-f", "s16le", "-"], stdout=subprocess.PIPE)
    n = seconds * SR * 2
    try:
        while buf := proc.stdout.read(n):
            yield np.frombuffer(buf[: len(buf) // 2 * 2], np.int16).astype(np.float32) / 32768
    finally:
        proc.stdout.close()
        proc.wait()


def listen(path: str, net=None, device: str | None = None) -> dict[str, list[float]]:
    """Laughter and shouting scores (0-1) per HOP seconds of the video's audio."""
    import torch

    from clipper.panns import HOP_SAMPLES, POOLING, SR, Cnn14Sed

    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    if net is None:
        net = Cnn14Sed()
        net.load_state_dict(torch.load(weights(), map_location="cpu", weights_only=True))
        net = net.to(device).eval()
    step = HOP_SAMPLES * POOLING / SR  # seconds per output step
    cols = {tag: torch.tensor(c) for tag, c in CLASSES.items()}
    times, scores = [], {tag: [] for tag in CLASSES}

    def run(batch: list[np.ndarray], starts: list[float]):
        lengths = [len(b) / SR for b in batch]
        width = max(max(len(b) for b in batch), SR)  # the network needs at least ~1 s
        wave = np.zeros((len(batch), width), np.float32)
        for i, b in enumerate(batch):
            wave[i, : len(b)] = b
        with torch.no_grad():
            probs = net(torch.from_numpy(wave).to(device)).float().cpu()
        for i, (start, length) in enumerate(zip(starts, lengths)):
            t = start + np.arange(probs.shape[1]) * step
            keep = t < start + length
            times.append(t[keep])
            for tag, c in cols.items():
                scores[tag].append(probs[i][:, c].max(dim=1).values.numpy()[keep])

    batch, starts, start, reported = [], [], 0.0, 0.0
    for chunk in pcm_chunks(path):
        if batch and len(chunk) != len(batch[0]):  # the short last chunk runs on its own
            run(batch, starts)
            batch, starts = [], []
        batch.append(chunk)
        starts.append(start)
        start += len(chunk) / SR
        if len(batch) == BATCH:
            run(batch, starts)
            batch, starts = [], []
        if start - reported >= 1800:
            reported = start
            print(f"laughter/shouting: {int(start // 3600)}:{int(start % 3600 // 60):02d}:00 analysed", flush=True)
    if batch:
        run(batch, starts)
    if not times:
        return {tag: [] for tag in CLASSES}

    t = np.concatenate(times)
    bins = (t / HOP).astype(int)
    out = {}
    for tag in CLASSES:
        per_bin = np.zeros(bins.max() + 1, np.float32)
        np.maximum.at(per_bin, bins, np.concatenate(scores[tag]))
        out[tag] = per_bin.round(3).tolist()
    return out


def swear_words(extra: Path | None = None) -> re.Pattern:
    words = list(SWEARS)
    if extra:
        words += [w.strip().lower() for w in extra.read_text(encoding="utf-8").splitlines()
                  if w.strip() and not w.strip().startswith("#")]
    alts = [re.escape(w[:-1]) + r"\w*" if w.endswith("*") else re.escape(w) for w in words]
    return re.compile(rf"(?:{'|'.join(alts)})")


def swears(words: list[dict], extra: Path | None = None) -> list[float]:
    """Start times of swear words in the transcript. A word Whisper bleeped ("f***") counts too."""
    pat = swear_words(extra)
    out = []
    for w in words:
        token = re.sub(r"[^\w*]", "", w["w"].lower())
        if pat.fullmatch(token) or re.fullmatch(r"\w+\*+\w*", token):
            out.append(w["s"])
    return out


def marks(scores: dict[str, list[float]], swear_times: list[float], k: int) -> dict[str, list[float]]:
    """Times to tag, per reaction: the k strongest moments, at least 20 s apart."""
    out = {}
    for tag, vals in scores.items():
        hits = [i for i, v in enumerate(vals) if v >= MIN_SCORE.get(tag, 0.25)]
        out[tag] = peaks([vals[i] for i in hits], [i * HOP for i in hits], k)
    if swear_times:
        ts = np.array(sorted(swear_times))
        # A burst of swearing outranks one stray word.
        density = [int(((ts >= t - 10) & (ts <= t + 10)).sum()) for t in ts]
        out["swear"] = peaks(density, ts.tolist(), k)
    return out
