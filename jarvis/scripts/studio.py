#!/usr/bin/env python3
"""Voice review studio: watch a cut, talk, and every spoken note is saved with the timecode it was said at.

Run every command from the project folder (the one that holds, or will hold, `edits/`), or pass --dir.

  start [--lang en] [--port 4747]   start the review page in the background and open it in the browser
  stop                              stop it
  doctor                            say what is installed and what is missing
  setup                             install speech-to-text (only when doctor says it is missing)
  add SLUG VIDEO [--title T] [--engine E] [--project ID] [--revision N] [--fps F]
                                    register the next version of an edit (a file path or an https link)
  wait SLUG                         block until notes are sent, then print them
  status [SLUG]                     show edits and where each stands
  serve                             run the page in the foreground (what start launches)
  prep FILE, put-parts FILE JSON    helpers for uploading big files to a cloud editor

Needs Python 3.9+ and nothing else to run. Voice notes need a speech model (see doctor); typed notes always work.
"""
import argparse
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

HERE = Path(__file__).resolve().parent                                   # the skill's scripts folder
ROOT = Path(os.environ.get("VOICE_REVIEW_DIR") or os.getcwd()).resolve()  # the project folder
EDITS = ROOT / "edits"
WIN, MAC = sys.platform == "win32", sys.platform == "darwin"
APPLE_SILICON = MAC and platform.machine() == "arm64"


def set_root(path):
    global ROOT, EDITS
    ROOT = Path(path).expanduser().resolve()
    EDITS = ROOT / "edits"


def cache_dir():
    if WIN:
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    if MAC:
        return Path.home() / "Library" / "Caches"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")


def venv_python(base):
    return Path(base) / "venv" / ("Scripts/python.exe" if WIN else "bin/python")


OWN_ENV = cache_dir() / "voice-review"
# Interpreters that may already have speech-to-text: this one, the studio's own, the Everygen editing toolkit's.
PYTHONS = [Path(sys.executable), venv_python(OWN_ENV), venv_python(cache_dir() / "everygen-edit")]


def has_speech(py):
    code = ("import importlib.util as u,sys;"
            "sys.exit(0 if (u.find_spec('faster_whisper') or u.find_spec('mlx_whisper')) else 1)")
    try:
        return Path(py).is_file() and subprocess.run([str(py), "-c", code], capture_output=True, timeout=60).returncode == 0
    except Exception:  # noqa: BLE001
        return False


def speech_python():
    return next((p for p in PYTHONS if has_speech(p)), None)


_FF = []


def ffmpeg():
    """Path to ffmpeg: the one on PATH, or the one bundled with imageio-ffmpeg in any known environment."""
    if _FF:
        return _FF[0]
    found = shutil.which("ffmpeg")
    if not found:
        for py in PYTHONS:
            try:
                r = subprocess.run([str(py), "-c", "import imageio_ffmpeg as i;print(i.get_ffmpeg_exe())"],
                                   capture_output=True, text=True, timeout=60)
                if r.returncode == 0 and Path(r.stdout.strip()).is_file():
                    found = r.stdout.strip()
                    break
            except Exception:  # noqa: BLE001
                pass
    if not found:
        raise SystemExit("ffmpeg was not found. Run: python studio.py doctor")
    _FF.append(found)
    return found
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
BROWSER_CODECS = {"h264", "vp8", "vp9", "av1"}

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass


# ---------------------------------------------------------------- edits on disk

def edit_dir(slug):
    if not SLUG_RE.match(slug or ""):
        raise SystemExit(f"Bad edit name {slug!r}: use lowercase letters, digits, - and _.")
    return EDITS / slug


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path, obj):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def load_session(slug):
    return read_json(edit_dir(slug) / "session.json")


def all_sessions():
    out = []
    if EDITS.is_dir():
        for d in EDITS.iterdir():
            f = d / "session.json"
            if f.is_file() and SLUG_RE.match(d.name):
                s = read_json(f)
                if s:
                    out.append((f.stat().st_mtime, s))
    return [s for _, s in sorted(out, key=lambda x: -x[0])]


def timecode(t, fps):
    t = max(0.0, float(t))
    whole = int(t)
    ff = min(int(round((t - whole) * fps)), max(0, int(round(fps)) - 1))
    h, rem = divmod(whole, 3600)
    m, s = divmod(rem, 60)
    return (f"{h}:" if h else "") + f"{m:02d}:{s:02d}:{ff:02d}"


def probe(path):
    """Codec, size, frame rate and length, read from ffmpeg's own report."""
    r = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True, errors="replace")
    t = r.stderr or ""
    d = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", t)
    v = re.search(r"Stream #[^\n]*Video: (\w+)[^\n]*?[ ,](\d{2,5})x(\d{2,5})", t)
    f = re.search(r"Stream #[^\n]*Video:[^\n]*?([\d.]+) fps", t)
    dur = (int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3))) if d else 0.0
    return {"codec": v.group(1) if v else None, "width": int(v.group(2)) if v else None,
            "height": int(v.group(3)) if v else None, "fps": round(float(f.group(1)), 3) if f else 30.0,
            "duration": round(dur, 3)}


# ---------------------------------------------------------------- commands: add / wait / status

class HttpsOnly(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to https, so a link cannot be downgraded on the way."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlparse(newurl).scheme != "https":
            raise SystemExit("That link redirects to an address that is not https, so it was not downloaded.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def cmd_add(a):
    d = edit_dir(a.slug)
    d.mkdir(parents=True, exist_ok=True)
    sess = load_session(a.slug) or {"slug": a.slug, "title": a.slug, "version": 0, "versions": []}
    n = sess["version"] + 1
    dest = d / f"v{n}.mp4"
    src = a.video
    is_url = re.match(r"^https?://", src, re.I) is not None
    if is_url and not src.lower().startswith("https://"):
        raise SystemExit("Only https links can be added. Use an https link, or download the file and add its path.")

    if is_url:
        tmp = d / f"v{n}.download"
        print(f"Downloading version {n} ...")
        req = urllib.request.Request(src, headers={"User-Agent": "voice-review/1"})
        with urllib.request.build_opener(HttpsOnly).open(req) as resp, open(tmp, "wb") as f:
            shutil.copyfileobj(resp, f, 1 << 20)
        local = tmp
    else:
        local = Path(src).expanduser()
        if not local.is_file():
            raise SystemExit(f"No such video: {local}")

    info = probe(local)
    size = local.stat().st_size
    needs_proxy = a.proxy or info["codec"] not in BROWSER_CODECS or (info["height"] or 0) > 1080 or size > 700 * 2**20
    if needs_proxy:
        print("Making a 720p review copy (the original is untouched) ...")
        r = subprocess.run(
            [ffmpeg(), "-y", "-v", "error", "-i", str(local), "-vf", "scale=-2:720", "-c:v", "libx264",
             "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
             "-movflags", "+faststart", str(dest)])
        if r.returncode != 0:
            raise SystemExit("ffmpeg could not make the review copy.")
        if is_url:
            local.unlink(missing_ok=True)
    elif is_url:
        local.replace(dest)
    else:
        shutil.copyfile(local, dest)

    shown = probe(dest)
    fps = a.fps or sess.get("fps") or info["fps"]
    sess.update({
        "version": n,
        "fps": fps,
        "title": a.title or sess.get("title") or a.slug,
        "engine": a.engine or sess.get("engine"),
        "projectId": a.project or sess.get("projectId"),
    })
    sess["versions"].append({
        "n": n, "file": dest.name, "revision": a.revision,
        "source": None if is_url else str(local.resolve()),
        "duration": shown["duration"], "width": shown["width"], "height": shown["height"],
        "addedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
    })
    (d / "draft.json").unlink(missing_ok=True)
    write_json(d / "session.json", sess)
    print(f"{a.slug}: version {n} is ready to review ({timecode(shown['duration'], fps)} at {fps:g} fps).")


def format_notes(doc):
    fps = doc.get("fps") or 30
    head = f"{doc['slug']} · version {doc['version']}"
    bits = [b for b in (
        f"engine {doc['engine']}" if doc.get("engine") else "",
        f"project {doc['projectId']}" if doc.get("projectId") else "",
        f"revision {doc['revision']}" if doc.get("revision") is not None else "",
        f"{fps:g} fps") if b]
    lines = [head + " (" + ", ".join(bits) + ")"]
    if doc.get("approved"):
        lines.append("APPROVED: the user is happy with this version. Make the final export.")
    notes = doc.get("notes") or []
    lines.append(f"{len(notes)} note(s). Times are in the reviewed version's own timeline.")
    for i, n in enumerate(notes, 1):
        where = f"{n['tc']} ({n['t']:.3f}s, frame {n['frame']})"
        if n.get("in") is not None and n.get("out") is not None:
            where += f"  RANGE {timecode(n['in'], fps)} -> {timecode(n['out'], fps)} ({n['in']:.3f}s -> {n['out']:.3f}s)"
        elif n.get("tEnd") is not None and n["tEnd"] - n["t"] > 0.5:
            where += f"  (kept playing to {timecode(n['tEnd'], fps)})"
        lines.append(f"[{i}] id={n['id']}  {where}\n    \"{n['text']}\"")
    return "\n".join(lines)


def cmd_wait(a):
    d = edit_dir(a.slug)
    sess = load_session(a.slug)
    if not sess:
        raise SystemExit(f"No edit named {a.slug}. Add a version first.")
    f = d / f"notes-v{sess['version']}.json"
    while not f.is_file():
        time.sleep(1)
    time.sleep(0.2)
    print(format_notes(read_json(f)))
    print(f"\nFile: {f}")
    print(f"Write your per-note answers to: {d / ('reply-v%d.json' % sess['version'])}")


GIB = 2 ** 30


def cmd_prep(a):
    """Say how a recording should be uploaded; shrink it under 1 GiB when that costs no visible quality."""
    src = Path(a.video).expanduser()
    if not src.is_file():
        raise SystemExit(f"No such video: {src}")
    info, size = probe(src), src.stat().st_size
    out = {"file": str(src), "size": size, "seconds": info["duration"], "fps": info["fps"],
           "width": info["width"], "height": info["height"], "upload": "single"}
    if size > GIB and info["duration"]:
        kbps = int(0.9 * GIB * 8 / info["duration"] / 1000) - 192
        if kbps >= 12000 and not a.original:
            dest = EDITS / "_upload" / (re.sub(r"[^A-Za-z0-9_-]+", "-", src.stem).strip("-") + ".mp4")
            dest.parent.mkdir(parents=True, exist_ok=True)
            kbps = min(kbps, 30000)
            print(f"Over 1 GiB: making an upload copy at {kbps // 1000} Mbit/s (original untouched) ...", file=sys.stderr)
            r = subprocess.run([ffmpeg(), "-y", "-v", "error", "-i", str(src), "-c:v", "libx264", "-preset", "faster",
                                "-b:v", f"{kbps}k", "-maxrate", f"{int(kbps * 1.3)}k", "-bufsize", f"{kbps * 2}k",
                                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(dest)])
            if r.returncode == 0 and dest.stat().st_size <= GIB:
                out.update(file=str(dest), size=dest.stat().st_size, madeCopy=True)
            else:
                out["upload"] = "multipart"
        else:
            out["upload"] = "multipart"
    print(json.dumps(out, indent=2))


def cmd_put_parts(a):
    """Send a file in slices to signed URLs. PARTS is JSON: {"partBytes": N, "parts": [{"partNumber", "url"}]}
    or the short form {"partBytes": N, "template": "...{sig}...{n}...", "sigs": [...]}."""
    import concurrent.futures as cf
    spec = read_json(a.parts)
    if not spec:
        raise SystemExit("Cannot read the parts file.")
    parts = spec.get("parts") or [{"partNumber": i, "url": spec["template"].replace("{sig}", s).replace("{n}", str(i))}
                                   for i, s in enumerate(spec["sigs"], 1)]
    size = int(spec["partBytes"])

    def put(p):
        with open(a.video, "rb") as f:
            f.seek((p["partNumber"] - 1) * size)
            data = f.read(size)
        err = ""
        for _ in range(3):
            try:
                req = urllib.request.Request(p["url"], data=data, method="PUT")
                with urllib.request.urlopen(req, timeout=900) as r:
                    return {"partNumber": p["partNumber"], "etag": r.headers["ETag"]}
            except Exception as e:  # noqa: BLE001
                err = str(e)[:200]
                time.sleep(3)
        return {"partNumber": p["partNumber"], "error": err}

    with cf.ThreadPoolExecutor(4) as ex:
        res = sorted(ex.map(put, parts), key=lambda x: x["partNumber"])
    print(json.dumps(res))
    if any("error" in r for r in res):
        raise SystemExit(1)


def cmd_status(a):
    sessions = [load_session(a.slug)] if a.slug else all_sessions()
    sessions = [s for s in sessions if s]
    if not sessions:
        print("No edits yet.")
    for s in sessions:
        d = EDITS / s["slug"]
        sent = (d / f"notes-v{s['version']}.json").is_file()
        print(f"{s['slug']}: version {s['version']}, {s.get('fps', 30):g} fps, "
              f"{'notes sent, waiting for the next version' if sent else 'waiting for review'}")


# ---------------------------------------------------------------- speech to text

class Transcriber:
    PROMPT = ("Editing notes for a talking-head video: zoom in, punch in, cut this, B-roll, caption, "
              "lower third, sound effect, whoosh, transition, music, text on screen.")

    def __init__(self, model, lang):
        self.want = model
        self.lang = None if lang in (None, "", "auto") else lang
        self.status, self.detail, self.model = "loading", "", None
        self.lock = threading.Lock()
        threading.Thread(target=self._load, daemon=True).start()

    MLX_MODEL = "mlx-community/whisper-large-v3-turbo"

    def _load(self):
        self.mlx = None
        try:
            import numpy as np
        except Exception:  # noqa: BLE001
            self.status, self.detail = "error", "speech-to-text is not installed (run: python studio.py setup)"
            return
        if APPLE_SILICON:
            try:
                import mlx_whisper
                from huggingface_hub import snapshot_download
                path = snapshot_download(self.MLX_MODEL)
                mlx_whisper.transcribe(np.zeros(8000, dtype=np.float32), path_or_hf_repo=path, language="en", verbose=None)
                self.mlx, self.status, self.detail = path, "ready", "whisper large-v3-turbo on the Mac GPU"
                print(f"Speech model ready: {self.detail}", flush=True)
                return
            except Exception:  # noqa: BLE001
                pass
        try:
            from faster_whisper import WhisperModel
        except Exception:  # noqa: BLE001
            self.status, self.detail = "error", "speech-to-text is not installed (run: python studio.py setup)"
            return
        gpu = self._gpu_usable()
        cpu_default = "small.en" if self.lang == "en" else "small"
        tries = []
        if self.want:
            tries += [(self.want, "cuda", "float16"), (self.want, "cpu", "int8")]
        tries += [("large-v3-turbo", "cuda", "float16"), (cpu_default, "cpu", "int8"), ("small", "cpu", "int8"),
                  ("large-v3-turbo", "cpu", "int8")]
        errors = []
        for local_only in (True, False):
            for name, device, ctype in tries:
                if device == "cuda" and not gpu:
                    continue
                try:
                    m = WhisperModel(name, device=device, compute_type=ctype, local_files_only=local_only)
                    list(m.transcribe(np.zeros(8000, dtype=np.float32), language="en")[0])  # proves it runs
                    self.model, self.status, self.detail = m, "ready", f"{name} on {device}"
                    print(f"Speech model ready: {self.detail}", flush=True)
                    return
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{name}/{device}: {str(e)[:120]}")
                    if device == "cuda":
                        gpu = False  # a second try on a broken GPU setup hangs
        self.status, self.detail = "error", "; ".join(errors[-3:])
        print("Speech model failed: " + self.detail, flush=True)

    @staticmethod
    def _gpu_usable():
        """True only when the GPU and the CUDA libraries faster-whisper needs are really there."""
        try:
            import ctranslate2
            if ctranslate2.get_cuda_device_count() < 1:
                return False
            if WIN:
                import ctypes
                ctypes.WinDLL("cublas64_12.dll")
            return not MAC
        except Exception:  # noqa: BLE001
            return False

    def transcribe(self, wav_bytes):
        if self.status != "ready":
            raise RuntimeError(self.detail or "speech model still loading")
        kw = dict(language=self.lang, beam_size=5, condition_on_previous_text=False,
                  initial_prompt=self.PROMPT if self.lang in (None, "en") else None)
        audio = self._pcm(wav_bytes)
        if not len(audio) or float((audio ** 2).mean()) ** 0.5 < 0.002:
            return ""                                 # silence: speech models invent words on it
        if self.mlx:
            import mlx_whisper
            with self.lock:
                r = mlx_whisper.transcribe(audio, path_or_hf_repo=self.mlx, language=self.lang, verbose=None,
                                           condition_on_previous_text=False,
                                           initial_prompt=self.PROMPT if self.lang in (None, "en") else None)
            return re.sub(r"\s+", " ", r.get("text") or "").strip()
        with self.lock:
            try:
                segs, _ = self.model.transcribe(audio, vad_filter=True, **kw)
                text = " ".join(s.text.strip() for s in segs)
            except Exception:  # noqa: BLE001  (vad needs onnxruntime; go without it)
                segs, _ = self.model.transcribe(audio, **kw)
                text = " ".join(s.text.strip() for s in segs if s.no_speech_prob < 0.6)
        return re.sub(r"\s+", " ", text).strip()

    @staticmethod
    def _pcm(wav_bytes):
        """16-bit WAV bytes -> mono float32 at 16 kHz, without going through a media decoder."""
        import wave
        import numpy as np
        with wave.open(io.BytesIO(wav_bytes), "rb") as w:
            if w.getsampwidth() != 2:
                raise RuntimeError("expected 16-bit audio")
            rate, ch = w.getframerate(), w.getnchannels()
            a = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
        if ch > 1:
            a = a.reshape(-1, ch).mean(axis=1)
        if rate != 16000 and len(a):
            n = int(len(a) * 16000 / rate)
            a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(np.float32)
        return a


# ---------------------------------------------------------------- web server

MAKING = set()


def source_path(v):
    """The full-quality file a version was made from, if it is still on disk."""
    src = v.get("source")
    if not src:
        return None
    p = Path(src)
    if not p.is_absolute():
        p = ROOT / p
    return p if p.is_file() else None


def qualities(sess, d, v):
    """What the player can offer for one version: the review copy, the original, and smaller or larger copies made on request."""
    slug, n, bh = sess["slug"], v["n"], int(v.get("height") or 0)
    out = [{"id": "base", "label": f"{bh}p" if bh else "Standard", "h": bh, "ready": True, "making": False,
            "url": f"/media/{slug}/{v['file']}"}]
    top, src = bh, source_path(v)
    if src:
        if "srcInfo" not in v:
            v["srcInfo"] = probe(src)
            write_json(d / "session.json", sess)
        sh = int(v["srcInfo"].get("height") or 0)
        if sh > bh:
            top = sh
            if v["srcInfo"].get("codec") in BROWSER_CODECS:
                out.append({"id": "orig", "label": f"Original ({sh}p)", "h": sh + 1, "ready": True, "making": False,
                            "url": f"/media/{slug}/v{n}.orig.mp4"})
    for h in (1080, 720, 480):
        if h != bh and (h < top or h < bh):
            f = d / f"v{n}.q{h}.mp4"
            out.append({"id": str(h), "label": f"{h}p", "h": h, "ready": f.is_file(), "making": (slug, n, h) in MAKING,
                        "url": f"/media/{slug}/{f.name}"})
    return sorted(out, key=lambda q: -q["h"])


def make_quality(slug, n, h):
    """Make one more copy of a version at height h, in the background."""
    sess = load_session(slug)
    v = next((x for x in sess["versions"] if x["n"] == n), None) if sess else None
    key = (slug, n, h)
    if not v or key in MAKING:
        return
    d = EDITS / slug
    dest, tmp = d / f"v{n}.q{h}.mp4", d / f"v{n}.q{h}.part.mp4"
    if dest.is_file():
        return
    src = source_path(v) or (d / v["file"])
    MAKING.add(key)

    def run():
        try:
            r = subprocess.run([ffmpeg(), "-y", "-v", "error", "-i", str(src), "-vf", f"scale=-2:{h}", "-c:v", "libx264",
                                "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
                                "-movflags", "+faststart", "-f", "mp4", str(tmp)])
            if r.returncode == 0:
                tmp.replace(dest)
            else:
                tmp.unlink(missing_ok=True)
        finally:
            MAKING.discard(key)
    threading.Thread(target=run, daemon=True).start()


def build_state(slug):
    sess = load_session(slug) if slug and SLUG_RE.match(slug) else None
    if not sess:
        sessions = all_sessions()
        sess = sessions[0] if sessions and not slug else None
    whisper = {"status": STT.status, "detail": STT.detail} if STT else {"status": "off", "detail": ""}
    edits = [{"slug": s["slug"], "title": s.get("title") or s["slug"], "version": s["version"]} for s in all_sessions()]
    if not sess:
        return {"app": "voice-review", "dir": str(ROOT), "slug": None, "whisper": whisper, "edits": edits}
    d = EDITS / sess["slug"]
    cur = sess["version"]
    ver = next((v for v in sess["versions"] if v["n"] == cur), {})
    rounds = {}
    for n in range(1, cur + 1):
        doc = read_json(d / f"notes-v{n}.json")
        if doc:
            rounds[str(n)] = {"approved": bool(doc.get("approved")), "notes": doc.get("notes") or [],
                              "reply": read_json(d / f"reply-v{n}.json")}
    return {
        "app": "voice-review", "dir": str(ROOT),
        "slug": sess["slug"], "title": sess.get("title") or sess["slug"], "version": cur,
        "fps": sess.get("fps") or 30, "duration": ver.get("duration"),
        "versions": [{"n": v["n"], "duration": v.get("duration"), "video": f"/media/{sess['slug']}/{v['file']}",
                      "qualities": qualities(sess, d, v)}
                     for v in sess["versions"] if (d / v["file"]).is_file()],
        "submitted": str(cur) in rounds,
        "draft": (read_json(d / "draft.json") or {}).get("notes") or [],
        "rounds": rounds, "whisper": whisper, "edits": edits,
    }


def clean_notes(raw, fps):
    out = []
    for n in raw or []:
        text = str(n.get("text") or "").strip()
        if not text or n.get("pending"):
            continue
        try:
            t = max(0.0, float(n.get("t") or 0))
        except (TypeError, ValueError):
            continue
        item = {"id": str(n.get("id") or len(out) + 1), "t": round(t, 3), "frame": int(round(t * fps)),
                "tc": timecode(t, fps), "text": text}
        for k in ("tEnd", "in", "out"):
            if isinstance(n.get(k), (int, float)):
                item[k] = round(float(n[k]), 3)
        out.append(item)
    return sorted(out, key=lambda x: x["t"])


LOCAL_HOSTS = ("localhost", "127.0.0.1")


def is_local(netloc):
    try:
        return urlparse("//" + (netloc or "")).hostname in LOCAL_HOSTS
    except ValueError:
        return False


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _refused(self):
        """True (and answered 403) unless the request was addressed to this computer by name. A web page that points
        its own domain at 127.0.0.1 (DNS rebinding) still sends that domain as Host, so it is turned away here."""
        if is_local(self.headers.get("Host")):
            return False
        self.send_error(403)
        return True

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path, ctype, cache=True):
        if not path.is_file():
            return self.send_error(404)
        size = path.stat().st_size
        start, end, code = 0, size - 1, 200
        m = re.match(r"bytes=(\d*)-(\d*)$", (self.headers.get("Range") or "").strip())
        if m and (m.group(1) or m.group(2)):
            a, b = m.groups()
            if a == "":
                start = max(0, size - int(b))
            else:
                start = int(a)
                end = min(int(b), size - 1) if b else size - 1
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if not cache:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(262144, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (ConnectionError, OSError):
            pass

    def _body(self):
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def do_GET(self):
        if self._refused():
            return
        u = urlparse(self.path)
        q = parse_qs(u.query)
        p = unquote(u.path)
        if p in ("/", "/index.html"):
            return self._file(HERE / "review.html", "text/html; charset=utf-8", cache=False)
        if p == "/api/state":
            return self._json(build_state((q.get("edit") or [None])[0]))
        parts = p.split("/")
        if len(parts) == 4 and parts[1] == "media" and SLUG_RE.match(parts[2]):
            if re.match(r"^v\d+(\.q\d+)?\.mp4$", parts[3]):
                return self._file(EDITS / parts[2] / parts[3], "video/mp4")
            m = re.match(r"^v(\d+)\.orig\.mp4$", parts[3])
            sess = load_session(parts[2]) if m else None
            v = next((x for x in sess["versions"] if x["n"] == int(m.group(1))), None) if sess else None
            src = source_path(v) if v else None
            if src:
                return self._file(src, "video/mp4")
        self.send_error(404)

    def do_POST(self):
        if self._refused():
            return
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if self.headers.get("Origin") and urlparse(self.headers["Origin"]).hostname not in LOCAL_HOSTS:
            return self.send_error(403)
        body = self._body()
        if u.path == "/api/transcribe":
            try:
                return self._json({"text": STT.transcribe(body)})
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)[:300]}, 503)
        if u.path == "/api/shutdown":
            self._json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        slug = (q.get("edit") or [""])[0]
        sess = load_session(slug) if SLUG_RE.match(slug) else None
        if not sess:
            return self._json({"error": "unknown edit"}, 404)
        d = EDITS / slug
        data = read_json_bytes(body)
        fps = sess.get("fps") or 30
        cur = sess["version"]
        if data.get("version") not in (None, cur):
            return self._json({"error": "a newer version is ready; reload"}, 409)
        if u.path == "/api/quality":
            try:
                n, h = int(data.get("v")), int(data.get("q"))
            except (TypeError, ValueError):
                return self._json({"error": "bad request"}, 400)
            if h not in (1080, 720, 480):
                return self._json({"error": "unknown quality"}, 400)
            make_quality(slug, n, h)
            return self._json({"ok": True})
        if u.path == "/api/draft":
            write_json(d / "draft.json", {"version": cur, "notes": clean_notes(data.get("notes"), fps)})
            return self._json({"ok": True})
        if u.path == "/api/submit":
            ver = next((v for v in sess["versions"] if v["n"] == cur), {})
            write_json(d / f"notes-v{cur}.json", {
                "slug": slug, "version": cur, "engine": sess.get("engine"), "projectId": sess.get("projectId"),
                "revision": ver.get("revision"), "fps": fps, "approved": bool(data.get("approved")),
                "submittedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
                "notes": clean_notes(data.get("notes"), fps),
            })
            (d / "draft.json").unlink(missing_ok=True)
            return self._json({"ok": True})
        self.send_error(404)


def read_json_bytes(body):
    try:
        j = json.loads(body.decode("utf-8"))
        return j if isinstance(j, dict) else {}
    except (ValueError, UnicodeDecodeError):
        return {}


STT = None


def cmd_serve(a):
    global STT
    EDITS.mkdir(parents=True, exist_ok=True)
    STT = Transcriber(a.model, a.lang)
    ThreadingHTTPServer.allow_reuse_address = not WIN   # on Windows a reused port hides a second studio
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    srv.daemon_threads = True
    write_json(EDITS / "_studio.json", {"port": a.port, "pid": os.getpid(), "dir": str(ROOT)})
    print(f"Jarvis Voice Editing: http://localhost:{a.port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def ask(port, path="/api/state", post=False, timeout=2):
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=b"{}" if post else None)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None


def running():
    """The port of a studio already serving this project folder, or None."""
    info = read_json(EDITS / "_studio.json") or {}
    for port in dict.fromkeys([info.get("port"), 4747]):
        st = ask(port) if port else None
        if st and st.get("app") == "voice-review" and Path(st.get("dir", "")) == ROOT:
            return port
    return None


def port_free(port):
    import socket
    with socket.socket() as k:
        try:
            k.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def cmd_start(a):
    import webbrowser
    port = running()
    if port:
        print(f"Already running: http://localhost:{port}")
    else:
        port = next((p for p in range(a.port, a.port + 20) if port_free(p)), None)
        if not port:
            raise SystemExit(f"No free port between {a.port} and {a.port + 19}.")
        py = speech_python()
        EDITS.mkdir(parents=True, exist_ok=True)
        cmd = [str(py or sys.executable), str(Path(__file__).resolve()), "serve", "--port", str(port),
               "--lang", a.lang, "--dir", str(ROOT)]
        env = dict(os.environ, PYTHONUTF8="1")
        log = open(EDITS / "_studio.log", "ab")
        kw = ({"creationflags": 0x00000008 | 0x00000200 | 0x08000000} if WIN else {"start_new_session": True})
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env, cwd=str(ROOT), **kw)
        for _ in range(60):
            if ask(port, timeout=1):
                break
            time.sleep(0.5)
        else:
            raise SystemExit(f"The studio did not start. See {EDITS / '_studio.log'}")
        print(f"Jarvis Voice Editing: http://localhost:{port}")
        if not py:
            print("Voice notes are off (no speech-to-text found); typed notes work. To add voice: python studio.py setup")
    if not a.no_open:
        webbrowser.open(f"http://localhost:{port}")


def cmd_stop(a):
    port = running()
    if not port:
        print("Not running.")
        return
    ask(port, "/api/shutdown", post=True)
    print("Stopped.")


def cmd_doctor(a):
    ok = True
    print(f"Python      {platform.python_version()} on {platform.system()} {platform.machine()}")
    print(f"Project     {ROOT}")
    py = speech_python()
    if py:
        where = "this Python" if py == PYTHONS[0] else "the studio's own install" if py == PYTHONS[1] else "the Everygen editing toolkit"
        print(f"Speech      OK, from {where}")
    else:
        ok = False
        print("Speech      MISSING: typed notes work, voice notes do not. Fix: python studio.py setup "
              "(downloads about 0.3 GB of packages, then a speech model of 0.5 to 1.6 GB on first start)")
    try:
        print(f"ffmpeg      OK, {ffmpeg()}")
    except SystemExit:
        ok = False
        print("ffmpeg      MISSING: needed to read videos and make review copies. Fix: python studio.py setup, "
              "or install ffmpeg (Mac: brew install ffmpeg; Windows: winget install ffmpeg)")
    port = running()
    print(f"Studio      {'running at http://localhost:%d' % port if port else 'not running (python studio.py start)'}")
    print("Microphone  allowed by the user in their own browser the first time they hold Space; Chrome, Edge and Safari work")
    if not ok:
        raise SystemExit(1)


# What setup installs, pinned so a later release cannot change it. These have ready-made builds for Python 3.9 and newer on Windows and Mac.
PIP = "pip==25.3"
PACKAGES = ["mlx-whisper==0.4.3" if APPLE_SILICON else "faster-whisper==1.2.1", "numpy>=1.26,<3", "imageio-ffmpeg==0.6.0"]


def cmd_setup(a):
    """Install speech-to-text (and ffmpeg if the computer has none) into the studio's own folder. Nothing system-wide."""
    if sys.version_info < (3, 9):
        raise SystemExit("Python 3.9 or newer is needed.")
    need_ff = not shutil.which("ffmpeg")
    if speech_python() and not need_ff:
        print("Nothing to install: speech-to-text and ffmpeg are already here.")
        return
    py = venv_python(OWN_ENV)
    if not py.is_file():
        print(f"Creating {OWN_ENV / 'venv'} ...", flush=True)
        subprocess.run([sys.executable, "-m", "venv", str(OWN_ENV / "venv")], check=True)
    print("Installing " + ", ".join(PACKAGES) + " ...", flush=True)
    subprocess.run([str(py), "-m", "pip", "install", "--quiet", "--disable-pip-version-check", PIP], check=False)
    subprocess.run([str(py), "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--only-binary", ":all:", *PACKAGES], check=True)
    print("READY. The speech model itself downloads the first time the studio starts.")


def main():
    ap = argparse.ArgumentParser(description="Voice review studio")
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dir", help="the project folder that holds edits/ (default: the current folder)")
    for name, fn in (("stop", cmd_stop), ("doctor", cmd_doctor), ("setup", cmd_setup)):
        sub.add_parser(name, parents=[common]).set_defaults(fn=fn)
    s = sub.add_parser("start", parents=[common])
    s.add_argument("--port", type=int, default=4747)
    s.add_argument("--lang", default="en", help="spoken language of the notes, or 'auto'")
    s.add_argument("--no-open", action="store_true", help="do not open the browser")
    s.set_defaults(fn=cmd_start)
    s = sub.add_parser("serve", parents=[common])
    s.add_argument("--port", type=int, default=int(os.environ.get("PORT") or 4747))
    s.add_argument("--lang", default="en", help="spoken language of your notes, or 'auto'")
    s.add_argument("--model", default=None, help="faster-whisper model name (default: best one already on disk)")
    s.set_defaults(fn=cmd_serve)
    s = sub.add_parser("add", parents=[common])
    s.add_argument("slug")
    s.add_argument("video", help="a file path or an https link")
    s.add_argument("--title")
    s.add_argument("--project", help="the engine's project id, kept with the notes")
    s.add_argument("--revision", type=int, help="the engine's revision this video was rendered from")
    s.add_argument("--fps", type=float, help="the edit timeline's frame rate, if it differs from the file's")
    s.add_argument("--engine", help="which editor made this version, e.g. everygen or local")
    s.add_argument("--proxy", action="store_true", help="always make a 720p review copy")
    s.set_defaults(fn=cmd_add)
    s = sub.add_parser("wait", parents=[common])
    s.add_argument("slug")
    s.set_defaults(fn=cmd_wait)
    s = sub.add_parser("prep", parents=[common])
    s.add_argument("video")
    s.add_argument("--original", action="store_true", help="never make an upload copy; use multipart for big files")
    s.set_defaults(fn=cmd_prep)
    s = sub.add_parser("put-parts", parents=[common])
    s.add_argument("video")
    s.add_argument("parts", help="JSON file with partBytes and the signed part URLs")
    s.set_defaults(fn=cmd_put_parts)
    s = sub.add_parser("status", parents=[common])
    s.add_argument("slug", nargs="?")
    s.set_defaults(fn=cmd_status)
    a = ap.parse_args()
    if a.dir:
        set_root(a.dir)
    a.fn(a)


if __name__ == "__main__":
    main()
