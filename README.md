# organ-recordings

Turns an organ recording into a YouTube-ready video: an intro slide, one slide per verse, and the
original audio copied in untouched. Everything lives in `hymn.py`.

Needs [uv](https://docs.astral.sh/uv/) and ffmpeg (`sudo apt install ffmpeg`).

## Workflow

1. **Start a hymn** from the audio exported from Audacity:

   ```
   uv run hymn.py ~/recordings/sands-of-time.wav
   ```

   It asks for the hymn name, the subtitle (author / composer) and a background colour, then creates
   a folder named after the hymn containing a copy of the audio and a `slides.txt`.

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

   - The intro slide shows from 0:00 until the first marker.
   - A marker with nothing under it shows the intro slide again (e.g. for a postlude).
   - Organ piece with no verses: delete all the markers and the video is just the intro slide.
   - Line breaks on the slide are exactly the line breaks you type; text shrinks to fit.
   - Drop a photo (jpg/png) into the hymn folder to use it as the intro background; otherwise the
     intro uses the hymn's colour.
   - `color` is one of the names in `COLORS` at the top of `hymn.py`, or any `#hex` value.

3. **Generate the video**:

   ```
   uv run hymn.py
   ```

   It lists the hymn folders that have no video yet, asks which to build, and writes
   `<hymn>/<hymn>.mkv` plus `<hymn>/youtube.txt` (suggested title on the first line, then the
   description). To rebuild, delete the `.mkv` and run it again. The rendered slides are kept in
   `<hymn>/slides/` if you want to look at them.

## Audio quality

The audio stream is copied into the video bit-for-bit (`-c:a copy`), which is why the output is
`.mkv`: it can hold WAV/FLAC audio as-is. YouTube accepts `.mkv` uploads directly.

## Development

```
uv run ruff format && uv run ruff check
```
