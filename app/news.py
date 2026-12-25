"""Daily evening news round-up for Kahani4U ("आज की बड़ी खबरें").

news/<YYYY-MM-DD>.json is written each evening by the owner's scheduled Claude task from reputable sources
(own words, neutral, every item with its source). This file turns it into a video made only of designed news cards
(no AI pictures of real people or real events) with a news-reader voice, and uploads it.

    python app/news.py 2026-12-25 [private]
"""
import json
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

import tts
import video
from common import OUTPUT, ROOT, get_logger, load_config, media_duration, run_ffmpeg

log = get_logger()
W, H = 1920, 1080
FONTS = ROOT / "assets" / "fonts"
NEWS = ROOT / "news"
VOICE = ("hi-IN-MadhurNeural", "+4%", "-2Hz")
RED, NAVY, GOLD, WHITE = (204, 24, 40), (12, 22, 48), (255, 196, 64), (250, 250, 250)
CAT = {"देश": (204, 60, 40), "दुनिया": (30, 110, 200), "खेल": (30, 150, 80), "मौसम": (0, 150, 170),
       "बिज़नेस": (200, 130, 20), "टेक": (120, 70, 190), "काम की बात": (180, 40, 120)}
ENC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "25",
       "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2"]


def font(name, size, weight=None):
    f = ImageFont.truetype(str(FONTS / name), size)
    if weight:
        try:
            f.set_variation_by_axes([weight])
        except Exception:
            pass
    return f


def wrap(d, text, f, width):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if d.textlength(t, font=f) <= width:
            cur = t
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def base(date_hi, accent=RED):
    im = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(im)
    for y in range(H):  # soft vertical gradient
        t = y / H
        d.line([(0, y), (W, y)], fill=(int(12 + 18 * t), int(22 + 20 * t), int(48 + 40 * t)))
    glow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(glow).ellipse((W - 900, -400, W + 400, 700), fill=90)
    im = Image.composite(Image.new("RGB", (W, H), accent), im, glow.filter(ImageFilter.GaussianBlur(160)))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, W, 120), fill=RED)
    d.text((60, 14), "आज की बड़ी खबरें", font=font("Mukta-ExtraBold.ttf", 70), fill=WHITE)
    f = font("Mukta-Bold.ttf", 44)
    d.text((W - 60 - d.textlength(date_hi, font=f), 32), date_hi, font=f, fill=WHITE)
    logo = ROOT / "assets" / "watermark.png"
    if logo.exists():
        lg = Image.open(logo).convert("RGBA").resize((96, 96))
        im.paste(lg, (W - 60 - int(d.textlength(date_hi, font=f)) - 120, 12), lg)
    return im


def item_card(it, n, total, date_hi, nxt=None):
    col = CAT.get(it.get("cat", "देश"), RED)
    im = base(date_hi, col)
    d = ImageDraw.Draw(im)
    fc = font("Mukta-ExtraBold.ttf", 46)
    chip = it.get("cat", "देश")
    cw = d.textlength(chip, font=fc)
    d.rounded_rectangle((80, 170, 80 + cw + 60, 246), radius=38, fill=col)
    d.text((110, 172), chip, font=fc, fill=WHITE)
    cnt = f"{n}/{total}"
    d.text((W - 80 - d.textlength(cnt, font=fc), 172), cnt, font=fc, fill=GOLD)
    fh = font("Mukta-ExtraBold.ttf", 82)
    y = 290
    for line in wrap(d, it["headline"], fh, W - 160)[:3]:
        d.text((80, y), line, font=fh, fill=WHITE)
        y += 104
    d.rectangle((80, y + 14, 380, y + 22), fill=col)
    y += 60
    fp = font("Mukta-Bold.ttf", 50)
    for p in it.get("points", [])[:3]:
        lines = wrap(d, p, fp, W - 250)[:2]
        d.ellipse((90, y + 26, 112, y + 48), fill=GOLD)
        for line in lines:
            d.text((140, y), line, font=fp, fill=(225, 232, 245))
            y += 66
        y += 18
    src = "स्रोत: " + it.get("source", "")
    d.text((80, H - 190), src, font=font("Mukta-Bold.ttf", 36), fill=(170, 185, 210))
    if nxt:  # ticker with the next headline
        d.rectangle((0, H - 110, W, H), fill=(245, 245, 245))
        d.rectangle((0, H - 110, 220, H), fill=RED)
        d.text((40, H - 100), "आगे", font=font("Mukta-ExtraBold.ttf", 56), fill=WHITE)
        ft = font("Mukta-Bold.ttf", 46)
        t = nxt if d.textlength(nxt, font=ft) < W - 300 else wrap(d, nxt, ft, W - 340)[0] + " …"
        d.text((260, H - 96), t, font=ft, fill=NAVY)
    return im


def title_card(q, big, lines):
    im = base(q["date_hi"])
    d = ImageDraw.Draw(im)
    fb = font("Baloo2.ttf", 150, 800)
    y = 300
    for line in wrap(d, big, fb, W - 200):
        d.text(((W - d.textlength(line, font=fb)) / 2, y), line, font=fb, fill=GOLD, stroke_width=4,
               stroke_fill=(40, 10, 10))
        y += 170
    fl = font("Mukta-Bold.ttf", 58)
    y += 30
    for line in lines:
        d.text(((W - d.textlength(line, font=fl)) / 2, y), line, font=fl, fill=WHITE)
        y += 84
    return im


def thumbnail(q, path):
    im = base(q["date_hi"]).resize((1280, 720))
    d = ImageDraw.Draw(im)
    n = len(q["items"])
    f1 = font("Baloo2.ttf", 120, 800)
    d.text((50, 110), f"आज की {n}", font=f1, fill=WHITE, stroke_width=5, stroke_fill=(0, 0, 0))
    d.text((50, 250), "बड़ी खबरें", font=f1, fill=GOLD, stroke_width=5, stroke_fill=(0, 0, 0))
    d.rounded_rectangle((50, 420, 1230, 650), radius=26, fill=RED)
    fh = font("Mukta-ExtraBold.ttf", 58)
    y = 438
    for line in wrap(d, q.get("thumb_text") or q["items"][0]["headline"], fh, 1130)[:3]:
        d.text((80, y), line, font=fh, fill=WHITE)
        y += 70
    im.save(path, quality=90)


def still(img, audio, out, pad=0.6):
    dur = media_duration(audio) + pad + 0.2
    run_ffmpeg(["-loop", "1", "-i", img, "-i", audio, "-filter_complex",
                f"[0:v]format=yuv420p[v];[1:a]adelay=200|200,apad,atrim=0:{dur:.2f},aresample=44100,"
                f"aformat=channel_layouts=stereo[a]", "-map", "[v]", "-map", "[a]", "-t", f"{dur:.2f}", *ENC, out])
    return out


def say(text, path, cfg):
    if not Path(path).exists():
        tts._say(tts.speakable(text), *VOICE, path, cfg, log)


def make(date, cfg):
    q = json.loads((NEWS / f"{date}.json").read_text(encoding="utf-8"))
    folder = OUTPUT / f"news_{date}"
    folder.mkdir(parents=True, exist_ok=True)
    items = q["items"]
    clips = []
    title_card(q, "आज की बड़ी खबरें", [q["date_hi"], f"{len(items)} खबरें • देश • दुनिया • खेल • बिज़नेस"]).save(folder / "intro.png")
    say(q["intro"], folder / "intro.mp3", cfg)
    clips.append(still(folder / "intro.png", folder / "intro.mp3", folder / "c00.mp4", pad=0.4))
    for i, it in enumerate(items, 1):
        log.info(f"  📰 {i}/{len(items)} {it['headline'][:50]}")
        nxt = items[i]["headline"] if i < len(items) else None
        item_card(it, i, len(items), q["date_hi"], nxt).save(folder / f"i{i:02d}.png")
        say(it["narration"], folder / f"i{i:02d}.mp3", cfg)
        clips.append(still(folder / f"i{i:02d}.png", folder / f"i{i:02d}.mp3", folder / f"c{i:02d}.mp4"))
    title_card(q, "कल फिर मिलेंगे", ["रोज़ शाम दिन भर की बड़ी खबरें", "Kahani4U को सब्सक्राइब करें"]).save(folder / "outro.png")
    say(q["outro"], folder / "outro.mp3", cfg)
    clips.append(still(folder / "outro.png", folder / "outro.mp3", folder / "c99.mp4", pad=1.5))
    final = folder / "final.mp4"
    news_music = ROOT / "music" / "news.mp3"
    video.pick_music = lambda _s: news_music if news_music.exists() else None
    video.assemble(clips, final, dict(cfg, music_volume=0.18), log, {"id": f"news_{date}"})
    thumb = folder / "thumbnail.jpg"
    thumbnail(q, thumb)
    log.info(f"✅ news वीडियो तैयार: {media_duration(final) / 60:.1f} मिनट")
    return final, thumb, q


def description(q):
    lines = [q.get("summary_line") or f"{q['date_hi']} की दिन भर की बड़ी खबरें, आसान हिंदी में।", ""]
    for i, it in enumerate(q["items"], 1):
        lines.append(f"{i}. {it['headline']}")
    lines += ["", "स्रोत (Sources):"]
    seen = set()
    for it in q["items"]:
        for u in it.get("urls", []) or ([it["url"]] if it.get("url") else []):
            if u not in seen:
                seen.add(u)
                lines.append(f"• {it.get('source', '')}: {u}")
    lines += ["", "यह वीडियो ऊपर दिए गए स्रोतों की खबरों का हमारे अपने शब्दों में सार है; आवाज़ AI की है। "
              "गलती दिखे तो कमेंट में बताएँ, हम सुधारेंगे।",
              "👉 कमेंट में बताइए: आज की कौन-सी खबर आपको सबसे ज़रूरी लगी?",
              "Kahani4U पर रोज़ शाम दिन भर की खबरें और रोज़ नई कहानियाँ। Subscribe ज़रूर करें।", "",
              "#news #hindinews #आजकीखबरें #breakingnews #Kahani4U"]
    return "\n".join(lines)[:4900]


def publish(date, privacy="public"):
    from main import check_channel, load_state, save_state
    from youtube import upload
    cfg, state = load_config(), load_state()
    if date in state.setdefault("news", {}):
        log.info(f"{date} की खबरें पहले ही अपलोड हो चुकी हैं")
        return 0
    check_channel(cfg)
    final, thumb, q = make(date, cfg)
    meta = {"yt_title": q.get("yt_title") or f"आज की बड़ी खबरें | {q['date_hi']} | Hindi News | Kahani4U",
            "yt_description": description(q),
            "yt_tags": q.get("yt_tags") or ["hindi news", "aaj ki taza khabar", "आज की बड़ी खबरें", "news today",
                                            "breaking news hindi", "India news", "world news hindi", "Kahani4U"]}
    vid, real, pl = upload(final, thumb, None, meta, dict(cfg, yt_category="25"), state, log,
                           ["रोज़ की खबरें | Kahani4U"] if privacy == "public" else [], privacy_status=privacy)
    state["news"][date] = {"video_id": vid, "privacy": real,
                           "made": time.strftime("%Y-%m-%d %H:%M", time.gmtime(time.time() + 5.5 * 3600))}
    save_state(state)
    return 0


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else time.strftime("%Y-%m-%d", time.gmtime(time.time() + 5.5 * 3600))
    sys.exit(publish(d, sys.argv[2] if len(sys.argv) > 2 else "public"))
