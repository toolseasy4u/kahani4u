"""2.5D animation for one scene (free: no extra AI calls, only the runner's CPU).

Each picture is split into the characters (foreground) and the scenery (background, with the hole
filled in). Then, frame by frame:
  * the camera slowly zooms/pans over the scenery,
  * the characters sit on a nearer layer (parallax), gently breathe and sway,
    and bob a little more while the narration is speaking,
  * soft floating sparkles (or fireflies at night) drift across the frame.
Shots inside a scene crossfade, same timing as video.scene_clip.
Turned on with env KCS_ANIMATE=1 (preview "anim:s009" in the workflow).
"""
import math
import subprocess
import sys
from pathlib import Path

import numpy as np

from common import media_duration

W, H, FPS = 1920, 1080, 25
CW, CH = 2112, 1188          # working canvas, 10% bigger than the frame so the camera can move
_SESSION = None


def _cv():
    try:
        import cv2
    except ImportError:  # only needed for animated videos, so not in requirements.txt
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "opencv-python-headless", "rembg",
                        "onnxruntime"], check=True)
        import cv2
    return cv2


def _session():
    global _SESSION
    if _SESSION is None:
        try:
            from rembg import new_session
        except ImportError:
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", "rembg", "onnxruntime"], check=True)
            from rembg import new_session
        _SESSION = new_session("isnet-anime")   # model made for cartoon / anime pictures
    return _SESSION


def prepare(path):
    """-> dict(bg, fg (BGRA or None), anchor, night)"""
    cv2 = _cv()
    _session()
    from PIL import Image
    from rembg import remove
    im = cv2.resize(cv2.imread(str(path), cv2.IMREAD_COLOR), (CW, CH), interpolation=cv2.INTER_CUBIC)
    rgb = Image.fromarray(cv2.cvtColor(im, cv2.COLOR_BGR2RGB))
    mask = np.array(remove(rgb, session=_session(), only_mask=True).resize((CW, CH)))
    night = float(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).mean()) < 85
    cover = float((mask > 128).mean())
    out = {"bg": im, "fg": None, "anchor": (CW / 2, CH * 0.9), "night": night}
    if not 0.015 < cover < 0.6:       # nothing clear to lift out (pure scenery or a full-frame close-up)
        return out
    hole = cv2.dilate((mask > 30).astype(np.uint8) * 255, np.ones((31, 31), np.uint8))
    q = 4                              # fill the hole at quarter size (fast), then scale back up
    small = cv2.inpaint(cv2.resize(im, (CW // q, CH // q)), cv2.resize(hole, (CW // q, CH // q)), 6,
                        cv2.INPAINT_TELEA)
    filled = cv2.GaussianBlur(cv2.resize(small, (CW, CH), interpolation=cv2.INTER_CUBIC), (0, 0), 3)
    h3 = cv2.merge([hole] * 3)
    bg = cv2.add(cv2.multiply(im, cv2.bitwise_not(h3), scale=1 / 255), cv2.multiply(filled, h3, scale=1 / 255))
    alpha = cv2.GaussianBlur(mask, (0, 0), 1.2)
    ys, xs = np.nonzero(mask > 128)
    out.update(bg=bg, fg=np.dstack([im, alpha]),
               anchor=(float(np.median(xs)), float(np.percentile(ys, 97))))
    return out


def _talk_envelope(audio, lead, frames):
    """0..1 loudness of the narration per video frame (characters bob a bit more while it speaks)."""
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", str(audio), "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    a = np.frombuffer(pcm, np.int16).astype(np.float32)
    hop = 8000 // FPS
    n = len(a) // hop
    rms = np.sqrt((a[:n * hop].reshape(n, hop) ** 2).mean(1)) if n else np.zeros(1)
    rms = np.clip(rms / (np.percentile(rms, 95) + 1e-6), 0, 1)
    k = np.ones(5) / 5
    rms = np.convolve(rms, k, "same")
    env = np.zeros(frames, np.float32)
    off = int(round(lead * FPS))
    m = max(0, min(len(rms), frames - off))
    env[off:off + m] = rms[:m]
    return env


def _camera(kind, p):
    """zoom z and canvas centre (cx, cy) for progress p in 0..1; 4 gentle moves like video._motion."""
    e = 0.5 - 0.5 * math.cos(math.pi * p)          # ease in/out
    if kind == 0:
        z, fx = 1.0 + 0.10 * e, 0.5
    elif kind == 1:
        z, fx = 1.10 - 0.10 * e, 0.5
    elif kind == 2:
        z, fx = 1.06, 0.15 + 0.7 * e
    else:
        z, fx = 1.06, 0.85 - 0.7 * e
    s = W / CW * z
    hw, hh = W / 2 / s, H / 2 / s
    cx = hw + (CW - 2 * hw) * fx
    cy = CH / 2
    return s, cx, max(hh, min(CH - hh, cy))


class Sparkles:
    def __init__(self, seed, night):
        r = np.random.default_rng(seed)
        self.n = 26 if night else 18
        self.x, self.y = r.uniform(0, W, self.n), r.uniform(0, H, self.n)
        self.vx, self.vy = r.uniform(-12, 12, self.n), r.uniform(-28, -8, self.n)
        self.ph, self.sz = r.uniform(0, 6.3, self.n), r.uniform(2.0, 4.5, self.n)
        self.col = (90, 255, 230) if night else (200, 245, 255)      # BGR: fireflies / soft light motes
        self.gain = 1.0 if night else 0.55

    def draw(self, frame, t):
        cv2 = _cv()
        q = 4
        layer = np.zeros((H // q, W // q, 3), np.uint8)
        x = (self.x + self.vx * t + 20 * np.sin(t * 0.7 + self.ph)) % W
        y = (self.y + self.vy * t) % H
        tw = 0.5 + 0.5 * np.sin(t * 2.2 + self.ph * 3)
        for i in range(self.n):
            c = tuple(int(v * tw[i] * self.gain) for v in self.col)
            cv2.circle(layer, (int(x[i] / q), int(y[i] / q)), max(1, int(self.sz[i] / q * 2)), c, -1, cv2.LINE_AA)
        glow = cv2.GaussianBlur(layer, (0, 0), 2.2)
        return cv2.add(frame, cv2.resize(cv2.add(glow, layer), (W, H), interpolation=cv2.INTER_LINEAR))


def render_shot(sh, kind, p, t, talk, seed):
    cv2 = _cv()
    s, cx, cy = _camera(kind, p)
    M = np.float32([[s, 0, W / 2 - s * cx], [0, s, H / 2 - s * cy]])
    frame = cv2.warpAffine(sh["bg"], M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    if sh["fg"] is not None:
        ax, ay = sh["anchor"]
        w1 = 2 * math.pi / (2.8 + seed % 3 * 0.3)
        breathe = 0.010 * math.sin(w1 * t)
        bob = 0.018 * talk * (0.5 + 0.5 * math.sin(t * 2 * math.pi * 3.2))
        sy, sx = 1 + breathe + bob, 1 - 0.4 * breathe
        th = math.radians(0.9 * math.sin(2 * math.pi * t / (3.6 + seed % 2)) + 0.6 * talk * math.sin(t * 9))
        c, sn = math.cos(th), math.sin(th)
        A = np.array([[c * sx, -sn * sy], [sn * sx, c * sy]])          # rotate+squash around the feet
        local = np.hstack([A, (np.array([ax, ay]) - A @ np.array([ax, ay]))[:, None]])
        # nearer layer: moves 35% more than the scenery when the camera pans/zooms (parallax)
        pz = 1 + 0.35 * (s / (W / CW) - 1)
        sf = W / CW * pz
        par_cx = CW / 2 + (cx - CW / 2) * 1.35
        cam = np.array([[sf, 0, W / 2 - sf * par_cx], [0, sf, H / 2 - sf * cy], [0, 0, 1]])
        Mf = (cam @ np.vstack([local, [0, 0, 1]]))[:2].astype(np.float32)
        fg = cv2.warpAffine(sh["fg"], Mf, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        a = cv2.merge([fg[:, :, 3]] * 3)
        frame = cv2.add(cv2.multiply(frame, cv2.bitwise_not(a), scale=1 / 255),
                        cv2.multiply(fg[:, :, :3], a, scale=1 / 255))
    return frame


def scene_clip(i, images, audio, out, lead, tail, xf):
    cv2 = _cv()
    images = [images] if isinstance(images, (str, Path)) else list(images)
    dur = lead + media_duration(audio) + tail
    k = len(images)
    seg = dur / k
    shots = [prepare(p) for p in images]
    total = int(round(dur * FPS))
    talk = _talk_envelope(audio, lead, total)
    sparks = Sparkles(i * 7 + 1, shots[0]["night"])
    vf = f"fade=t=in:st=0:d=0.35,fade=t=out:st={dur - 0.35:.2f}:d=0.35,format=yuv420p"
    af = (f"adelay={int(lead * 1000)}|{int(lead * 1000)},apad,atrim=0:{dur:.2f},aresample=44100,"
          f"aformat=channel_layouts=stereo")
    enc = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                            "-r", str(FPS), "-i", "-", "-i", str(audio), "-vf", vf, "-af", af,
                            "-map", "0:v", "-map", "1:a", "-frames:v", str(total), "-c:v", "libx264",
                            "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "160k", str(out)],
                           stdin=subprocess.PIPE)
    for f in range(total):
        t = f / FPS
        j = min(int(t // seg), k - 1)
        L = seg + (xf if j < k - 1 else 0)
        frame = render_shot(shots[j], (i + j) % 4, min(1, (t - j * seg) / L), t, float(talk[f]), i + j)
        if j > 0 and t - j * seg < xf:      # crossfade from the previous shot
            Lp = seg + xf
            prev = render_shot(shots[j - 1], (i + j - 1) % 4, min(1, (t - (j - 1) * seg) / Lp), t, float(talk[f]),
                               i + j - 1)
            w = (t - j * seg) / xf
            frame = cv2.addWeighted(frame, w, prev, 1 - w, 0)
        frame = sparks.draw(frame, t)
        enc.stdin.write(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB).tobytes())
    enc.stdin.close()
    if enc.wait() != 0:
        raise RuntimeError("ffmpeg (animate) failed")
    return dur
