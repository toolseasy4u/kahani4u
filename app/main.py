"""Kahani4U — daily Hindi family-drama videos for grown-ups (not made for kids).

    python app/main.py run          # make + upload the next `per_day` stories (default 2)
    python app/main.py preview <id> # make one story, upload PRIVATE
    python app/main.py check        # how many scripts are waiting

Scripts are kept ENCRYPTED in scripts/<id>.json.enc (this repo is public; key = secret SCRIPT_KEY).
Pictures: Cloudflare Workers AI. Voices: edge-tts. Nothing of the finished video is kept in this repo.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import imagegen
import tts
import video
from common import MUSIC, OUTPUT, ROOT, QuotaExceeded, get_logger, load_config, media_duration

log = get_logger()
STATE = ROOT / "state.json"
SCRIPTS = ROOT / "scripts"


def load_state():
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"done": {}}


def save_state(st):
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def ist_now():
    return time.gmtime(time.time() + 5.5 * 3600)


def decrypt(path):
    key = os.environ.get("SCRIPT_KEY", "")
    if path.suffix == ".json":
        return json.loads(path.read_text(encoding="utf-8"))
    if not key:
        raise SystemExit("❌ SCRIPT_KEY secret नहीं डला — scripts नहीं खुल सकते")
    out = subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-salt", "-pass", "env:SCRIPT_KEY",
                          "-in", str(path)], capture_output=True, check=True).stdout
    return json.loads(out.decode("utf-8"))


def all_ids():
    ids = {p.name.split(".")[0] for p in SCRIPTS.glob("*.json*")}
    return sorted(ids, key=lambda x: (len(x), x))


def script_path(sid):
    for ext in (".json.enc", ".json"):
        p = SCRIPTS / f"{sid}{ext}"
        if p.exists():
            return p
    raise FileNotFoundError(sid)


def make(spec, cfg):
    """spec = one story: id, title, characters, world, art_style, cast, script{title,scenes,thumbnail_prompt},
    yt_title, yt_description, yt_tags. Returns (final.mp4, thumbnail.jpg, captions.srt)."""
    cfg = dict(cfg)
    cast = {"art_style": spec["art_style"], "world": spec["world"], "characters": spec["cast"]}
    story = {"id": spec["id"], "title": spec["title"], "characters": spec["characters"], "world": spec["world"],
             "plot": spec["title"], "category": "DRAMA"}
    script = spec["script"]
    folder = OUTPUT / spec["id"]
    folder.mkdir(parents=True, exist_ok=True)
    imagegen.REFS = folder / "refs"          # every story has its own cast: never reuse another story's faces
    imagegen.REFS.mkdir(exist_ok=True)
    log.info(f"🎭 {spec['id']}: {spec['title']}")
    refs = imagegen.ensure_character_refs(story, cfg, cast, folder, log)
    n = len(script["scenes"])
    auds = [folder / f"scene{i:02d}.mp3" for i in range(1, n + 1)]
    for scene, aud in zip(script["scenes"], auds):
        tts.narrate(scene["narration"], aud, cfg, log, cast=cast, ids=scene["characters"])
    total_audio = sum(media_duration(a) for a in auds)
    per_video = max(cfg["images_per_video"], int(total_audio / cfg.get("seconds_per_picture", 9)))
    shots = video.shots_per_scene([media_duration(a) for a in auds], per_video)
    clips, durs = [], []
    for i, (scene, aud, k) in enumerate(zip(script["scenes"], auds, shots), 1):
        log.info(f"  🎨 scene {i}/{n} ({k} shots)")
        imgs = [folder / (f"scene{i:02d}.png" if j == 0 else f"scene{i:02d}_{j}.png") for j in range(k)]
        for j, img in enumerate(imgs):
            imagegen.scene_image(scene, img, story, cfg, cast, refs, log, shot=j)
        clip = folder / f"scene{i:02d}.mp4"
        durs.append(video.scene_clip(i - 1, imgs, aud, clip))
        clips.append(clip)
    final = folder / "final.mp4"
    calm = MUSIC / "sukoon.mp3"
    video.pick_music = lambda _story: calm if calm.exists() else None
    video.assemble(clips, final, cfg, log, story)
    srt = folder / "captions.srt"
    video.write_srt(script["scenes"], durs, srt)
    png, jpg = folder / "thumbnail.png", folder / "thumbnail.jpg"
    ids = spec["characters"][:3]
    if cfg["mock_mode"]:
        imagegen.mock(png, 1280, 720)
    else:
        imagegen.generate(cfg, f"{spec['art_style']}\nYouTube thumbnail, very dramatic, strong emotion on the faces, "
                               f"high contrast, empty space at the top for a title. Idea: {script['thumbnail_prompt']}\n"
                               f"Keep each character exactly like its reference image. Characters: "
                               f"{imagegen.describe(ids, cast, None)}.",
                          png, refs=[refs[c] for c in ids if c in refs], log=log)
    from PIL import Image
    im = Image.open(png).convert("RGB")
    imagegen._title(im, spec.get("thumb_text_en") or imagegen.english_title(cfg, spec.get("thumb_text") or script["title"], log))  # owner 28 Dec: English
    im.save(jpg, quality=88)
    t = sum(durs)
    log.info(f"✅ वीडियो तैयार: {int(t // 60)}:{int(t % 60):02d} मिनट, {sum(shots)} तस्वीरें")
    return final, jpg, srt


def check_channel(cfg):
    """Never upload family dramas to the kids channel: the token must belong to Kahani4U."""
    if cfg["mock_mode"]:
        return
    from youtube import service
    items = service(cfg).channels().list(part="snippet", mine=True).execute().get("items", [])
    names = [i["snippet"]["title"] for i in items]
    log.info(f"📺 YouTube channel: {', '.join(names) or '?'}")
    want = cfg.get("expected_channel", "Kahani4U")
    if want not in names:
        raise SystemExit(f"❌ Token '{', '.join(names)}' channel का है, '{want}' का नहीं — कुछ अपलोड नहीं किया। "
                         "OAuth Playground में Kahani4U चुनकर नया refresh token बनाओ।")


def publish(spec, cfg, state, privacy):
    from youtube import UploadLimit, upload  # noqa: F401
    check_channel(cfg)
    final, thumb, srt = make(spec, cfg)
    meta = {"yt_title": spec["yt_title"][:100], "yt_description": spec["yt_description"],
            "yt_tags": spec.get("yt_tags", [])}
    pls = [cfg["playlist_title"]] + list(spec.get("playlists", []))
    vid, real_privacy, pl_ok = upload(final, thumb, srt, meta, cfg, state, log, pls if privacy == "public" else [],
                                      privacy_status=privacy)
    state["done"][spec["id"]] = {"video_id": vid, "privacy": real_privacy, "title": spec["yt_title"],
                                 "made": time.strftime("%Y-%m-%d %H:%M", ist_now()),
                                 "thumb_ok": state.pop("_last_thumb_ok", False), "playlists_ok": pl_ok}
    save_state(state)
    if cfg.get("shorts") and real_privacy == "public":
        try:
            import shorts
            script = {"title": spec["script"].get("title") or spec["title"],
                      "yt_description": spec["yt_description"], "yt_tags": spec.get("yt_tags", [])}
            short = shorts.make_short(final.parent, script, {}, cfg, log)
            if short:
                sid, _, _ = upload(short, None, None, shorts.short_meta(script, vid), cfg, state, log, [])
                state.pop("_last_thumb_ok", None)
                state["done"][spec["id"]]["short_id"] = sid
                save_state(state)
                import meta
                state["done"][spec["id"]].update(meta.share(short, script, vid, cfg, log))
                save_state(state)
        except UploadLimit:
            log.info("  ⏸  Short: YouTube upload limit")
        except Exception as e:
            log.info(f"  Short नहीं बना/अपलोड हुआ: {str(e)[:200]}")
    return vid


def run(extra=0):
    from youtube import UploadLimit
    cfg, state = load_config(), load_state()
    today = time.strftime("%Y-%m-%d", ist_now())
    if today < cfg.get("start_date", ""):
        log.info(f"रोज़ वाले वीडियो {cfg['start_date']} से शुरू होंगे।")
        return 0
    day = state.get("day", {})
    made_today = day.get("n", 0) if day.get("date") == today else 0
    want = extra or (cfg.get("per_day", 2) - made_today)  # extra: owner asked for more today
    if want <= 0:
        log.info(f"आज ({today}) के {made_today} वीडियो बन चुके — कल फिर।")
        return 0
    todo = [i for i in all_ids() if i not in state["done"]][:want]
    if not todo:
        log.info("⚠️  कोई नई script नहीं बची — scripts/ में नई कहानियाँ चाहिए")
        return 0
    for sid in todo:
        try:
            spec = decrypt(script_path(sid))
            publish(spec, cfg, state, cfg.get("privacy_status", "public"))
            made_today += 1
            state["day"] = {"date": today, "n": made_today}
            save_state(state)
        except UploadLimit as e:
            log.info(f"⏸  YouTube upload limit — कल फिर ({str(e)[:120]})")
            break
        except QuotaExceeded as e:  # Cloudflare's free images ran out: not the story's fault, try again tomorrow
            log.info(f"⏸  Cloudflare image limit — {sid} कल फिर ({str(e)[:120]})")
            break
        except Exception as e:  # one broken story must not stop the next one
            log.info(f"❌ {sid} नहीं बना: {str(e)[:300]}")
            state.setdefault("failed", {})[sid] = state.get("failed", {}).get(sid, 0) + 1
            if state["failed"][sid] >= 3:
                state["done"][sid] = {"privacy": "skipped", "note": "failed 3 times"}
            save_state(state)
    left = len([i for i in all_ids() if i not in state["done"]])
    log.info(f"आज बने: {made_today}  •  आगे तैयार scripts: {left}")
    return 0


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "run"
    if cmd == "run":
        return run(int(argv[2]) if len(argv) > 2 else 0)
    if cmd == "preview":
        cfg, state = load_config(), load_state()
        return 0 if publish(decrypt(script_path(argv[2])), cfg, state, "private") else 1
    if cmd == "channel":  # description, keywords, banner, watermark, audience, Home-tab playlist
        from youtube import set_channel_seo
        cfg = load_config()
        check_channel(cfg)
        cfg.setdefault("series_playlists", {})
        cfg.setdefault("categories", {})
        set_channel_seo(cfg, log)
        return 0
    if cmd == "check":
        st = load_state()
        left = [i for i in all_ids() if i not in st["done"]]
        print(f"scripts ready: {len(left)} {left}")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
