# Reviewing edits made with the Everygen long-form toolkit

The toolkit is the `youtube-talking-head-edit` skill, which Everygen's connector also serves as the workflow
`long-form-video-editing` (`get_workflow` phase `start` for the steps, phase `toolkit` for the download). It edits
on the user's computer: nothing is uploaded and no credits are used unless you generate music or sound. Follow
that skill for how to cut, design and render; this page only covers how it meets the review loop.

## How the two fit

- The toolkit keeps every time as an **output frame** of the final video. A note's `frame` is the same number,
  as long as you pass the footage's frame rate to `studio.py add --fps`. `timeline.txt` in the job folder lists
  every word with its output frame, so a note at frame 805 is one lookup away from the word it was said on.
- **First version, clean cut only** unless the user asked for the full edit: `ed cut`, then a mix with no music
  or effects and a plan with no visuals or camera moves.
  ```json
  mix.json   {"music": [], "sfx": [], "clips_db": 0}
  plan.json  {"visuals": [], "camera": [], "audio": "mix.wav"}
  ```
  `ed mix`, `ed compose plan.json --out "<next to the footage>/<name>.mp4"`, then `studio.py add SLUG <that file>
  --engine local --fps <footage fps>`.
- The compose output is full quality, so the page's quality menu can play the original; `add` makes the lighter
  review copy by itself.
- A note that changes the cut (remove a word, tighten, swap a take) means `takes.json`, `ed cut` again, and then
  every visual after that point moves: re-time them from the new `timeline.txt` before rendering.
- Visual notes become graphics pages (`ed snap` to check a frame, `ed render`, then compose). One shared script
  with one small HTML page per visual keeps a consistent look and makes retiming a one-line change per page.

## Tight cuts

When the user asks for tighter cuts or no dead space: give no line `room`, and build the cut with this skill's
`scripts/tightcut.py` instead of `ed cut`. It is the same cut with about 0.03 s left after each line's last
sound instead of 0.1 s. Afterwards every line in `cut_report.txt` should still read OK.

Never put a `drop` span at the very end of a take to trim its tail: `ed cut` hangs on it (seen with 0.1.4).

## Traps seen on Windows (toolkit 0.1.3 and 0.1.4)

- Set `PYTHONUTF8=1` before every toolkit command, or `ed cut` crashes writing `timeline.txt`.
- With an NVIDIA card but no CUDA libraries installed, speech-to-text fails on a missing `cublas64_12.dll`, and
  0.1.4's `setup.ps1` fails at its last step for the same reason. Set `CUDA_VISIBLE_DEVICES=-1` so it uses the
  CPU, and finish setup by running `ed.py warmup` with that variable set.
- Run the toolkit as `<cache>/everygen-edit/venv/Scripts/python.exe tools/ed.py <command>`; the `tools/ed` bash
  wrapper looks for a Mac or Linux layout.

On a Mac none of these apply as far as known; the Mac path of the toolkit has not been exercised with this skill.

## Sound

Reuse songs and effects the user already has before generating new ones; generation is what costs credits. The
review rounds themselves cost nothing with this editor.
