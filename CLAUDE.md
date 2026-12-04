# organ-recordings

Turns organ recordings (recorder WAV) into YouTube videos: a slideshow, or, when the hymn folder also has a
phone/camera clip, the clip blurred and darkened for privacy, synced to the WAV, framed to landscape 16:9 and
portrait 9:16, with the lyrics burnt in. User-facing docs: README.md.

## Modules

- `hymn.py`: CLI and orchestration. `create()` sets up `hymns/<Title>/` (`HYMNS`, next to hymn.py, gitignored, not the cwd; the picker lists it; a folder path argument works anywhere) (copies the audio, hardlinks the video, writes
  the `slides.txt` template); `parse()` reads slides.txt (utf-8, BOM ok; exits without `title:`; header `key: value` lines + `[m:ss]` verse markers, a
  marker optionally followed by `refrain`; any other word exits) -> (meta, slides, refrains or None);
  `theme_name()` validates `theme:` (default hymnal); `video_options()` validates
  the video header keys (blur, dim, crop, crop_portrait, offset, drift, style); `generate()` builds the slideshow
  (`slideshow()`: PIL slides, ffmpeg `xfade` crossfades) or the video (`make_video()`), then `youtube.txt`.
- `constants.py`: `SIZE` (slideshow frame), `FPS`, `FADE`, `MIN_CROP`, shared so hymn.py, lyrics.py and video.py don't
  import each other circularly.
- `themes.py`: `THEMES` (hymnal / night / frost: flat background, lyrics, accent, label colours, font family, lyrics
  size at 1080p), size ratios (title 1.7x, subtitle 0.8x, line pitch 1.45 em, label 26 px), `labels()` (per slide:
  `VERSE n` / `REFRAIN` / None; refrains are the `refrain`-marked slides if any marker says so, else slides whose
  text occurs more than once; verse numbers skip refrains) and `pages()` (a refrain right after a verse joins its
  page, one line below, keeping the verse's label, if the renderer's `fits` allows; else it is its own page).
  `ass_scale()` reads OS/2 win metrics: libass sizes fonts by usWinAscent + usWinDescent, PIL by em.
- `fonts/`: the vendored OFL fonts (licences in `licenses/fonts/`, kept out of `fonts/` since libass tries to load every file there), static Regular + Italic. Libre Caslon Text and
  Crimson Pro are variable upstream (google/fonts), instanced once at wght 400 with fontTools (not a dependency).
  PIL loads them by path; libass via `fontsdir=` on the `ass` filter, matched by family name (`Theme.family`, e.g.
  "IM FELL English"). Only font files may sit directly in `fonts/` (libass tries to load every file there).
- `sync.py`: `find_sync(video, audio) -> SyncResult(offset, drift, confidence)` by cross-correlating onset
  envelopes. Below `MIN_CONFIDENCE` the result is treated as failed.
- `lyrics.py`: `write_ass(path, meta, verses, duration, size, style, theme, labels)` writes the title card + verses
  as ASS subtitles, in the theme's font and size ratios but always `VIDEO_COLORS` (the night theme's light-on-dark
  colours); refrains accent italic; the corner label is one event per run of pages with the same label (bottom right;
  top left in portrait, clear of the Shorts UI). A refrain joins its verse's page only if both total <= `MAX_LINES`
  source lines. Sizes are em internally, converted to ASS `\fs` with `ass_scale()`. `style` is "band" (default) or "shadow" (`LOOKS`); hymn.py passes it only when slides.txt sets `style:`,
  so lyrics.py's default applies otherwise. Band: back-to-back pages get abutting box events (overlapping
  half-faded boxes would dip in opacity), so the box stays steady and is resized at the cut while the text is out.
  Verses longer than `MAX_LINES` (4) are split into balanced pages with the verse's time divided by line count;
  users add mid-verse `[m:ss]` markers for exact page timing.
- `video.py`: `framing()` decides what part of the source fills the frame; `build_command()` / `render()` run
  ffmpeg (blur, frame, dim, burn in ASS, copy audio). `probe_color()` reads the stream's color_transfer /
  primaries / space / pix_fmt; for HDR (`arib-std-b67` = HLG, `smpte2084` = PQ) `to_sdr()` tone-maps on the CPU
  (`setparams` with the source tags, then zscale to linear, hable `tonemap`, zscale to BT.709). It runs right after
  the first downscale to the ~540p working size in `picture()`, not on the full source: at 4K that is ~16x cheaper
  (+0.07 s per second of 4K video instead of +1.85 s) and the picture is blurred anyway. Outputs are always tagged
  BT.709 via a `setparams` in the graph (ffmpeg 8 writes the frames' tags over `-color_*` flags, kept as well). Like
  `source_size`, `color` is injected into `build_command()` by `make_video()`, probed when omitted.

## Conventions

- Sync: `video_time = offset + audio_time * (1 + drift)`; offset > 0 means the camera started first. `drift` is
  a fraction internally, ppm in slides.txt and printed output.
- The audio timeline is master: slides.txt times, the ASS file and the output are all in recorder time. The video
  is retimed (setpts) to fit; its first/last frame is held where it doesn't cover the audio.
- Audio is `-c:a copy` from the WAV: bit-exact, which is why outputs are MKV. Never re-encode it.
- The ASS `size` must equal the output frame: `video.output_size(orientation, height)`.
- Framing modes: `crop` (user box from the header, trimmed to the output aspect), `cover` (source aspect within 3%
  of the output: fill), `fill` (otherwise: whole source centred over a blurred darker copy).
- `--height` is the short side; portrait height is derived (`hymn.frame_height`).
- Both orientations are built by default (`--no-portrait` = landscape only).
- Transitions finish at the marker: the new slide/page is fully in at its `[m:ss]` time. Slideshow crossfades
  (`FADE` 0.5 s) run from marker - fade to marker, the fade at most half the outgoing slide's span (so it never
  starts before the previous change finished, or before 0). Each distinct page is one looped image input, `-t` its
  span plus the fade into it; `xfade` offsets are marker - fade; the output is `-t` the audio duration. Identical
  consecutive pages are merged (no fade), and repeated pages share one PNG. ASS (lyrics.py, same `FADE`, at most a
  third of the page): at a joined boundary the old text fades out, then the new in, half a fade each, cutting over
  (band resized) at marker - fade/2; a page after a gap fades in over the fade before its marker (not before 0 or
  the previous page's end). The first fade-in at 0 and the final fade-out are unchanged.
- Preview: `--preview START[+LEN]` renders that audio section to `preview.mkv` / `preview (portrait).mkv` with
  the full-length ASS. Exactly those two names (`PREVIEWS`) don't count as built: `main()` lists a folder as
  pending until it has another `*.mkv`. Inputs are `.mp4/.mov/.m4v` only, never `.mkv`.
- A section the video doesn't overlap at all would give ffmpeg no frames; `hymn.coverage()` guards against it,
  using the video stream's duration (`probe_duration(video, "v:0")`, falling back to the container's).
- ffmpeg features: `main()` calls `require_ffmpeg()` before a build (ass, xfade, gblur, tpad, libx264; `make_video()` adds
  zscale, tonemap for HDR), exits listing what is missing; `ffmpeg_features()` probes `-filters`/`-encoders` once.
- Crops: at least `MIN_CROP` (64) px each side, checked in `hymn.box()` and, after trimming to the output aspect,
  in `video.framing()`.
- Errors: a failed ffprobe/ffmpeg (corrupt/unreadable file; the probes also raise `CalledProcessError` when a
  stream or duration is missing) is caught once in `hymn.main()` around `generate()` and reported by `failed()`,
  naming the input files. Don't add try/except around individual probes.

## Commands

```
uv run ruff format && uv run ruff check && uv run pytest
```

Run the CLI from anywhere: `uv run --project /home/allan/Desktop/organ-recordings /home/allan/Desktop/organ-recordings/hymn.py "<folder>" --preview 60+15`.

## Media and scratch files

- Real test media is in the repo root (gitignored): `harktheheraldCCA.mp4` + `harktheheraldCCA.wav` (vertical
  phone clip + recorder, 167 s) and other WAVs; the user's hymn folders are in `hymns/`. Never modify, move or
  delete user media; build test folders elsewhere by hardlinking/copying.
- Scratch outputs (test renders, frames) go outside the repo, e.g. the session scratchpad.

## Working with this user

Delegate heavy work (implementation, renders, end-to-end checks) to subagents; keep the main session for planning
and review.
