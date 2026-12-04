# organ-recordings

Turns an organ recording into a YouTube video with the original audio copied in untouched:

- **Slideshow** (recording only): intro slide, then one slide per verse, crossfading.
- **Video** (recording + phone/camera clip): the clip blurred and darkened, auto-synced to the recording, lyrics
  burnt in; landscape 16:9 and portrait 9:16.

## Quick start

```
git clone https://github.com/Allan-Cao/organ-recordings
cd organ-recordings
uv sync
```

Run every command from the clone. Hymn folders live in `hymns/` (gitignored).

Requires Linux, [uv](https://docs.astral.sh/uv/) and ffmpeg/ffprobe with libx264 and libass (`xfade`, `gblur`, `tpad`
are built in), plus libzimg (`zscale`) for HDR clips; distro packages have them. The tool exits naming anything
missing. CI: Ubuntu 24.04 (ffmpeg 6.1).

## Workflow

1. Set up a hymn folder (asks for the title and subtitle):

   ```
   uv run hymn.py RECORDING.wav [CLIP.mp4]
   ```

   Creates `hymns/<Title>/` (in the clone, gitignored) with a copy of the audio, the clip (hardlinked, else copied) and a `slides.txt` template.
   `--title "..." --subtitle "..."` skip the questions (`--subtitle ""` for none). Originals are left in place. Audio: wav/flac/aiff/mp3/m4a/ogg/opus; video: mp4/mov/m4v.

2. Edit `slides.txt` (below), then build. The template's two `[0:00]` placeholders must be replaced with real times
   (or deleted): left as is, the build exits with "Timings ... must increase and fit in the audio".

   ```
   uv run hymn.py                  # pick from the `hymns/` folders with no .mkv yet
   uv run hymn.py "hymns/<Title>"  # build that folder (any folder path works)
   ```

   `--preview` needs a video in the folder (slideshows exit with a message).

## slides.txt

```
title: The Sands of Time Are Sinking
subtitle: Anne R. Cousin, 1857
theme: hymnal

[0:14]
The sands of time are sinking;
the dawn of heaven breaks;

[0:58] refrain
O Christ, He is the fountain,
the deep sweet well of love!
```

- `[m:ss]` starts a slide at that time **in the recording** (not the video). The intro shows from 0:00 to the
  first marker.
- A marker with no text shows the intro again (e.g. postlude). No markers at all: intro only.
- Line breaks are kept as typed; slideshow text shrinks to fit.
- Refrains: text that occurs more than once is a refrain. Writing `refrain` after any marker (`[0:58] refrain`)
  switches to manual: only marked slides are refrains.
- Video lyrics: verses over 4 lines are split into balanced pages (8 → 4+4, 10 → 4+3+3), timed by line count.
  For exact page timing, add a `[m:ss]` marker mid-verse where the next page should start.
- Slideshow: a jpg/png/webp in the folder becomes the intro background.

## Themes

Set with `theme:` (default `hymnal`).

| theme | background | text | accent | font | use |
| --- | --- | --- | --- | --- | --- |
| `hymnal` | `#EEE7D8` | `#1F1B16` | `#9A2B22` | Libre Caslon Text | Christmas pieces |
| `night` | `#1E2A33` | `#EEE9DF` | `#D9C9A8` | IM Fell English | Advent, or anything wanting a dark look |
| `frost` | `#E7EBED` | `#1B2127` | `#2F4A63` | Crimson Pro | cool light alternative |

- Video mode uses the theme's font with light-on-dark colours, whatever the theme.
- Refrains render in the accent colour, italic. A refrain right after a verse joins that verse's page (from the
  verse's marker) when it fits (video: 4 lines total); otherwise it gets its own page at its marker.
- Corner labels: `VERSE n` / `REFRAIN`.
- Transitions (slide crossfades, lyric fades) take 0.5 s and finish at each marker.
- Fonts are vendored in `fonts/` (SIL OFL, see `licenses/fonts/`).

## Video options

Optional `slides.txt` header keys (listed, commented out, in the template):

| key | default | |
| --- | --- | --- |
| `blur` | `14` | gaussian sigma at 1080p; 0 = sharp |
| `dim` | `0.2` | darken by this fraction (0-1) |
| `crop` | whole frame | `x,y,w,h` in displayed (rotated) pixels for landscape; trimmed to 16:9 around its centre |
| `crop_portrait` | whole frame | same for portrait (9:16) |
| `offset` | auto-sync | video time (s) at which the recording starts; skips auto-sync |
| `drift` | `0` | with `offset`: camera clock speed relative to recorder, ppm |
| `style` | `band` | `band` (text on a translucent dark box) or `shadow` (text with outline and shadow) |

- Crops must be at least 64 px each side. Without a crop, a source of matching shape fills the frame; otherwise
  it is centred over a blurred, darker copy of itself.
- If auto-sync fails it says so: set `offset:` by hand (a clap at the start helps both). HDR is tone-mapped to SDR.
- To pick crop boxes, grab a still and measure it: `ffmpeg -ss 30 -i clip.mp4 -frames:v 1 still.png`
  (e.g. 4K: `crop: 960,540,1920,1080`, `crop_portrait: 1312,0,1216,2160`).
- Rendering runs ~1.5-1.8x realtime per orientation at 1080p, ~4x slower at 4K (machine-dependent): check with `--preview` first.

## CLI flags

For building a folder in video mode:

| flag | |
| --- | --- |
| `--preview START[+LEN]` | render LEN s (default 15) from START (s or m:ss), e.g. `--preview 1:00+15` |
| `--height N` | short side in px, even, ≥ 240 (default 1080; 2160 = 4K) |
| `--no-portrait` | landscape only |

## Outputs

In the hymn folder:

| file | |
| --- | --- |
| `<Title>.mkv` | slideshow or landscape video; MKV because the audio is copied bit-exact (`-c:a copy`) |
| `<Title> (portrait).mkv` | video mode only |
| `preview.mkv`, `preview (portrait).mkv` | from `--preview`; don't count as built |
| `youtube.txt` | suggested title (first line) and description |
| `slides/`, `subtitles/` | rendered slide PNGs / ASS lyrics |

To rebuild, delete the `.mkv` or name the folder.

## Development

```
uv run ruff format && uv run ruff check && uv run pytest
uv run sync.py VIDEO AUDIO    # print offset, drift, confidence
```

Tests that need ffmpeg filters or encoders skip when they are missing.

## License

Code: MIT ([LICENSE](LICENSE)). Fonts: SIL OFL 1.1 (Google Fonts), copyrights in `licenses/fonts/`.
