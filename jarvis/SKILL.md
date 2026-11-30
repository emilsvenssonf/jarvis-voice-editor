---
name: jarvis
description: Review a video edit by voice. Opens a local review page where the user watches a cut, holds a key and says what they want changed; every spoken note is transcribed on their computer and pinned to the exact timecode, then sent back so Claude can apply it and return the next version, round after round until they approve. Use whenever someone wants to give feedback, notes or edit directions on a video by talking, review a cut at timecodes, "go through the video and tell you what to change", or set up a voice-driven editing loop, whichever editor makes the video (the Everygen long-form toolkit, Everygen's cloud editor, ffmpeg, Remotion, anything that renders a file). Also use it when an edit you made needs the user's review and they would rather talk than type timestamps. Works on Windows and Mac.
---

# Jarvis

The user watches a version of their video on a local page, holds Space and says what they want ("punch in here",
"cut this line", "put the dashboard on screen for this bit"). Each note lands in a file with the frame it was said
at. You apply the notes with whatever editor made the video, render the next version, and the page loads it by
itself with your answer under each note. Repeat until they approve.

The skill is the review loop, not an editor. Any tool that can produce a video file plugs in.

## Setup

Everything is one script, `scripts/studio.py` in this skill's folder. It needs Python 3.9 or newer and nothing
else to run. Call it as `python "<this skill's folder>/scripts/studio.py" <command>` (on a Mac, `python3`).

Run it from the **project folder**: the folder the user is editing in. Edits are stored in `edits/` there, so the
skill folder itself never fills up and can be shared or updated freely. From another folder, add
`--dir <project folder>` to any command.

1. `studio.py doctor` says what is there and what is missing, in plain words. Run it first on a new computer.
2. If it reports speech-to-text or ffmpeg missing, tell the user what `studio.py setup` will download (about
   0.3 GB of packages, then a speech model of 0.5 to 1.6 GB the first time the page starts) and run it once they
   agree. It installs into its own folder in the user's cache; nothing system-wide, no admin rights. If the
   Everygen editing toolkit is already set up on the computer, the studio reuses its speech model and ffmpeg and
   there is nothing to install.
3. `studio.py start` starts the page in the background, opens it in the browser and prints its address (normally
   http://localhost:4747; the next free port if that one is taken). Running it again just reopens the page.
   `--lang` sets the language the user speaks their notes in (`en` by default, `auto` to detect).

Voice is optional: without a speech model the page still works with typed notes (N key), so never block the
review on setup.

## The loop

1. **Get a version to review.** Pick a short lowercase name for the edit (the slug). Unless the user asked for
   more, the first version is the clean cut: takes chosen, dead air out, nothing added. Notes land best on
   something stable, and the user decides what goes on top.
2. **Register it and wait.**
   ```
   studio.py add SLUG <video file or https link> --title "..." --engine <name> --fps <timeline fps>
   studio.py wait SLUG        # run this in the background
   ```
   `add` copies the file in (or makes a 720p review copy when it is large or not browser-playable; the page can
   still play the original through its quality menu). `wait` blocks until the user sends notes, prints them and
   exits, so run it as a background command: its exit is what wakes you up. Then tell the user in a line or two
   that version N is ready and where. Don't poll, and don't end the turn promising to check back; the notes
   arrive when they arrive.
3. **Read the notes.** Each has `t` (seconds), `frame` (at the fps you gave), the spoken `text`, sometimes a
   `RANGE` the user marked with I and O, and an `id`. "APPROVED" means they are happy: apply any notes that came
   with it and make the final full-quality export next to their footage.
4. **Apply, answer, repeat.** Make the changes, write `edits/SLUG/reply-vN.json` (N is the version the notes were
   given on), render, `add` the next version, start `wait` again.

```json
{"summary": "One line on what changed.",
 "notes": {"n1": {"status": "done", "reply": "what you did"},
           "n2": {"status": "question", "reply": "what you need to know"},
           "n3": {"status": "skipped", "reply": "why"}}}
```

The page shows this under the notes it answers, so write the replies for the user, in plain words.

## Reading notes well

The notes are a person talking while watching, not a spec. A few things make the difference between an edit that
feels listened to and one that feels random:

- **Times belong to the version that was reviewed.** If a change alters the length (cutting a line, tightening
  pauses), every later timecode shifts. Apply length-neutral notes first, then the length-changing ones from the
  last timecode backwards, so earlier times stay valid.
- **"Here" means the note's timecode.** With hold-to-talk the video was paused, so the frame is exact. In
  hands-free mode they reacted to something that already happened, usually 0.3 to 1 second earlier. Either way,
  anchor the change to the nearest cut or word start around that time rather than to the raw frame: edits that
  start on a cut or a word feel intended, edits that start mid-word feel like glitches.
- **A note with no length** ("zoom in here") runs to the end of the sentence or the next cut.
- **It is a transcript of speech.** Names, brands and numbers get misheard ("Jack Neal" for Jack Neel). When a
  note could mean two different things, or you'd have to invent content to do it (what are "levels two and
  three"?), do the rest, mark that one `question` and ask. Never guess on a destructive change such as removing
  content.
- **Do what the notes ask and nothing else.** Restyling or re-tightening things nobody mentioned makes the user
  re-review the whole video and stop trusting that an untouched part stayed untouched.
- **Look before you render.** Check a frame at each changed moment before making the next version; a review round
  costs the user minutes, a frame check costs you seconds.
- **Say what you could not verify.** You can check words, frames and levels; you cannot hear pacing or judge
  taste. Say so instead of implying you watched it.
- Only the user sends notes. Don't submit notes on their behalf unless they asked for a test, and say so in the
  reply if you did.

## Remembering taste

Some notes are about one moment ("move the text at 0:13"). Others are how this person likes their videos ("make
the cuts tighter, no dead space at any cut"). Save the second kind to `CLAUDE.md` in the project folder, under a
heading like `## Editing notes`, one line each in their words with the date, and follow them on every later
video. If you can't tell which kind a note is, ask once.

## Editors

Read the one you are using; skip the others.

- `references/local-toolkit.md`: the Everygen long-form editing toolkit (the `youtube-talking-head-edit` skill,
  also served by Everygen as the `long-form-video-editing` workflow). Runs on the user's computer, no credits.
  The default for horizontal talking-head videos.
- `references/everygen-cloud.md`: Everygen's cloud timeline editor through its connector. Costs credits per
  render; has traps with large uploads.
- Anything else (ffmpeg, Remotion, a manual export from Premiere): keep the cut as data you can rebuild from
  (a list of source in and out times), keep every time in output frames, render a file, `add` it.

## What the user sees

Worth knowing so you can answer questions without opening the page:

- Hold **Space** (or the big button) to talk; tap Space to play or pause. **H** turns on hands-free listening
  (headphones needed, or the video's own voice gets picked up). **N** types a note. **I** and **O** mark a range
  for the next note. Saying "scratch that" drops the last note; "send notes" sends them.
- Notes are cards with a thumbnail of their frame; clicking one replays from just before it. Version tabs let
  them look back at earlier versions with your replies.
- Standard player controls: volume, speed, quality (original, 1080p, 720p, 480p, made on request), full screen,
  loop, picture in picture, frame stepping with `,` and `.`.
- The microphone is allowed by the user in their own browser the first time they talk. You cannot grant it. If
  an embedded or in-app browser refuses the mic, have them open the same address in Chrome, Edge or Safari.

## When something is off

- `studio.py doctor` first; it names the missing piece and the fix.
- `studio.py status` shows every edit and whether notes are waiting.
- The page's log is `edits/_studio.log`.
- "Speech unavailable" on the page: voice is not set up; typed notes still work. Offer `setup`.
- The first voice note after a start can take longer while the model loads; later ones take a second or two.
- `studio.py stop` stops the page. Each project folder gets its own studio and port, so two projects can be
  reviewed side by side.
