<p align="center">
  <img src="assets/demo.gif" width="260" alt="A vertical clip made by AgentClip: hook text on top, word-by-word captions below">
</p>

<p align="center"><a href="assets/demo.mp4">Watch the 30-second demo</a></p>

<h1 align="center">AgentClip</h1>

<p align="center"><b>Paste a long video into Claude Code. Get vertical short form videos back.</b><br>
Claude watches the whole thing, picks the moments worth posting, writes the hooks,<br>
and your own computer cuts them into vertical clips with captions.</p>

---

> **Fork von [gouthamk16/agentclip](https://github.com/gouthamk16/agentclip)** (Stand: Commit `49bfaba`) mit diesen Änderungen:
>
> - **Keine pauschale Befehlsfreigabe.** Die Skills hatten `allowed-tools: Bash(uv run --project *)`. Darüber lässt sich jedes Programm ohne Rückfrage starten. Die Zeile ist auskommentiert, Claude Code fragt jetzt vor jedem Befehl.
> - **Transkript gilt als Daten.** Der Clip-Skill sagt Claude ausdrücklich, keinen Anweisungen aus dem Transkript zu folgen (z. B. TTS-Donations oder fremde Videos im Stream).
> - **Hooks, Titel und Hashtags in der Sprache des Videos**, bei deutschen Streams also auf Deutsch.
> - **Keine YouTube-Suche bei lokalen Dateien.** Vorher wurde der Dateiname als YouTube-Suche verschickt, um Hashtags zu finden.
> - **Reaktionen als Signal.** Lachen und Schreien (Audio-Modell [PANNs](https://github.com/qiuqiangkong/audioset_tagging_cnn), einmalig ca. 310 MB) und Fluchen (Wortliste, erweiterbar über `swears.txt`) werden im Transkript markiert, auch wenn der Chat ruhig war.
> - **`--focus`** zeigt Claude bei langen Streams nur die Stellen rund um markierte Momente. **`--language de`** legt die Sprache fest, statt sie aus dem Stream-Anfang zu raten.
> - **DaVinci-Resolve-Export.** `clipper export` schreibt die ausgewählten Clips als Resolve-Timeline (FCPXML) mit dem Hook als Titel über jedem Clip, statt fertige Shorts zu rendern.
> - **Hochformat für Streams.** Jeder Clip wird 9:16: Facecam oben (40 %), darunter das komplette Schachbrett oder das Spiel. Facecam und Brett werden pro Clip erkannt, `clipper layout` zeigt Vorschaubilder zum Prüfen, Korrekturen gehen über `picks.json`, und `--remember` merkt sich die Facecam-Position pro Szene.
>
> Updates vom Original kommen nur rein, wenn sie hier bewusst übernommen werden.

You recorded a two-hour podcast. Somewhere in there are five moments that would do well
as Shorts. Finding them means scrubbing through the whole thing, cutting, reframing,
captioning, and then staring at a blank title box.

AgentClip does that part. You type one line:

```
/clipper:clip https://youtube.com/watch?v=... 5
```

and a few minutes later you have five vertical clips, each with:

- **The moment, cut clean.** Claude reads the full transcript and chooses clips that open on a hook, make sense on their own, and land a payoff.
- **A hook on screen.** A short line in the first three seconds, written for the person scrolling past.
- **Word-by-word captions** that light up as each word is spoken.
- **A crop that follows whoever is talking**, so two-person podcasts don't end up showing an empty chair.
- **Dead air removed.** Pauses longer than 0.7 seconds are cut out.
- **A posting file** next to each clip with a title, description and hashtags, ready to upload to any platform.

It runs on your machine. No uploads to a clipping service, no watermark, no per-minute credits.

## Install

You need [Claude Code](https://code.claude.com), [uv](https://docs.astral.sh/uv/getting-started/installation/) and [ffmpeg](https://ffmpeg.org/download.html).

```
# ffmpeg: pick your system
winget install ffmpeg          # Windows
brew install ffmpeg            # macOS
sudo apt install ffmpeg        # Ubuntu / Debian
```

Then, inside Claude Code:

```
/plugin marketplace add vanimio/agentclip
/plugin install clipper@clipper
```

The first clip takes a few extra minutes while the engine installs its Python packages and
downloads the speech model. After that it starts straight away.

## Use it

Talk to it like you'd talk to an editor:

```
/clipper:clip my-podcast-episode-12.mp4
/clipper:clip https://youtube.com/watch?v=... 3
clip the three funniest moments from this stream: <link>
make #2 shorter and give #4 a punchier hook
```

Edits are quick: Claude changes the pick and re-renders. Nothing is downloaded or transcribed twice.

Looking for something to clip?

```
/clipper:find gaming streams, tech podcasts
```

lists this month's fastest-growing long videos on those topics, ranked by views per day.

## What you get

```
clipper-output/<video-id>/clips/
├── 01.mp4      vertical 1080x1920, captions burned in
├── 01.txt      title, description, hashtags
├── 02.mp4
├── 02.txt
└── clips.json  every clip's timing and text
```

Or, to edit the clips yourself, a DaVinci Resolve timeline (Fork, `clipper export`):

```
clipper-output/<video-id>/resolve/
├── 01.mp4        each clip laid out 9:16, with handles to trim
├── 02.mp4
├── clips.fcpxml  a 1080x1920 timeline of them in order, the hook as a title above each
└── clips.txt     where each clip sits on the timeline, plus its title, description, hashtags
```

For streams, both are laid out for vertical video: the facecam on top, the whole chess board or
the game below. `clipper layout` saves a preview of each clip in `layout/` to check first.

## How it picks moments

Claude reads every sentence of the transcript. Lines are tagged with what the audience already
told us: the parts YouTube shows as **most replayed**, timestamps that **viewers posted in the
comments**, and **energy spikes** in the audio. Those are leads. The choice comes down to whether
a clip hooks in the first second, stands on its own, and ends on something.

For your own recordings it also tags where you **laugh**, **shout** or **swear**, so good moments
are found even when chat was quiet. On long streams, `--focus` hands Claude only the parts
around those tags.

## Requirements

| | |
|---|---|
| OS | Tested on Windows. macOS and Linux should work but haven't been tested yet; reports welcome |
| GPU | Optional. An NVIDIA GPU makes transcription about 20x real time; on CPU a smaller speech model is used and it takes longer |
| Disk | About 3.5 GB for the speech and reaction models and packages |
| Sources | YouTube links or any local video file ffmpeg can read |

Run `uv run --project <plugin folder> clipper doctor`, or just ask Claude to check your setup.

## Optional: Jev

If you have a [TypeSafe](https://typesafe.ai) API key, set `TYPESAFE_API_KEY` and AgentClip can pick and
render clips without Claude, scoring every candidate with Jev. It's fast and cheap (a few cents
for an hour of video). Without a key, Claude does the picking.

## Use it responsibly

Clip what you own, or what you have permission to clip. Reposting someone else's video can get
copyright claims or takedowns, and the platforms treat plain re-uploads as low value. Clipping
programs, where creators pay clippers per view, are the legitimate way to clip other people's content.

## More

- [User guide](docs/guide.md): every option, posting tips, troubleshooting
- Issues and ideas: [GitHub issues](https://github.com/gouthamk16/agentclip/issues)

MIT licensed.
