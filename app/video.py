"""Assemble scene images + narration into a 1080p video with gentle camera moves, music and captions."""
import os
import random
import re
from pathlib import Path

from common import MUSIC, media_duration, run_ffmpeg

FPS = 25
LEAD = 0.3   # silence before each scene's narration
TAIL = 0.7   # breathing room after it


def _motion(i, frames):
    step = 0.12 / frames
    moves = [
        (f"min(1+{step}*on,1.12)", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),               # slow zoom in
        (f"max(1.12-{step}*on,1.0)", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),             # slow zoom out
        ("1.12", f"(iw-iw/zoom)*on/{frames}", "ih/2-(ih/zoom/2)"),                         # pan left -> right
        ("1.12", f"(iw-iw/zoom)*(1-on/{frames})", "ih/2-(ih/zoom/2)"),                     # pan right -> left
    ]
    return moves[i % len(moves)]


XF = 0.4  # crossfade between shots inside one scene


def scene_clip(i, images, audio, out):
    """One scene: its narration over one or more shots, each with a gentle camera move, crossfading."""
    if Path(out).exists():
        return media_duration(out)
    if os.environ.get("KCS_ANIMATE"):  # 2.5D: characters breathe/sway on their own layer, sparkles, parallax
        import animate
        return animate.scene_clip(i, images, audio, out, LEAD, TAIL, XF)
    images = [images] if isinstance(images, (str, Path)) else list(images)
    dur = LEAD + media_duration(audio) + TAIL
    k = len(images)
    seg = dur / k
    parts, args = [], []
    for j, img in enumerate(images):
        length = seg + (XF if j < k - 1 else 0)
        frames = int(round(length * FPS))
        z, x, y = _motion(i + j, frames)
        args += ["-i", img]
        parts.append(f"[{j}:v]scale=2880:1620,zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s=1920x1080:fps={FPS},"
                     f"trim=end_frame={frames},setpts=PTS-STARTPTS,format=yuv420p[s{j}]")
    last, t = "s0", seg
    for j in range(1, k):
        parts.append(f"[{last}][s{j}]xfade=transition=fade:duration={XF}:offset={t:.3f}[x{j}]")
        last, t = f"x{j}", t + seg
    total_frames = int(round(dur * FPS))
    parts.append(f"[{last}]fade=t=in:st=0:d=0.35,fade=t=out:st={dur - 0.35:.2f}:d=0.35,format=yuv420p[v]")
    parts.append(f"[{k}:a]adelay={int(LEAD * 1000)}|{int(LEAD * 1000)},apad,atrim=0:{dur:.2f},"
                 f"aresample=44100,aformat=channel_layouts=stereo[a]")
    run_ffmpeg(args + ["-i", audio, "-filter_complex", ";".join(parts), "-map", "[v]", "-map", "[a]",
                       "-frames:v", total_frames, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                       "-c:a", "aac", "-b:a", "160k", out])
    return dur


def shots_per_scene(durations, total):
    """Spread `total` pictures over the scenes by narration length (at least 1 each)."""
    n = len(durations)
    total = max(total, n)
    whole = sum(durations) or 1
    raw = [total * d / whole for d in durations]
    k = [max(1, int(r)) for r in raw]
    order = sorted(range(n), key=lambda i: raw[i] - int(raw[i]), reverse=True)
    i = 0
    while sum(k) < total:
        k[order[i % n]] += 1
        i += 1
    while sum(k) > total:
        j = max(range(n), key=lambda i: k[i])
        k[j] -= 1
    return k


def pick_music(story):
    """Dharmik stories get music/bhakti/*, others one of music/*.mp3 (same story -> same track)."""
    folder = MUSIC / "bhakti" if story and story.get("category") == "D" else MUSIC
    tracks = sorted(p for p in folder.glob("*") if p.suffix.lower() in (".mp3", ".m4a", ".wav", ".ogg"))
    if not tracks:
        return None
    key = sum(ord(c) for c in (story or {}).get("id", "x"))
    return tracks[key % len(tracks)]


def assemble(clips, out, cfg, log, story=None):
    folder = Path(out).parent
    listfile = folder / "clips.txt"
    listfile.write_text("".join(f"file '{Path(c).as_posix()}'\n" for c in clips), encoding="utf-8")
    joined = folder / "joined.mp4"
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", listfile, "-c", "copy", joined])
    track = pick_music(story)
    if not track:
        joined.replace(out)
        log.info("  (music/ फ़ोल्डर खाली है, बिना background music के वीडियो बना)")
        return
    total = media_duration(joined)
    # music loops under the narration and ducks (gets quieter) whenever someone speaks
    fc = (f"[0:a]asplit=2[nar][key];"
          f"[1:a]volume={cfg['music_volume']},afade=t=in:st=0:d=2,afade=t=out:st={max(total - 4, 0):.2f}:d=4[m];"
          f"[m][key]sidechaincompress=threshold=0.02:ratio=5:attack=30:release=500[md];"
          f"[nar][md]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]")
    run_ffmpeg(["-i", joined, "-stream_loop", "-1", "-i", track, "-filter_complex", fc,
                "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-shortest", out])
    joined.unlink(missing_ok=True)
    log.info(f"  background music: {track.relative_to(MUSIC)}")


def _ts(t):
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(scenes, durations, path):
    """Hindi captions: each scene's sentences spread over its narration time."""
    lines, n, t0 = [], 1, 0.0
    for scene, dur in zip(scenes, durations):
        speak = max(dur - LEAD - TAIL, 0.5)
        parts = [p.strip() for p in re.split(r"(?<=[।!?\.])\s+", scene["narration"]) if p.strip()]
        total = sum(len(p) for p in parts) or 1
        t = t0 + LEAD
        for p in parts:
            d = speak * len(p) / total
            lines.append(f"{n}\n{_ts(t)} --> {_ts(t + d)}\n{p}\n")
            n += 1
            t += d
        t0 += dur
    Path(path).write_text("\n".join(lines), encoding="utf-8")
