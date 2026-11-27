# organ-recordings

Turns an organ recording into a YouTube-ready video, with the original audio copied in untouched:

- **Slideshow** (recording only): an intro slide, then one slide per verse.
- **Video** (recording + a phone/camera clip of the same performance): the clip, blurred so nobody is
  recognisable and slightly darkened, synced automatically to the recording, which replaces its sound, with the
  lyrics on top. Built in landscape 16:9 for YouTube and portrait 9:16 for Shorts/Reels.

Needs [uv](https://docs.astral.sh/uv/) and ffmpeg (`sudo apt install ffmpeg`).

## Workflow

1. **Start a hymn** from the audio exported from Audacity, plus the video if you have one:

   ```
   uv run hymn.py ~/recordings/sands-of-time.wav [~/recordings/sands-of-time.mp4]
   ```

   It asks for the hymn name, the subtitle (author / composer) and a background colour, then creates
   a folder named after the hymn containing a copy of the audio, the video (hardlinked, so a multi-GB clip
   takes no extra space; copied if that's not possible) and a `slides.txt`. Your originals aren't moved.

2. **Edit `slides.txt`**: paste the verses and set each `[m:ss]` marker to when that slide should appear.

   ```
   title: The Sands of Time Are Sinking
   subtitle: Anne R. Cousin, 1857
   color: green

   [0:14]
   The sands of time are sinking;
   the dawn of heaven breaks;

   [0:58]
   O Christ, He is the fountain,
   the deep sweet well of love!
   ```

   - Times are in the recording (the `.wav`), not the video.
   - The intro slide shows from 0:00 until the first marker.
   - A marker with nothing under it shows the intro slide again (e.g. for a postlude).
   - Organ piece with no verses: delete all the markers and the video is just the intro slide.
   - Line breaks on the slide are exactly the line breaks you type; text shrinks to fit.
   - Video lyrics: a verse longer than 4 lines is split automatically into pages of at most 4 lines
     (8 -> 4+4, 10 -> 4+3+3), and its time is divided between them by line count. For exact page
     timing, add your own `[m:ss]` marker in the middle of the verse where the next page should start.
   - Slideshow only: drop a photo (jpg/png) into the hymn folder to use it as the intro background; otherwise
     the intro uses the hymn's colour. `color` is one of the names in `COLORS` at the top of `hymn.py`, or any
     `#hex` value.

3. **Generate the video**:

   ```
   uv run hymn.py                                     # pick from the folders that have no video yet
   uv run hymn.py "The Sands of Time Are Sinking"     # or build that folder (any path, from any directory)
   ```

   It writes `<hymn>/<hymn>.mkv` plus `<hymn>/youtube.txt` (suggested title on the first line, then the
   description); with a video also `<hymn>/<hymn> (portrait).mkv`. To rebuild, delete the `.mkv` (or name the
   folder as above). The rendered slides are kept in `<hymn>/slides/`, the lyrics in `<hymn>/subtitles/`.

## Video options

A folder with a video (`.mp4`, `.mov` or `.m4v`; exactly one, plus exactly one audio file) builds a video
instead of a slideshow. Flags when building:

| flag | |
| --- | --- |
| `--preview START[+LEN]` | render only LEN seconds (default 15) from START (seconds or m:ss) to `preview.mkv` and `preview (portrait).mkv`, e.g. `--preview 1:00+15`. Quick check of sync, framing and lyrics; previews don't count as built |
| `--no-portrait` | landscape only |
| `--height N` | resolution as the short side: 1080 (default) = 1920x1080 / 1080x1920, 2160 = 4K |

Optional `slides.txt` header lines (the template lists them commented out):

| key | |
| --- | --- |
| `blur: 14` | blur strength (gaussian sigma at 1080p); 0 = sharp |
| `dim: 0.2` | darken the picture by this fraction (0-1) so the lyrics stand out |
| `crop: x,y,w,h` | the part of the video shown in the landscape version, in pixels as the video plays (after rotation) |
| `crop_portrait: x,y,w,h` | the same for the portrait version |
| `offset: 2.5` | sync by hand: the time in the video (seconds) at which the recording starts; skips auto-sync |
| `drift: 0` | with `offset`: how much faster the camera's clock runs than the recorder's, in ppm |
| `style: band` | lyrics look: `band` (white text on a translucent dark box; the default) or `shadow` (white text with a soft outline and shadow) |

Without a crop the whole video is used: if its shape matches the output it fills the frame (trimmed slightly),
otherwise it's centred over a blurred, darker copy of itself (e.g. a vertical phone clip in the landscape version).
A crop whose shape doesn't match the output is trimmed to it around its centre.

Rendering takes about 1.5-1.8x realtime at 1080p on this machine (a 3-minute hymn: ~2 minutes per orientation);
4K is roughly 4x slower, so check with `--preview` first.

### Recording tips

- Start both the recorder and the camera before you play, and stop both after. A clap at the start helps the
  automatic sync; if it still fails, it tells you so: find the clap in the video and set `offset:`.
- HDR video (iPhone HLG / Dolby Vision, Android HDR10) is detected and tone-mapped to normal (SDR) video
  automatically, at little extra render time. Turning HDR off in the phone's camera settings is still simpler and
  gives the most faithful colours (iPhone: Settings > Camera > Record Video > HDR Video; Android: the HDR / 10-bit
  toggle in the camera's video settings).
- For 4K wide shots, pick the crop boxes from a still frame. Extract one at 30 s and open it in an image
  editor that shows pixel coordinates (e.g. GIMP):

  ```
  ffmpeg -ss 30 -i "Hymn/clip.mp4" -frames:v 1 still.png
  ```

  A landscape box should be 16:9 (e.g. `crop: 960,540,1920,1080`), a portrait one 9:16
  (e.g. `crop_portrait: 1312,0,1216,2160`). Crops must be at least 64 pixels on each side.

## Audio quality

The audio stream is copied into the video bit-for-bit (`-c:a copy`), which is why the output is
`.mkv`: it can hold WAV/FLAC audio as-is. YouTube accepts `.mkv` uploads directly.

## Development

```
uv run ruff format && uv run ruff check && uv run pytest
```

`sync.py` also runs on its own: `uv run sync.py VIDEO AUDIO` prints the offset, drift and confidence.
