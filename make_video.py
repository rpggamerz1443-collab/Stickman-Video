#!/usr/bin/env python3
"""
Stickman video maker
script.json  ->  vertical 1080x1920 MP4 (voiceover + animated stickman + captions)

Usage:
    python make_video.py script.json
    python make_video.py script.json --music assets/music.mp3
    python make_video.py script.json --no-tts     # silent test render (no internet needed)
    python make_video.py script.json --fast       # no anti-aliasing, renders quicker

Needs: Python 3.9+, ffmpeg (on PATH), and `pip install -r requirements.txt`
"""
import argparse
import asyncio
import json
import math
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# ----------------------------------------------------------------- settings
W, H, FPS = 1080, 1920, 24
GROUND = 1450                      # y of the floor line
LAYER_Y, LAYER_H = 640, 960        # strip (1x px) that holds figure + props
BG, INK, ACCENT = (255, 255, 255), (20, 20, 20), (225, 60, 45)
GREEN, YELLOW = (60, 160, 75), (255, 200, 40)
SS = 2                             # supersampling for smooth lines (1 = fast)
PAD = 0.35                         # seconds of silence after each scene

FONT_PATHS = [
    "assets/font.ttf",             # drop your own bold font here
    "C:/Windows/Fonts/arialbd.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


@lru_cache(maxsize=None)
def font(size):
    for p in FONT_PATHS:
        if Path(p).exists():
            return ImageFont.truetype(p, int(size))
    return ImageFont.load_default(size=int(size))


def ease(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


# ----------------------------------------------------------------- drawing
class Pen:
    """Draws on a supersampled strip, then shrinks it for smooth edges."""

    def __init__(self):
        self.img = Image.new("RGB", (W * SS, LAYER_H * SS), BG)
        self.d = ImageDraw.Draw(self.img)

    def _p(self, x, y):
        return (x * SS, (y - LAYER_Y) * SS)

    def line(self, a, b, w=14, color=INK):
        pa, pb = self._p(*a), self._p(*b)
        self.d.line([pa, pb], fill=color, width=int(w * SS))
        r = w * SS / 2
        for px, py in (pa, pb):
            self.d.ellipse([px - r, py - r, px + r, py + r], fill=color)

    def oval(self, c, rx, ry, fill=None, outline=None, w=0):
        x, y = self._p(*c)
        self.d.ellipse([x - rx * SS, y - ry * SS, x + rx * SS, y + ry * SS],
                       fill=fill, outline=outline, width=int(w * SS))

    def circle(self, c, r, **kw):
        self.oval(c, r, r, **kw)

    def arc(self, c, rx, ry, start, end, w=6, color=INK):
        x, y = self._p(*c)
        self.d.arc([x - rx * SS, y - ry * SS, x + rx * SS, y + ry * SS],
                   start, end, fill=color, width=int(w * SS))

    def text(self, c, s, size, color=INK):
        x, y = self._p(*c)
        self.d.text((x, y), s, font=font(size * SS), fill=color, anchor="mm")

    def result(self):
        if SS == 1:
            return self.img
        return self.img.resize((W, LAYER_H), Image.LANCZOS)


def limb(origin, a1, a2, l1, l2):
    """Two-segment limb. Angles in degrees: 0 = down, 90 = screen right, 180 = up."""
    j = (origin[0] + l1 * math.sin(math.radians(a1)),
         origin[1] + l1 * math.cos(math.radians(a1)))
    e = (j[0] + l2 * math.sin(math.radians(a2)),
         j[1] + l2 * math.cos(math.radians(a2)))
    return j, e


def S(t, f=3.0, a=1.0):
    return math.sin(t * f) * a


# la/ra = (upper-arm angle, forearm angle), ll/rl = thigh angle
POSES = {
    "idle":  lambda t: dict(la=(-15, -10), ra=(15, 10)),
    "wave":  lambda t: dict(la=(-15, -10), ra=(125, 175 + S(t, 9, 30))),
    "point": lambda t: dict(la=(-15, -10), ra=(95 + S(t, 4, 5), 95 + S(t, 4, 5))),
    "think": lambda t: dict(la=(-15, -10), ra=(35, 200), mouth="flat"),
    "shrug": lambda t: dict(la=(-55 + S(t, 5, 6), -165), ra=(55 - S(t, 5, 6), 165), mouth="flat"),
    "cheer": lambda t: dict(la=(-130 - S(t, 8, 8), -175), ra=(130 + S(t, 8, 8), 175), mouth="open"),
    "walk":  lambda t: dict(la=(-S(t, 6, 25), -S(t, 6, 25)), ra=(S(t, 6, 25), S(t, 6, 25)),
                            ll=S(t, 6, 25), rl=-S(t, 6, 25)),
}


def draw_figure(p, pose, t):
    cx = W // 2
    k = dict(ll=-6, rl=6, mouth="smile")
    k.update(POSES.get(pose, POSES["idle"])(t))
    hip = (cx, GROUND - 290)
    neck = (cx, hip[1] - 230 + S(t, 3, 5))
    shoulder = (cx, neck[1] + 30)
    for a in (k["ll"], k["rl"]):
        knee, foot = limb(hip, a, a * 0.3, 150, 140)
        p.line(hip, knee)
        p.line(knee, foot)
    p.line(hip, neck)
    for a1, a2 in (k["la"], k["ra"]):
        elbow, hand = limb(shoulder, a1, a2, 120, 110)
        p.line(shoulder, elbow)
        p.line(elbow, hand)
    head = (cx, neck[1] - 70)
    p.circle(head, 70, fill=BG, outline=INK, w=14)
    p.circle((cx - 24, head[1] - 10), 7, fill=INK)
    p.circle((cx + 24, head[1] - 10), 7, fill=INK)
    if k["mouth"] == "smile":
        p.arc((cx, head[1] + 12), 30, 22, 20, 160)
    elif k["mouth"] == "open":
        p.circle((cx, head[1] + 32), 12, fill=INK)
    else:
        p.line((cx - 22, head[1] + 32), (cx + 22, head[1] + 32), w=6)


def draw_props(p, props, t):
    p.line((90, GROUND), (990, GROUND), w=8)             # floor
    cx = W // 2
    if "plants" in props:
        grow = ease(t / 0.8)
        for x in (160, 300, 780, 920):
            h = 15 + 75 * grow
            p.line((x, GROUND), (x, GROUND - h), w=8, color=GREEN)
            p.oval((x - 26, GROUND - h + 4), 28, 13, fill=GREEN)
            p.oval((x + 26, GROUND - h + 4), 28, 13, fill=GREEN)
    if "sun" in props:
        sx, sy = 900, 800
        for i in range(8):
            a = math.radians(i * 45 + t * 40)
            p.line((sx + 80 * math.cos(a), sy + 80 * math.sin(a)),
                   (sx + 112 * math.cos(a), sy + 112 * math.sin(a)), w=8, color=YELLOW)
        p.circle((sx, sy), 55, fill=YELLOW, outline=INK, w=8)
    if "bulb" in props:
        bx, by = cx + 210, 790
        for i in range(5):
            a = math.radians(-160 + i * 35)
            p.line((bx + 78 * math.cos(a), by + 78 * math.sin(a)),
                   (bx + 105 * math.cos(a), by + 105 * math.sin(a)), w=7, color=YELLOW)
        p.circle((bx, by), 52, fill=YELLOW, outline=INK, w=8)
        p.line((bx - 22, by + 70), (bx + 22, by + 70), w=14)
    if "question" in props:
        p.text((cx + 210, 790 + S(t, 4, 8)), "?", 190, ACCENT)


# ----------------------------------------------------------------- captions
def parse_caption(s):
    """'Why *rows* work' -> [('Why', False), ('rows', True), ('work', False)]"""
    out, on = [], False
    for w in s.split():
        hl = on or w.startswith("*")
        if w.count("*") % 2:
            on = not on
        out.append((w.replace("*", ""), hl))
    return out


def wrap(words, f, max_w):
    lines, cur = [], []
    for w in words:
        trial = " ".join(x for x, _ in cur + [w])
        if cur and f.getlength(trial) > max_w:
            lines.append(cur)
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(cur)
    return lines


def draw_caption(img, text, t):
    if not text:
        return
    f = font(96)
    lines = wrap(parse_caption(text), f, W - 200)
    lh = 124
    y = 430 - lh * len(lines) // 2 - int((1 - ease(t / 0.3)) * 60)   # slides down
    d = ImageDraw.Draw(img)
    space = f.getlength(" ")
    for line in lines:
        total = sum(f.getlength(w) for w, _ in line) + space * (len(line) - 1)
        x = (W - total) / 2
        for w, hl in line:
            d.text((x, y), w, font=f, fill=ACCENT if hl else INK)
            x += f.getlength(w) + space
        y += lh


def render_frame(scene, t):
    props = scene.get("props", [])
    if isinstance(props, str):
        props = [props]
    img = Image.new("RGB", (W, H), BG)
    pen = Pen()
    draw_props(pen, props, t)
    draw_figure(pen, scene.get("pose", "idle"), t)
    img.paste(pen.result(), (0, LAYER_Y))
    draw_caption(img, scene.get("caption", ""), t)
    return img


# ----------------------------------------------------------------- audio + video
async def _tts(text, voice, rate, out):
    import edge_tts
    await edge_tts.Communicate(text, voice, rate=rate).save(str(out))


def make_audio(text, voice, rate, out):
    try:
        asyncio.run(_tts(text, voice, rate, out))
        return True
    except Exception as e:  # no internet, package missing, bad voice name...
        print(f"  ! TTS failed ({e}). Using silence for this scene.")
        return False


def audio_duration(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


def render_scene(scene, idx, voice, rate, work, use_tts):
    audio = work / f"scene_{idx:02d}.mp3"
    have_audio = use_tts and make_audio(scene["say"], voice, rate, audio)
    if have_audio:
        dur = audio_duration(audio) + PAD
    else:
        dur = max(2.0, len(scene["say"].split()) / 2.6) + PAD
    n = int(round(dur * FPS))
    out = work / f"scene_{idx:02d}.mp4"

    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-"]
    if have_audio:
        cmd += ["-i", str(audio), "-af", "apad"]
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono"]
    cmd += ["-t", f"{dur:.3f}", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-preset", "veryfast", "-crf", "20",
            "-c:a", "aac", "-ar", "44100", "-ac", "1", "-b:a", "128k", str(out)]

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for i in range(n):
        proc.stdin.write(render_frame(scene, i / FPS).tobytes())
    proc.stdin.close()
    if proc.wait() != 0:
        sys.exit("ffmpeg failed while rendering a scene.")
    return out, dur


def add_music(video, music, out):
    flt = ("[0:a]volume=1.0[a0];[1:a]volume=0.12[a1];"
           "[a0][a1]amix=inputs=2:duration=first:normalize=0[a]")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(video),
         "-stream_loop", "-1", "-i", str(music), "-filter_complex", flt,
         "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-shortest", str(out)],
        check=True)


def main():
    global SS
    ap = argparse.ArgumentParser(description="Make a stickman video from a script.json")
    ap.add_argument("script", help="path to script.json")
    ap.add_argument("-o", "--out", default="output/video.mp4")
    ap.add_argument("--music", help="optional background music file (mp3/wav)")
    ap.add_argument("--voice", help="override the voice in script.json")
    ap.add_argument("--no-tts", action="store_true", help="skip voiceover (silent test render)")
    ap.add_argument("--fast", action="store_true", help="faster, slightly jagged lines")
    args = ap.parse_args()
    if args.fast:
        SS = 1

    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            sys.exit(f"'{tool}' not found. Install ffmpeg and make sure it is on your PATH.")

    cfg = json.loads(Path(args.script).read_text(encoding="utf-8"))
    voice = args.voice or cfg.get("voice", "en-US-GuyNeural")
    rate = cfg.get("rate", "+0%")
    work = Path("build")
    work.mkdir(exist_ok=True)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    clips, total = [], 0.0
    scenes = cfg["scenes"]
    for i, scene in enumerate(scenes, 1):
        print(f"Scene {i}/{len(scenes)}: {scene['say'][:60]}...")
        clip, dur = render_scene(scene, i, voice, rate, work, not args.no_tts)
        clips.append(clip)
        total += dur

    listing = work / "list.txt"
    listing.write_text("".join(f"file '{c.resolve().as_posix()}'\n" for c in clips), encoding="utf-8")
    joined = work / "joined.mp4" if args.music else out
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
                    "-i", str(listing), "-c", "copy", str(joined)], check=True)
    if args.music:
        add_music(joined, args.music, out)
    print(f"\nDone: {out}  ({total:.0f}s)")


if __name__ == "__main__":
    main()
