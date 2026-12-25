"""Shared paths, settings, logging and state. Secrets come from environment variables (GitHub Secrets)."""
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SCRIPTS = ROOT / "scripts"      # ready-written episode scripts (written by Claude)
REFS = ROOT / "refs"            # character reference pictures, made once, committed to the repo
MUSIC = ROOT / "music"
OUTPUT = ROOT / "output"        # temporary work folder (not committed)
STATE_FILE = ROOT / "state.json"
SETTINGS_FILE = ROOT / "settings.json"

for p in (SCRIPTS, REFS, MUSIC, OUTPUT):
    p.mkdir(exist_ok=True)

DEFAULTS = {
    "channel_name": "KahaniManch4U",
    "playlist_title": "हरियाली वन की कहानियाँ",
    "image_model": "@cf/black-forest-labs/flux-2-klein-4b",
    "fallback_image_model": "@cf/black-forest-labs/flux-1-schnell",
    "text_model": "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
    "voice": "hi-IN-SwaraNeural",
    "voice_rate": "-8%",
    "privacy_status": "public",
    "interval_hours": 24,
    "music_volume": 0.55,
    "scenes_min": 10,
    "scenes_max": 14,
    "max_per_run": 3,  # owner 25 Dec: Hariyali Van on hold, a daily quiz instead
    "start_hour_ist": 17,      # daily videos only from 17:00 IST (one evening batch)
    "daily_mix": "PDD",  # order of each day's videos: S = Hariyali Van, P = Pari Nagri (परी और जादू), D = dharmik
    "images_per_video": 25,
    "vision_model": "@cf/meta/llama-4-scout-17b-16e-instruct",  # checks gods' pictures in dharmik videos
    "vision_check": True,
    "quiz_days": [0, 1, 2, 3, 4, 5, 6],  # 'प्रोफ़ेसर बताओ' every day (owner 25 Dec), Mon=0
    "vision_fallbacks": ["@cf/mistralai/mistral-small-3.1-24b-instruct"],  # gemma-3 deprecated (410)
    "shorts": True,
    "branding": True,          # logo intro + question card + subscribe outro around each story
    "character_voices": True,  # dialogue in each character's own voice
    "compile_weekday": 6,
    "festival_lead_days": 2,   # festival stories are made this many days before the festival      # Sunday: 5 earlier stories joined into one long video            # also upload a vertical Short of each Hariyali Van story
    "categories": {
        "F": "दोस्ती और मदद की कहानियाँ",
        "H": "सच्चाई और अच्छे संस्कार की कहानियाँ",
        "C": "हिम्मत और मेहनत की कहानियाँ",
        "G": "अच्छी आदतें और सेहत की कहानियाँ",
        "S": "सुरक्षा की सीख वाली कहानियाँ",
        "N": "प्रकृति और पर्यावरण की कहानियाँ",
        "L": "सीखो और जानो कहानियाँ",
        "D": "धार्मिक कहानियाँ",
    },
    "series_playlists": {"pari": "परी नगरी की जादुई कहानियाँ | KahaniManch4U"},  # own playlist instead of the Hariyali Van one
    "dharmik_privacy": "private",   # owner 21 Dec (evening): wait in YouTube Studio until he has checked the gods' pictures; no Short/Reel while private
}


class QuotaExceeded(Exception):
    """Cloudflare's free daily neurons are used up (resets 00:00 UTC = 05:30 IST)."""


def is_cf_quota_error(text):
    t = (text or "").lower()
    return "4006" in t or "daily free allocation" in t or "neurons" in t and "exceed" in t


def load_config():
    cfg = dict(DEFAULTS)
    if SETTINGS_FILE.exists():
        cfg.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    env = os.environ
    cfg["mock_mode"] = env.get("KCS_MOCK") == "1"
    cfg["cf_account_id"] = _clean_account_id(env.get("CF_ACCOUNT_ID", ""))
    cfg["cf_api_token"] = _pick_cf_token(_candidates(env.get("CF_API_TOKEN", "")), cfg["cf_account_id"],
                                         check=not cfg["mock_mode"])
    for key in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"):
        cands = _candidates(env.get(key, ""))
        cfg[key.lower()] = cands[0] if cands else ""
        if len(cands) > 1:
            print(f"⚠️  {key} secret में {len(cands)} हिस्से हैं (नई लाइन/स्पेस)। पहला इस्तेमाल कर रहे हैं — secret ठीक कर दें।")
    return cfg


def _candidates(raw):
    """Secrets pasted with extra lines/spaces/quotes/'Bearer ' break HTTP headers. Split into clean pieces."""
    out = []
    for piece in re.split(r"\s+", raw or ""):
        piece = piece.strip().strip("'\"`,;")
        for prefix in ("Bearer", "bearer", "CF_API_TOKEN=", "CF_ACCOUNT_ID=", "token=", "Token:", "token:"):
            if piece.startswith(prefix):
                piece = piece[len(prefix):]
        if piece and piece.lower() not in ("bearer", "token", "token:") and piece not in out:
            out.append(piece)
    return out


def _clean_account_id(raw):
    m = re.search(r"\b[0-9a-f]{32}\b", raw or "")
    if m:
        return m.group(0)
    cands = _candidates(raw)
    return cands[0] if cands else ""


def cf_token_ok(token, account_id):
    """True/False if Cloudflare says the token is active; None if we could not ask."""
    import requests
    urls = ["https://api.cloudflare.com/client/v4/user/tokens/verify"]
    if account_id:
        urls.insert(0, f"https://api.cloudflare.com/client/v4/accounts/{account_id}/tokens/verify")
    seen = False
    for url in urls:
        try:
            r = requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=20)
        except Exception:
            continue
        seen = True
        try:
            if r.status_code == 200 and r.json().get("result", {}).get("status") == "active":
                return True
        except Exception:
            pass
    return False if seen else None


def _pick_cf_token(cands, account_id, check=True):
    if not cands:
        return ""
    if len(cands) == 1 or not check:
        return cands[0]
    print(f"⚠️  CF_API_TOKEN secret में {len(cands)} हिस्से हैं (नई लाइन/स्पेस) — सही वाला ढूँढ रहे हैं…")
    for i, tok in enumerate(cands, 1):
        if cf_token_ok(tok, account_id):
            print(f"   हिस्सा {i} सही Cloudflare token है ✅ (secret में सिर्फ़ यही रखें)")
            return tok
    print("   कोई हिस्सा Cloudflare ने active नहीं बताया — सबसे लंबा इस्तेमाल कर रहे हैं")
    return max(cands, key=len)


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"done": {}, "last_success": 0, "playlist_id": ""}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def load_cast():
    return json.loads((DATA / "cast.json").read_text(encoding="utf-8"))


def load_stories():
    return json.loads((DATA / "stories.json").read_text(encoding="utf-8"))


def get_logger():
    log = logging.getLogger("kcs")
    if not log.handlers:
        log.setLevel(logging.INFO)
        h = logging.StreamHandler(sys.stdout)
        h.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))
        log.addHandler(h)
    return log


def ffmpeg_exe():
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("ffmpeg not installed")
    return exe


def run_ffmpeg(args):
    cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y"] + [str(a) for a in args]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + res.stderr[-1500:])


def media_duration(path):
    res = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path)], capture_output=True, text=True)
    for line in res.stderr.splitlines():
        line = line.strip()
        if line.startswith("Duration:"):
            h, m, s = line.split(",")[0].split("Duration:")[1].strip().split(":")
            return int(h) * 3600 + int(m) * 60 + float(s)
    raise RuntimeError(f"Duration not found for {path}")


def retry(fn, tries=3, wait=10, log=None, what="call"):
    last = None
    for i in range(tries):
        try:
            return fn()
        except QuotaExceeded:
            raise
        except Exception as e:
            last = e
            if log:
                log.info(f"  {what} fail ({i + 1}/{tries}): {str(e)[:300]}")
            time.sleep(wait * (i + 1))
    raise last
