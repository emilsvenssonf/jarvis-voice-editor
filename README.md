# Jarvis Voice Editing

A free skill for Claude that lets you direct a video edit by talking.

Watch your video on a local page, hold **Space**, and say what you want changed ("punch in here", "cut this line").
Each note is turned into text on your own computer, pinned to the exact frame, and sent to Claude. Claude makes the
changes and the next version loads by itself. Repeat until you approve.

It works with whatever makes your video: ffmpeg, Remotion, Everygen, or any editor that can export a file.

## What you need

- **Claude Code** on your own computer: the Code tab of the Claude desktop app, or `claude` in a terminal. The skill
  opens a page on your computer, so it does not work in a normal claude.ai web chat.
- **Python 3.9 or newer** (3.12 is a good choice).
- **Chrome, Edge or Safari**, and a microphone.
- About 2 GB of free space for voice notes. Typed notes need no extra downloads beyond ffmpeg.

## Install on Windows

**1. Check Python.** Open PowerShell and run:

```powershell
python --version
```

If that shows an error or opens the Microsoft Store, install Python, then close and reopen PowerShell:

```powershell
winget install -e --id Python.Python.3.12
```

**2. Install the skill.** Paste all of this into PowerShell:

```powershell
$zip = "$env:TEMP\jarvis-voice-editor.zip"
$out = "$env:TEMP\jarvis-voice-editor"
Invoke-WebRequest -UseBasicParsing https://github.com/emilsvenssonf/jarvis-voice-editor/archive/refs/heads/main.zip -OutFile $zip
Expand-Archive $zip $out -Force
New-Item -ItemType Directory -Force "$HOME\.claude\skills" | Out-Null
Copy-Item "$out\jarvis-voice-editor-main\jarvis" "$HOME\.claude\skills" -Recurse -Force
```

**3. Check it.**

```powershell
python "$HOME\.claude\skills\jarvis\scripts\studio.py" doctor
```

**4. If doctor says speech or ffmpeg is missing:**

```powershell
python "$HOME\.claude\skills\jarvis\scripts\studio.py" setup
```

## Install on Mac

**1. Check Python.** Open Terminal and run:

```bash
python3 --version
```

If it is missing or older than 3.9, install it from [python.org](https://www.python.org/downloads/), then close and
reopen Terminal.

**2. Install the skill.** Paste both lines into Terminal:

```bash
mkdir -p ~/.claude/skills
curl -fL https://github.com/emilsvenssonf/jarvis-voice-editor/archive/refs/heads/main.tar.gz | tar -xz -C ~/.claude/skills --strip-components=1 jarvis-voice-editor-main/jarvis
```

**3. Check it.**

```bash
python3 ~/.claude/skills/jarvis/scripts/studio.py doctor
```

**4. If doctor says speech or ffmpeg is missing:**

```bash
python3 ~/.claude/skills/jarvis/scripts/studio.py setup
```

## What setup downloads

`setup` installs about 0.3 GB of pinned packages into a folder of its own. It needs no admin rights and changes nothing
system-wide. The speech model (0.5 to 1.6 GB) downloads the first time the page starts, so the first start is slow.

Voice is optional. Without it you can still type notes with the **N** key, as long as ffmpeg is installed.

## Use it

1. Start a **new** Claude Code session in the folder you are editing in.
2. Say something like: `Use jarvis to review my video intro.mp4`
3. The page opens in your browser. Allow the microphone the first time.
4. Talk through the video, then press **Send notes to Claude**.

| Key | What it does |
|---|---|
| Hold Space | Talk |
| Tap Space | Play or pause |
| N | Type a note |
| I and O | Mark a range for the next note |
| H | Hands-free listening (wear headphones) |
| , and . | Step one frame |

Saying "scratch that" drops the last note, and "send notes" sends them.

## Privacy and safety

- Your voice is turned into text on your computer. The audio is not uploaded and is not saved.
- The text of your notes goes to Claude, like any message you send it.
- The page only listens on your own computer (`127.0.0.1`) and refuses requests from other sites.
- Your video stays on your computer unless you choose a cloud editor, which needs the footage uploaded.
- The code is short and readable. Look through [`jarvis/`](jarvis) before installing, as with any skill.

## If something goes wrong

| Problem | Fix |
|---|---|
| Claude does not know the skill | Start a new session. Check that `SKILL.md` is in `.claude/skills/jarvis` in your home folder |
| "Speech off" on the page | Run `doctor`, then `setup` |
| The microphone is blocked | Open the same address in Chrome, Edge or Safari and allow the mic. On Mac, also check System Settings > Privacy & Security > Microphone |
| The page does not open | Open the address `start` printed, normally http://localhost:4747 |
| The first voice note is slow | The speech model is still loading. Later notes take a second or two |

Tested on Windows 11. If something does not work on your Mac,
[open an issue](https://github.com/emilsvenssonf/jarvis-voice-editor/issues) with what `doctor` printed.

## Update or remove

**Update:** run the install step again.

**Remove:** delete these folders.

| | Windows | Mac |
|---|---|---|
| Skill | `%USERPROFILE%\.claude\skills\jarvis` | `~/.claude/skills/jarvis` |
| Packages | `%LOCALAPPDATA%\voice-review` | `~/Library/Caches/voice-review` |
| Speech models (shared with other AI tools) | `%USERPROFILE%\.cache\huggingface` | `~/.cache/huggingface` |

[`jarvis.skill`](jarvis.skill) is the same `jarvis` folder as a single zip file.

## License

[MIT](LICENSE)
