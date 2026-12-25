"""Channel art for Kahani4U (same style as KahaniManch4U): AI scenery + AI round logo, then text with Pillow.

    python app/brand.py   ->  assets/banner.png (2560x1440), assets/logo.png (800x800), assets/watermark.png (150x150)
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

import imagegen
from common import ROOT, get_logger, load_config

log = get_logger()
A = ROOT / "assets"
FONTS = A / "fonts"
GOLD, CREAM, MAROON = (255, 196, 64), (255, 246, 230), (88, 28, 38)

STYLE = ("Cinematic, warm, emotional digital painting with realistic light, like a poster of an Indian family drama "
         "film. No text, no letters, no logos, no watermark.")
BG = (f"{STYLE}\nVery wide landscape: a peaceful North Indian small town at golden dusk. An old two-storey haveli "
      "with warm glowing windows on the left, a courtyard with a tulsi plant and small clay diyas glowing, a neem tree, "
      "rooftops and a temple spire far away, soft orange, pink and purple sky with a few early stars. "
      "No people. The centre of the picture is calm open sky (space for a title).")
LOGO = (f"{STYLE}\nCircular emblem picture, centred composition: a loving Indian family sitting close together on a "
        "wooden charpai in a lamp-lit courtyard at night — a grandmother with silver hair in a simple saree, a father, "
        "a mother and a small child — the grandmother is telling a story, everyone smiling warmly, a glowing brass "
        "lantern and diyas, soft golden bokeh. Faces clearly visible, warm colours.")


def font(name, size, weight=None):
    f = ImageFont.truetype(str(FONTS / name), size)
    if weight:
        try:
            f.set_variation_by_axes([weight])
        except Exception:
            pass
    return f


def circle(im, size, ring=14):
    im = im.convert("RGB").resize((size, size), Image.LANCZOS)
    out = Image.new("RGBA", (size + 2 * ring, size + 2 * ring), (0, 0, 0, 0))
    d = ImageDraw.Draw(out)
    d.ellipse((0, 0, size + 2 * ring - 1, size + 2 * ring - 1), fill=GOLD + (255,))
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).ellipse((0, 0, size - 1, size - 1), fill=255)
    out.paste(im, (ring, ring), m)
    return out


def pill(d, x, y, text, f, bg):
    w = d.textlength(text, font=f)
    d.rounded_rectangle((x, y, x + w + 56, y + 78), radius=39, fill=bg, outline=CREAM, width=3)
    d.text((x + 28, y + 6), text, font=f, fill=CREAM)
    return x + w + 56


def logo_final(art):
    """800x800 profile picture: the family art in a gold ring with a 'Kahani4U' band."""
    L = 800
    base = Image.new("RGB", (L, L), MAROON)
    c = circle(art, L - 40, ring=20)
    base.paste(c, (0, 0), c)
    d = ImageDraw.Draw(base)
    d.rounded_rectangle((90, 540, L - 90, 680), radius=40, fill=MAROON, outline=GOLD, width=6)
    f = font("Baloo2.ttf", 112, 800)
    w1, w2 = d.textlength("Kahani", font=f), d.textlength("4U", font=f)
    x = (L - w1 - w2) / 2
    d.text((x, 532), "Kahani", font=f, fill=CREAM, stroke_width=3, stroke_fill=(50, 15, 20))
    d.text((x + w1, 532), "4U", font=f, fill=GOLD, stroke_width=3, stroke_fill=(50, 15, 20))
    return base


def banner(bg, logo):
    W, H = 2560, 1440
    im = bg.convert("RGB").resize((W, H), Image.LANCZOS)
    shade = Image.new("L", (W, H), 0)
    ImageDraw.Draw(shade).rounded_rectangle((470, 470, W - 470, H - 470), radius=60, fill=200)
    dark = Image.new("RGB", (W, H), (40, 12, 20))
    im = Image.composite(dark, im, shade.filter(ImageFilter.GaussianBlur(6)).point(lambda v: int(v * 0.82)))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((470, 470, W - 470, H - 470), radius=60, outline=GOLD, width=6)
    lg = circle(logo, 380, ring=12)
    im.paste(lg, (520, H // 2 - lg.height // 2), lg)
    x0 = 960
    f = font("Baloo2.ttf", 168, 800)
    d.text((x0, 488), "Kahani", font=f, fill=CREAM, stroke_width=4, stroke_fill=(40, 10, 15))
    d.text((x0 + d.textlength("Kahani", font=f), 488), "4U", font=f, fill=GOLD, stroke_width=4,
           stroke_fill=(40, 10, 15))
    d.text((x0 + 6, 690), "दिल को छू जाने वाली कहानियाँ", font=font("Mukta-ExtraBold.ttf", 72), fill=CREAM)
    fp = font("Mukta-Bold.ttf", 44)
    x = pill(d, x0, 808, "परिवार की कहानियाँ", fp, (46, 125, 80))
    x = pill(d, x + 24, 808, "रिश्तों की कहानियाँ", fp, (196, 98, 30))
    pill(d, x + 24, 808, "रोज़ नई कहानी", fp, (176, 40, 52))
    return im


def main():
    cfg = load_config()
    raw_bg, raw_logo = A / "banner_art.png", A / "logo_art.png"
    if not raw_bg.exists():
        imagegen.generate(cfg, BG, raw_bg, w=1920, h=1080, log=log)
    if not raw_logo.exists():
        imagegen.generate(cfg, LOGO, raw_logo, w=1024, h=1024, log=log)
    logo = logo_final(Image.open(raw_logo))
    logo.save(A / "logo.png")
    banner(Image.open(raw_bg), Image.open(raw_logo)).save(A / "banner.png")
    wm = logo.resize((150, 150), Image.LANCZOS).convert("RGBA")
    m = Image.new("L", (150, 150), 0)
    ImageDraw.Draw(m).ellipse((0, 0, 149, 149), fill=255)
    wm.putalpha(m)
    wm.save(A / "watermark.png")
    log.info("✅ banner.png, logo.png, watermark.png बने")


if __name__ == "__main__":
    main()
