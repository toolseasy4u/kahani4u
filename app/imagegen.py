"""Cartoon pictures with Cloudflare Workers AI (free daily allowance).
FLUX.2 klein takes up to 4 reference pictures, which keeps the recurring characters looking the same."""
import base64
import hashlib
import io
import time
import random
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

from common import REFS, QuotaExceeded, is_cf_quota_error, retry

W, H = 1280, 720
FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansDevanagari-Bold.ttf",
    "/usr/share/fonts/truetype/lohit-devanagari/Lohit-Devanagari.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
]


def _url(cfg, model):
    return f"https://api.cloudflare.com/client/v4/accounts/{cfg['cf_account_id']}/ai/run/{model}"


def _decode(resp):
    if resp.status_code != 200:
        if is_cf_quota_error(resp.text):
            raise QuotaExceeded(resp.text[:200])
        raise RuntimeError(f"image {resp.status_code}: {resp.text[:300]}")
    if resp.headers.get("content-type", "").startswith("image/"):
        return resp.content
    data = resp.json()
    img = (data.get("result") or {}).get("image") or data.get("image")
    if not img:
        raise RuntimeError(f"no image in response: {str(data)[:300]}")
    return base64.b64decode(img)


def _klein(cfg, prompt, refs, w, h, seed):
    files = {"prompt": (None, prompt[:2000]), "width": (None, str(w)), "height": (None, str(h)),
             "seed": (None, str(seed))}
    for i, ref in enumerate(refs[:4]):
        im = Image.open(ref).convert("RGB")
        im.thumbnail((500, 500))  # references must be smaller than 512x512
        buf = io.BytesIO()
        im.save(buf, "PNG")
        files[f"input_image_{i}"] = (f"ref{i}.png", buf.getvalue(), "image/png")
    r = requests.post(_url(cfg, cfg["image_model"]), headers={"Authorization": f"Bearer {cfg['cf_api_token']}"},
                      files=files, timeout=180)
    return _decode(r)


def _schnell(cfg, prompt, seed):
    r = requests.post(_url(cfg, cfg["fallback_image_model"]),
                      headers={"Authorization": f"Bearer {cfg['cf_api_token']}"},
                      json={"prompt": prompt[:2000], "steps": 8}, timeout=180)  # this model rejects "seed"
    return _decode(r)


_waited = [0.0]  # minutes spent this run waiting for Cloudflare's free neurons to come back


def _gentle(prompt):
    """Softer wording for a prompt that Cloudflare's safety filter flagged (code 3030)."""
    import re
    soft = re.sub(r"\b(fight\w*|attack\w*|scar\w*|afraid|fear\w*|cry\w*|tears?|angry|anger|demon\w*|asura\w*|"
                  r"serpent|snake|crocodile|fire|flames?|blood|weapon\w*|bow|arrow\w*|mace|sword|poison\w*|"
                  r"stranger|dark\w*|night)\b", "", prompt, flags=re.I)
    return "Cute, gentle, happy children's storybook illustration. " + soft


def _with_quota_wait(fn, cfg, log):
    """Cloudflare's free allocation behaves like a rolling 24 h window (20 Dec 2026: blocked at 19:11 IST,
    fine at 21:00 IST after the previous evening's run). Wait a little for it to come back before giving up."""
    while True:
        try:
            return fn()
        except QuotaExceeded:
            limit = cfg.get("quota_wait_minutes", 30)
            if _waited[0] >= limit:
                raise
            if log:
                log.info(f"  ⏳ Cloudflare limit अभी भरी है — 3 मिनट रुककर फिर कोशिश ({int(_waited[0])}/{limit} मिनट)")
            time.sleep(180)
            _waited[0] += 3


def generate(cfg, prompt, path, refs=(), w=W, h=H, log=None, salt=""):
    seed = int(hashlib.md5((str(path) + salt).encode()).hexdigest()[:7], 16)

    def make():
        try:
            return retry(lambda: _klein(cfg, prompt, list(refs), w, h, seed), tries=2, log=log, what="image")
        except QuotaExceeded:
            raise
        except Exception as e:
            flagged = "3030" in str(e) or "flagged" in str(e)
            if log:
                log.info("  FLUX.2 नहीं चला, " + ("नरम शब्दों के साथ " if flagged else "") + "FLUX.1 schnell से बना रहे हैं")
            return retry(lambda: _schnell(cfg, _gentle(prompt) if flagged else prompt, seed), log=log,
                         what="image (fallback)")
    try:
        raw = _with_quota_wait(make, cfg, log)
    except QuotaExceeded:
        raise
    except Exception:
        # never lose the whole video for one picture: reuse the newest picture already made for this video
        done = sorted((p for p in Path(path).parent.glob("*.png") if p != Path(path)), key=lambda p: p.stat().st_mtime)
        if not done:
            raise
        if log:
            log.info(f"  ⚠️  ये तस्वीर नहीं बनी — पिछली तस्वीर दोबारा लगा रहे हैं ({done[-1].name})")
        im = Image.open(done[-1]).convert("RGB")
        ImageOps.fit(im, (w, h), Image.LANCZOS).save(path)
        return
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    ImageOps.fit(im, (w, h), Image.LANCZOS).save(path)

# ---------- AI check of gods' pictures (dharmik videos) ----------
DEITIES = {"shiv", "parvati", "ganesh", "kartikeya", "krishna", "krishna_raja", "hanuman", "ram", "sita",
           "lakshman", "vishnu", "lakshmi", "brahma", "saraswati", "durga", "narad", "balram", "radha", "chandra"}


def _vision(cfg, image_path, question):
    """Ask Cloudflare's vision model about a picture. Returns the answer text (raises on API errors)."""
    import json as _json
    im = Image.open(image_path).convert("RGB")
    im.thumbnail((1024, 1024))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    data_url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    body = {"messages": [{"role": "user", "content": [
        {"type": "text", "text": question},
        {"type": "image_url", "image_url": {"url": data_url}}]}], "max_tokens": 2500, "temperature": 0}
    import os
    models = os.environ.get("KCS_VISION_MODELS", "").split(",") if os.environ.get("KCS_VISION_MODELS") else \
        [cfg.get("vision_model", "@cf/meta/llama-4-scout-17b-16e-instruct")] + cfg.get("vision_fallbacks", [])
    err = None
    for m in [x for x in models if x]:  # Llama-4 Scout timed out again and again on 24 Dec -> try the next model
        try:
            r = requests.post(_url(cfg, m), headers={"Authorization": f"Bearer {cfg['cf_api_token']}"},
                              json=body, timeout=180)
        except requests.RequestException as e:
            err = RuntimeError(f"vision {m}: {e}")
            continue
        if r.status_code == 200:
            break
        if is_cf_quota_error(r.text):
            raise QuotaExceeded(r.text[:200])
        err = RuntimeError(f"vision {r.status_code} {m.split('/')[-1]}: {r.text[:300]}")
    else:
        raise err or RuntimeError("vision: no model")
    res = r.json().get("result") or {}
    out = res.get("response")
    if isinstance(out, (dict, list)):
        out = _json.dumps(out)
    return str(out or "")


def check_deities(cfg, image_path, ids, cast, log=None, guest=False):
    """(ok, reason). Strict (godcheck.py): raises godcheck.CheckUnavailable when the picture cannot be checked."""
    import godcheck
    if not cfg.get("vision_check", True) or cfg.get("mock_mode"):
        return True, ""

    def ask(q):
        try:
            return retry(lambda: _vision(cfg, image_path, q), tries=3, log=log, what="AI check")
        except QuotaExceeded:
            raise
        except Exception as e:
            raise godcheck.CheckUnavailable(str(e)[:200])
    return _with_quota_wait(lambda: godcheck.check(ask, ids, guest), cfg, log)


def generate_checked(cfg, prompt, path, refs, ids, cast, log, tries=3, w=W, h=H, guest=False, salt=""):
    """generate() + strict check, drawn again (new seed) up to `tries` times. A wrong picture is always deleted:
    returns True with the picture at `path`, or False with no file there."""
    path = Path(path)
    draft = path.with_suffix(".draft.png")  # so a crash can never leave an unchecked picture at `path`
    for t in range(tries):
        generate(cfg, prompt if t == 0 else prompt + "\nIMPORTANT: draw each deity exactly with the traditional "
                 "features in the description, each one only once.", draft, refs=refs, w=w, h=h, log=log,
                 salt=f"{salt}v{t}" if t or salt else "")
        try:
            ok, why = check_deities(cfg, draft, ids, cast, log, guest)
        except BaseException:
            draft.unlink(missing_ok=True)
            raise
        if ok:
            draft.replace(path)
            if t and log:
                log.info(f"  ✅ AI जाँच: {t + 1}वीं तस्वीर सही बनी")
            return True
        draft.unlink(missing_ok=True)
        if log:
            log.info(f"  🔍 AI जाँच: तस्वीर गलत, हटा दी ({why})")
    return False


def ensure_character_refs(story, cfg, cast, folder, log):
    out = {}
    wanted = list(story["characters"]) + (["guest"] if story.get("guest") else [])
    for cid in wanted:
        if cid == "guest":
            path, name, look = Path(folder) / "guest_ref.png", "guest", story["guest"]
        else:
            c = cast["characters"][cid]
            path, name, look = REFS / f"{cid}.png", c["name"], c["look"]
        if not path.exists():
            log.info(f"  character reference बना रहे हैं: {name}")
            prompt = (f"{cast['art_style']}\nCharacter model sheet of ONE original character: {name} — {look}. "
                      "Full body, three-quarter view, friendly pose, plain cream background, no other characters, no text. "
                      "Keep the age and body proportions in the description: a grown-up is drawn with adult height "
                      "and an adult face, never as a small child."
                      + ("\nThis is a respectful devotional character for children: draw the traditional, correct "
                         "iconography exactly as described (keep a grown-up deity grown-up), gentle and graceful."
                         if story.get("category") == "D" and cid != "guest" else ""))
            if cfg["mock_mode"]:
                mock(path, 768, 768)
            elif story.get("category") == "D" and cid in DEITIES:
                if not generate_checked(cfg, prompt, path, [], [cid], cast, log, tries=4, w=768, h=768):
                    log.info(f"  ⚠️  {name} का सही reference नहीं बना — इस बार बिना reference के बनाएँगे")
                    continue
            else:
                generate(cfg, prompt, path, w=768, h=768, log=log)
        out[cid] = path
    return out


def describe(ids, cast, guest):
    parts = []
    for cid in ids:
        if cid == "guest":
            if guest:
                parts.append(guest)
        else:
            c = cast["characters"][cid]
            parts.append(f"{c['name']} ({c['look']})")
    return "; ".join(parts) or "only the scenery"


SHOTS = [
    "",
    "Different camera angle: a medium shot that focuses on what the characters are doing.",
    "Different camera angle: a close-up of the main character's face showing the feeling of this moment.",
    "Different camera angle: a wide shot showing the whole place around them.",
    "Different camera angle: a playful low-angle view from the ground.",
    "Different camera angle: a close-up on the most important object or detail in this moment.",
]


def _safe_picture(scene, path, story, cfg, cast, refs, log):
    """No correct picture of this moment: one deity alone, else a correct picture already made for this scene, else
    only the scenery. Never a wrong one."""
    path = Path(path)
    ids, look = scene["characters"], "\nThe background is simple and peaceful. Only this ONE character, nobody else."
    earlier = [p for p in sorted(path.parent.glob(path.stem.split("_")[0] + "*.png")) if ".draft" not in p.name]
    if earlier:
        ImageOps.fit(Image.open(earlier[-1]).convert("RGB"), (W, H), Image.LANCZOS).save(path)
        log.info("  ↩ इसी scene की सही तस्वीर दोबारा लगाई")
        return
    for cid in [c for c in ids if c != "guest"][:2]:
        prompt = (f"{cast['art_style']}\nA calm, graceful portrait of ONE character: {describe([cid], cast, None)}. "
                  f"Gentle smile, looking kindly at the viewer.{look}\nSetting: {story.get('world') or cast['world']}")
        if generate_checked(cfg, prompt, path, [refs[cid]] if cid in refs else [], [cid], cast, log, tries=2,
                            salt="solo"):
            log.info(f"  ↩ सबको साथ सही नहीं बना — सिर्फ़ {cast['characters'][cid]['hindi']} की सही तस्वीर लगाई")
            return
    prompt = (f"{cast['art_style']}\nOnly the empty, beautiful scenery of this place with flowers and soft divine "
              f"golden light. No people, no gods, no figures at all.\nSetting: {story.get('world') or cast['world']}")
    for t in range(2):
        if generate_checked(cfg, prompt, path, [], [], cast, log, tries=1, salt=f"view{t}"):
            log.info("  ↩ सिर्फ़ जगह का दृश्य लगाया")
            return
    raise RuntimeError("इस scene की कोई सही तस्वीर नहीं बनी")


def scene_image(scene, path, story, cfg, cast, refs, log, shot=0):
    if Path(path).exists():
        return
    if cfg["mock_mode"]:
        mock(path, W, H)
        return
    ids = scene["characters"]
    devout = ("\nThis is a respectful devotional story for children: draw any god or goddess with traditional, "
              "correct features, gentle and graceful, with a soft divine glow; nothing silly or disrespectful."
              if story.get("category") == "D" else "")
    # Most important first: the API only reads the first 2000 characters, so the setting goes last.
    prompt = (f"{cast['art_style']}\nScene: {scene['image_prompt']}"
              + (f"\n{SHOTS[shot % len(SHOTS)]} Same moment of the story, same characters and place." if shot else "")
              + devout
              + "\nKeep each character exactly like its reference image (same face, colours, clothes, ornaments, age "
                "and proportions in every picture); if the Scene text describes someone differently, follow the reference."
              + f"\nCharacters: {describe(ids, cast, story.get('guest'))}."
              + f"\nSetting: {story.get('world') or cast['world']}")
    r = [refs[c] for c in ids if c in refs]
    if story.get("category") == "D":  # every picture of a dharmik video is checked, also those without a listed god
        # Without a listed character the scene may still show villagers etc., so only elephant/body mistakes count.
        if not generate_checked(cfg, prompt, path, r, ids, cast, log, tries=cfg.get("dharmik_tries", 6), 
                                guest=(story.get("guest") if "guest" in ids else not ids)):
            _safe_picture(scene, path, story, cfg, cast, refs, log)
    else:
        generate(cfg, prompt, path, refs=r, log=log)


def thumbnail(script, story, folder, cfg, cast, refs, log):
    png, jpg = Path(folder) / "thumbnail.png", Path(folder) / "thumbnail.jpg"
    if jpg.exists():
        return jpg
    if cfg["mock_mode"]:
        mock(png, W, H)
    elif not png.exists():
        ids = story["characters"][:3]
        prompt = (f"{cast['art_style']}\nYouTube thumbnail for a kids story: very bright, high contrast, close-up of "
                  f"the main characters with big happy or surprised expressions, simple background, empty space at "
                  f"the top for a title. No text in the image. Idea: {script.get('thumbnail_prompt', story['plot'])}. "
                  f"Keep each character exactly like its reference image. "
                  f"Characters: {describe(ids, cast, story.get('guest'))}.")
        r = [refs[c] for c in ids if c in refs]
        if story.get("category") != "D":
            generate(cfg, prompt, png, refs=r, log=log)
        elif not generate_checked(cfg, prompt, png, r, ids, cast, log, tries=3, guest=story.get("guest")):
            good = [p for p in sorted(Path(folder).glob("scene*.png")) if ".draft" not in p.name]
            if not good:
                raise RuntimeError("thumbnail की सही तस्वीर नहीं बनी")
            log.info("  ↩ thumbnail में वीडियो की ही जाँची हुई तस्वीर लगाई")
            Image.open(good[min(2, len(good) - 1)]).convert("RGB").save(png)
    im = Image.open(png).convert("RGB")
    _title(im, story["title"])
    im.save(jpg, quality=88, optimize=True)
    return jpg



def english_title(cfg, hindi, log=None):
    """Owner 28 Dec: thumbnail text in English. Short natural English for a Hindi title/hook (kept if it fails)."""
    import re as _re
    if cfg.get("mock_mode") or not hindi:
        return hindi
    body = {"messages": [{"role": "system", "content": "You write short YouTube thumbnail text."},
                         {"role": "user", "content": "Translate this Hindi YouTube thumbnail text into short, natural, "
                          "catchy English (max 7 words, Title Case, keep Indian names and words like Dadi, Bahu, "
                          "Kanha, Ganesh Ji as they are, no quotes, no emojis, no hashtags). Reply with the English "
                          "text only.\n\n" + hindi}], "max_tokens": 40, "temperature": 0.2}
    try:
        r = requests.post(_url(cfg, cfg.get("text_model", "@cf/meta/llama-3.3-70b-instruct-fp8-fast")),
                          headers={"Authorization": f"Bearer {cfg['cf_api_token']}"}, json=body, timeout=60)
        out = ((r.json().get("result") or {}).get("response") or "").strip().strip('"').splitlines()[0].strip()
        if r.status_code == 200 and out and not _re.search(r"[\u0900-\u097F]", out) and len(out) <= 60:
            return out
    except Exception as e:  # noqa: BLE001
        if log:
            log.info(f"  (English thumbnail text नहीं बना: {str(e)[:80]})")
    return hindi

def _title(im, text):
    font_path = next((f for f in FONT_CANDIDATES if Path(f).exists()), None)
    if not font_path:
        return
    d = ImageDraw.Draw(im)
    size = 92
    while size > 40:
        font = ImageFont.truetype(font_path, size)
        if d.textlength(text, font=font) < im.width - 80:
            break
        size -= 6
    tw = d.textlength(text, font=font)
    x, y = (im.width - tw) / 2, 30
    d.text((x, y), text, font=font, fill="white", stroke_width=max(6, size // 10), stroke_fill=(40, 20, 60))


def mock(path, w, h):
    rnd = random.Random(str(path))
    im = Image.new("RGB", (w, h), (rnd.randint(150, 220), rnd.randint(200, 240), 255))
    d = ImageDraw.Draw(im)
    d.rectangle([0, int(h * 0.65), w, h], fill=(120, 190, 90))
    for _ in range(3):
        x, r = rnd.randint(60, w - 200), rnd.randint(50, 90)
        d.ellipse([x, int(h * .65) - r, x + 2 * r, int(h * .65) + r // 3], fill=(rnd.randint(150, 255), 150, 180),
                  outline="black", width=4)
    im.save(path)


if __name__ == "__main__":  # python app/imagegen.py check <image> <cast ids...>
    import sys
    from common import load_config, load_cast, get_logger
    if sys.argv[1:] == ["selftest"]:  # frames of the wrong s155 video (21 Dec 2026): does the real AI catch them?
        import json as _j
        d, right = Path(__file__).resolve().parent.parent / "data" / "checktest", 0
        tests = _j.loads((d / "list.json").read_text(encoding="utf-8"))
        for name, ids, want in tests:
            try:
                ok, why = check_deities(load_config(), d / f"{name}.jpg", ids, load_cast(), get_logger())
            except Exception as e:
                ok, why = None, str(e)[:200]
            right += ok is want
            print("✅" if ok is want else "❌", name, "->", ok, why)
        print(f"{right}/{len(tests)} सही")
    if len(sys.argv) > 3 and sys.argv[1] == "check":
        print(check_deities(load_config(), sys.argv[2], sys.argv[3:], load_cast(), get_logger()))
        print("raw:", _vision(load_config(), sys.argv[2], "Describe this picture in one sentence.")[:300])
