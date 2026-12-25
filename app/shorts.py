"""Kahani4U: a vertical YouTube Short from the start of each story (no new pictures: it reuses the scene clips).

Layout (1080x1920): blurred, darkened copy of the video as the background, the 16:9 video in the middle,
the story title on top and "पूरी कहानी चैनल पर" below, then a 3-second end card.
"""
import json
from pathlib import Path

from common import MUSIC, ROOT, media_duration, run_ffmpeg

FONTS = ROOT / "assets" / "fonts"
W, H = 1080, 1920
MAX_SECONDS = 58


def _font(name, size):
    from PIL import ImageFont
    f = ImageFont.truetype(str(FONTS / name), size, layout_engine=ImageFont.Layout.RAQM)
    if name.startswith("Baloo2"):
        f.set_variation_by_axes([800])
    return f


def can_shape_hindi():
    try:
        from PIL import features
        return bool(features.check("raqm"))
    except Exception:
        return False


def _wrap(draw, text, font, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if draw.textlength(trial, font=font) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _plain(text):
    """Drop emoji and symbols the Hindi fonts cannot draw."""
    import unicodedata
    return "".join(ch for ch in text if unicodedata.category(ch)[0] in "LMNPZ").strip()


def overlay(title, path, hindi_ok):
    """Transparent 1080x1920 PNG with the title on top and the call to action below the video."""
    from PIL import Image, ImageDraw
    title = _plain(title)
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if hindi_ok:
        ft = _font("Baloo2.ttf", 92)
        lines = _wrap(d, title, ft, W - 120)[:3]
        y = 330 - 55 * len(lines)
        for line in lines:
            w = d.textlength(line, font=ft)
            d.text(((W - w) / 2, y), line, font=ft, fill=(255, 214, 40), stroke_width=6, stroke_fill=(40, 20, 70))
            y += 112
        fc = _font("Mukta-ExtraBold.ttf", 62)
        cta = "पूरी कहानी चैनल पर देखें"
        w = d.textlength(cta, font=fc)
        x0, y0 = (W - w) / 2 - 40, 1420
        d.rounded_rectangle((x0, y0, x0 + w + 80, y0 + 110), radius=55, fill=(220, 40, 60, 235))
        d.text((x0 + 40, y0 + 12), cta, font=fc, fill=(255, 255, 255))
        fs = _font("Mukta-Bold.ttf", 46)
        tag = "Kahani4U • दिल छू लेने वाली कहानियाँ"
        w = d.textlength(tag, font=fs)
        d.text(((W - w) / 2, 1590), tag, font=fs, fill=(255, 255, 255), stroke_width=3, stroke_fill=(0, 0, 0))
    im.save(path)


def end_card(title, path, hindi_ok, bg):
    """3-second closing frame: logo + 'subscribe' line, over a blurred story picture."""
    from PIL import Image, ImageDraw, ImageFilter
    base = Image.open(bg).convert("RGB")
    s = max(W / base.width, H / base.height)
    base = base.resize((int(base.width * s) + 1, int(base.height * s) + 1))
    left, top = (base.width - W) // 2, (base.height - H) // 2
    base = base.crop((left, top, left + W, top + H)).filter(ImageFilter.GaussianBlur(30))
    dark = Image.new("RGB", (W, H), (20, 12, 40))
    base = Image.blend(base, dark, 0.45)
    logo = ROOT / "assets" / "watermark.png"
    if logo.exists():
        lg = Image.open(logo).convert("RGBA").resize((520, 520))
        base.paste(lg, ((W - 520) // 2, 560), lg)
    if hindi_ok:
        d = ImageDraw.Draw(base)
        f = _font("Baloo2.ttf", 84)
        for i, line in enumerate(["अगली कहानी के लिए", "Subscribe करें!"]):
            w = d.textlength(line, font=f)
            d.text(((W - w) / 2, 1160 + i * 110), line, font=f, fill=(255, 214, 40), stroke_width=5,
                   stroke_fill=(40, 20, 70))
    base.save(path, quality=92)


def pick_scenes(clips):
    """First scenes that fit in a Short (at least one)."""
    chosen, total = [], 0.0
    for c in clips:
        d = media_duration(c)
        if chosen and total + d > MAX_SECONDS - 3:
            break
        chosen.append(c)
        total += d
        if total >= 40:
            break
    return chosen, total


def make_short(folder, script, story, cfg, log):
    folder = Path(folder).resolve()
    clips = sorted(folder.glob("scene[0-9][0-9].mp4"))
    if not clips:
        return None
    chosen, total = pick_scenes(clips)
    if total > MAX_SECONDS - 3:  # one very long first scene: cut it
        total = MAX_SECONDS - 3
    hindi_ok = can_shape_hindi()
    if not hindi_ok:
        log.info("  (Short: Hindi font shaping नहीं मिली — बिना लिखावट के बना)")
    lst = folder / "short_clips.txt"
    lst.write_text("".join(f"file '{c.as_posix()}'\n" for c in chosen), encoding="utf-8")
    joined = folder / "short_joined.mp4"
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", lst, "-t", f"{total:.2f}", "-c", "copy", joined])
    ov = folder / "short_overlay.png"
    overlay(script["title"], ov, hindi_ok)
    card = folder / "short_end.jpg"
    end_card(script["title"], card, hindi_ok, folder / "scene01.png")
    body = folder / "short_body.mp4"
    fc = ("[0:v]split=2[a][b];"
          f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:3,"
          "eq=brightness=-0.12:saturation=1.1[bg];"
          f"[b]scale={W}:-2[fg];"
          "[bg][fg]overlay=(W-w)/2:(H-h)/2[v1];[v1][1:v]overlay=0:0,format=yuv420p[v]")
    run_ffmpeg(["-i", joined, "-i", ov, "-filter_complex", fc, "-map", "[v]", "-map", "0:a",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-r", "25", "-c:a", "aac", "-ar", "44100",
                "-ac", "2", "-b:a", "160k", body])
    end = folder / "short_endcard.mp4"
    run_ffmpeg(["-loop", "1", "-t", "3", "-i", card, "-f", "lavfi", "-t", "3", "-i",
                "anullsrc=channel_layout=stereo:sample_rate=44100", "-vf", "fade=t=in:st=0:d=0.4,format=yuv420p",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-r", "25", "-c:a", "aac", "-b:a", "160k",
                "-shortest", end])
    lst2 = folder / "short_parts.txt"
    lst2.write_text(f"file '{body.as_posix()}'\nfile '{end.as_posix()}'\n", encoding="utf-8")
    nomusic = folder / "short_nomusic.mp4"
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", lst2, "-c", "copy", nomusic])
    out = folder / "short.mp4"
    from video import pick_music
    track = pick_music(story)
    if track:
        dur = media_duration(nomusic)
        fc = (f"[0:a]asplit=2[nar][key];[1:a]volume={cfg['music_volume']},afade=t=in:st=0:d=1,"
              f"afade=t=out:st={max(dur - 2, 0):.2f}:d=2[m];"
              "[m][key]sidechaincompress=threshold=0.02:ratio=5:attack=30:release=500[md];"
              "[nar][md]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]")
        run_ffmpeg(["-i", nomusic, "-stream_loop", "-1", "-i", track, "-filter_complex", fc, "-map", "0:v",
                    "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-shortest", out])
    else:
        nomusic.replace(out)
    for p in (joined, body, end, nomusic, lst, lst2):
        Path(p).unlink(missing_ok=True)
    log.info(f"  📱 Short तैयार ({media_duration(out):.0f} सेकंड)")
    return out


def make_short_from_final(final, thumb, title, folder, log, seconds=50):
    """Short from an already-finished video (music already mixed in): its first ~50 s + end card."""
    folder = Path(folder).resolve()
    hindi_ok = can_shape_hindi()
    ov = folder / "short_overlay.png"
    overlay(title, ov, hindi_ok)
    card = folder / "short_end.jpg"
    end_card(title, card, hindi_ok, thumb)
    body = folder / "short_body.mp4"
    fc = ("[0:v]split=2[a][b];"
          f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:3,"
          "eq=brightness=-0.12:saturation=1.1[bg];"
          f"[b]scale={W}:-2[fg];"
          "[bg][fg]overlay=(W-w)/2:(H-h)/2[v1];[v1][1:v]overlay=0:0,format=yuv420p[v];"
          f"[0:a]afade=t=out:st={seconds - 1.2}:d=1.2[a]")
    run_ffmpeg(["-t", str(seconds), "-i", final, "-i", ov, "-filter_complex", fc, "-map", "[v]", "-map", "[a]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-r", "25", "-c:a", "aac", "-ar", "44100",
                "-ac", "2", "-b:a", "160k", body])
    end = folder / "short_endcard.mp4"
    run_ffmpeg(["-loop", "1", "-t", "3", "-i", card, "-f", "lavfi", "-t", "3", "-i",
                "anullsrc=channel_layout=stereo:sample_rate=44100", "-vf", "fade=t=in:st=0:d=0.4,format=yuv420p",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-r", "25", "-c:a", "aac", "-b:a", "160k",
                "-shortest", end])
    lst = folder / "short_parts.txt"
    lst.write_text(f"file '{body.as_posix()}'\nfile '{end.as_posix()}'\n", encoding="utf-8")
    out = folder / "short.mp4"
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", out])
    for p in (body, end, lst):
        Path(p).unlink(missing_ok=True)
    log.info(f"  📱 Short तैयार ({media_duration(out):.0f} सेकंड)")
    return out


def short_meta(script, full_video_id):
    title = script["title"].strip()
    yt_title = f"{title} #Shorts #हिंदीकहानी #familystory"[:100]
    link = f"https://youtu.be/{full_video_id}" if full_video_id else "Kahani4U चैनल पर"
    desc = (f"पूरी कहानी देखें 👉 {link}\n\n" + script.get("yt_description", "")).strip()
    tags = list(dict.fromkeys(["Shorts", "हिंदी कहानी", "hindi kahani"] + script.get("yt_tags", [])))[:20]
    return {"yt_title": yt_title, "yt_description": desc, "yt_tags": tags, "title": title}


if __name__ == "__main__":  # quick local test: python app/shorts.py output/s007
    import sys
    from common import get_logger, load_config, load_stories
    log = get_logger()
    f = Path(sys.argv[1])
    sc = json.loads((f / "script.json").read_text(encoding="utf-8"))
    st = {s["id"]: s for s in load_stories()}[f.name]
    make_short(f, sc, st, load_config(), log)
