"""Post each Short as an Instagram Reel + Story and a Facebook Page Reel + Story.

Needs one secret: META_TOKEN (a never-expiring System User token from the business portfolio
(the same System User as KahaniManch4U may be used; it must also have the Kahani4U Page), with instagram_basic, instagram_content_publish, pages_show_list,
pages_read_engagement, pages_manage_posts). Page id, Page token and Instagram id are
looked up from it on every run, so nothing else has to be stored.
"""
import os
import time
from pathlib import Path

import requests

API = "v21.0"
GRAPH = f"https://graph.facebook.com/{API}"
RUPLOAD = "https://rupload.facebook.com"
HASHTAGS = "#हिंदीकहानी #hindikahani #familystory #emotionalstory #parivar #saasbahu #hindistory #Kahani4U"


class MetaError(Exception):
    pass


def _check(r, what):
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400 or "error" in data:
        err = data.get("error", {}) if isinstance(data, dict) else {}
        raise MetaError(f"{what}: {err.get('message') or r.text[:300]} (code {err.get('code')})")
    return data


def token():
    return os.environ.get("META_TOKEN", "").strip()


def accounts(tok=None):
    """[{page_id, page_name, page_token, ig_id, ig_username}] for every Page the token can manage."""
    tok = tok or token()
    if not tok:
        raise MetaError("META_TOKEN secret खाली है")
    r = requests.get(f"{GRAPH}/me/accounts", timeout=60, params={
        "access_token": tok,
        "fields": "id,name,access_token,instagram_business_account{id,username}"})
    out = []
    for p in _check(r, "Pages list").get("data", []):
        ig = p.get("instagram_business_account") or {}
        out.append({"page_id": p["id"], "page_name": p.get("name", ""), "page_token": p.get("access_token", ""),
                    "ig_id": ig.get("id"), "ig_username": ig.get("username")})
    return out


def pick_account(tok=None):
    """Only the Kahani4U Page — never the kids' KahaniManch4U Page, and no fallback to any other Page."""
    accs = accounts(tok)
    for a in accs:
        name = a["page_name"].lower().replace(" ", "")
        if "kahani4u" in name and "manch" not in name:
            return a
    raise MetaError("token में Kahani4U नाम का Facebook Page नहीं मिला (मिले: "
                    + (", ".join(a["page_name"] for a in accs) or "कोई नहीं") + ") — कुछ पोस्ट नहीं किया")


def _upload_bytes(url, auth_token, path):
    size = Path(path).stat().st_size
    with open(path, "rb") as f:
        r = requests.post(url, data=f, timeout=600, headers={
            "Authorization": f"OAuth {auth_token}", "offset": "0", "file_size": str(size)})
    return _check(r, "video upload")


def post_instagram_reel(acc, video, caption, tok=None, log=None, wait_s=600):
    tok = tok or token()
    ig = acc.get("ig_id")
    if not ig:
        raise MetaError("Facebook Page से Instagram business account जुड़ा नहीं है")
    r = requests.post(f"{GRAPH}/{ig}/media", timeout=60, data={
        "media_type": "REELS", "upload_type": "resumable", "caption": caption[:2200],
        "share_to_feed": "true", "access_token": tok})
    cid = _check(r, "Instagram container")["id"]
    _upload_bytes(f"{RUPLOAD}/ig-api-upload/{API}/{cid}", tok, video)
    _wait_ig(cid, tok, wait_s)
    r = requests.post(f"{GRAPH}/{ig}/media_publish", timeout=120,
                      data={"creation_id": cid, "access_token": tok})
    return _check(r, "Instagram publish")["id"]


def post_instagram_reel_by_url(acc, video_url, caption, tok=None, wait_s=600):
    """Instagram fetches the video itself from a public URL (here: the Facebook Reel we just posted).
    Used when the direct byte upload keeps answering ProcessingFailedError."""
    tok = tok or token()
    ig = acc["ig_id"]
    r = requests.post(f"{GRAPH}/{ig}/media", timeout=60, data={
        "media_type": "REELS", "video_url": video_url, "caption": caption[:2200], "access_token": tok})
    cid = _check(r, "Instagram container (url)")["id"]
    _wait_ig(cid, tok, wait_s)
    r = requests.post(f"{GRAPH}/{ig}/media_publish", timeout=120, data={"creation_id": cid, "access_token": tok})
    return _check(r, "Instagram publish (url)")["id"]


def facebook_video_url(acc, video_id, tries=12):
    """Public MP4 address of a Facebook video (ready a minute or two after posting)."""
    for _ in range(tries):
        r = requests.get(f"{GRAPH}/{video_id}", timeout=60,
                         params={"fields": "source,status", "access_token": acc["page_token"]})
        src = (r.json() if r.ok else {}).get("source")
        if src:
            return src
        time.sleep(15)
    raise MetaError("Facebook video का link नहीं मिला")


def post_instagram_story(acc, video, tok=None, wait_s=600):
    """Same 9:16 Short as a 24-hour Instagram Story (Stories have no caption)."""
    tok = tok or token()
    ig = acc.get("ig_id")
    if not ig:
        raise MetaError("Facebook Page से Instagram business account जुड़ा नहीं है")
    r = requests.post(f"{GRAPH}/{ig}/media", timeout=60, data={
        "media_type": "STORIES", "upload_type": "resumable", "access_token": tok})
    cid = _check(r, "Instagram story container")["id"]
    _upload_bytes(f"{RUPLOAD}/ig-api-upload/{API}/{cid}", tok, video)
    _wait_ig(cid, tok, wait_s)
    r = requests.post(f"{GRAPH}/{ig}/media_publish", timeout=120,
                      data={"creation_id": cid, "access_token": tok})
    return _check(r, "Instagram story publish")["id"]


def post_facebook_story(acc, video):
    """Same Short as a 24-hour Facebook Page Story (video must be 3-60 s)."""
    page, ptok = acc["page_id"], acc["page_token"]
    if not ptok:
        raise MetaError("Page token नहीं मिला")
    start = _check(requests.post(f"{GRAPH}/{page}/video_stories", timeout=60,
                                 data={"upload_phase": "start", "access_token": ptok}), "Facebook story start")
    vid = start["video_id"]
    _upload_bytes(start.get("upload_url") or f"{RUPLOAD}/video-upload/{API}/{vid}", ptok, video)
    res = _check(requests.post(f"{GRAPH}/{page}/video_stories", timeout=120, data={
        "upload_phase": "finish", "video_id": vid, "access_token": ptok}), "Facebook story publish")
    return res.get("post_id") or vid


def _wait_ig(cid, tok, wait_s):
    end = time.time() + wait_s
    status = ""
    while time.time() < end:
        s = _check(requests.get(f"{GRAPH}/{cid}", timeout=60,
                                params={"fields": "status_code,status", "access_token": tok}), "Instagram status")
        status = s.get("status_code", "")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise MetaError(f"Instagram ने वीडियो नहीं लिया: {s.get('status', status)}")
        time.sleep(10)
    raise MetaError(f"Instagram processing में बहुत देर ({status})")


def post_facebook_reel(acc, video, caption, log=None):
    page, ptok = acc["page_id"], acc["page_token"]
    if not ptok:
        raise MetaError("Page token नहीं मिला (pages_show_list / pages_manage_posts permission चाहिए)")
    start = _check(requests.post(f"{GRAPH}/{page}/video_reels", timeout=60,
                                 data={"upload_phase": "start", "access_token": ptok}), "Facebook reel start")
    vid = start["video_id"]
    _upload_bytes(start.get("upload_url") or f"{RUPLOAD}/video-upload/{API}/{vid}", ptok, video)
    _check(requests.post(f"{GRAPH}/{page}/video_reels", timeout=120, data={
        "upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED",
        "description": caption[:2200], "access_token": ptok}), "Facebook reel publish")
    return vid


def caption_for(script, youtube_id=None, moral=None):
    title = script.get("title", "").strip()
    link = f"पूरी कहानी YouTube पर 👉 youtu.be/{youtube_id}" if youtube_id else \
        "पूरी कहानी YouTube पर 👉 @Kahani4UHindi"
    parts = [f"{title} ❤️", link, "रोज़ नई कहानी के लिए Follow करें!", HASHTAGS]
    return "\n\n".join(parts)


def _retry(fn, name, log, tries=3):
    """Instagram's upload server sometimes answers ProcessingFailedError for a good file (18 Dec 2026:
    the same Short failed as a Reel and worked as a Story). A fresh container usually works."""
    for i in range(tries):
        try:
            return fn()
        except MetaError as e:
            if i == tries - 1 or "ProcessingFailed" not in str(e) and "processing" not in str(e).lower():
                raise
            log.info(f"  ↻ {name}: Instagram ने upload नहीं लिया, {i + 2}वीं कोशिश…")
            time.sleep(30)


def meta_ready(video, log=None):
    """A copy that follows Instagram's Reels/Stories spec exactly: H.264 yuv420p, ≤ ~4 Mbps, AAC 128k 48 kHz,
    moov atom first, under 60 s (Stories limit). 21 Dec 2026: the ~55 s Shorts (≈ 2x bigger files) kept failing
    with ProcessingFailedError while the ~30 s ones went through."""
    from common import media_duration, run_ffmpeg
    src = Path(video)
    out = src.with_name(src.stem + "_meta.mp4")
    if out.exists():
        return out
    dur = media_duration(src)
    run_ffmpeg(["-i", src, "-t", f"{min(dur, 59.5):.2f}", "-c:v", "libx264", "-preset", "veryfast",
                "-profile:v", "high", "-level", "4.1", "-pix_fmt", "yuv420p", "-crf", "23",
                "-maxrate", "4M", "-bufsize", "8M", "-r", "30", "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
                "-ac", "2", "-movflags", "+faststart", out])
    if log:
        log.info(f"  Instagram/Facebook के लिए वीडियो तैयार ({out.stat().st_size / 1e6:.1f} MB)")
    return out


def reel_cut(video, log=None, max_s=44.0, tail_s=4.0):
    """Instagram Reels via the API keep failing (ProcessingFailedError) for our ~53 s Shorts while every
    ~30 s one works, and Stories of the same file work. So the Instagram Reel is cut to ~44 s:
    the start of the story + the last 4 s (the "पूरी कहानी चैनल पर देखें" end card)."""
    from common import media_duration, run_ffmpeg
    src = Path(video)
    dur = media_duration(src)
    if dur <= max_s:
        return src
    out = src.with_name(src.stem + "_reel.mp4")
    if out.exists():
        return out
    head = max_s - tail_s
    run_ffmpeg(["-i", src, "-filter_complex",
                f"[0:v]trim=0:{head},setpts=PTS-STARTPTS[v1];[0:a]atrim=0:{head},asetpts=PTS-STARTPTS,"
                f"afade=t=out:st={head - 0.6}:d=0.6[a1];"
                f"[0:v]trim={dur - tail_s}:{dur},setpts=PTS-STARTPTS[v2];"
                f"[0:a]atrim={dur - tail_s}:{dur},asetpts=PTS-STARTPTS[a2];"
                "[v1][a1][v2][a2]concat=n=2:v=1:a=1[v][a]",
                "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-profile:v", "high",
                "-pix_fmt", "yuv420p", "-crf", "23", "-maxrate", "4M", "-bufsize", "8M", "-r", "30",
                "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", out])
    if log:
        log.info(f"  Instagram Reel के लिए {max_s:.0f} सेकंड का छोटा रूप बनाया")
    return out


def share(video, script, youtube_id, cfg, log, moral=None, have=None):
    """Post one Short to Instagram + Facebook. Returns {"ig_id":..., "fb_reel_id":...}; never raises.
    `have`: the video's state record — anything already posted there (e.g. a Facebook Reel) is skipped."""
    have = have or {}
    out = {}
    if not cfg.get("meta_reels", True) or not token() or cfg.get("mock_mode"):
        return out
    try:
        acc = pick_account()
    except Exception as e:
        log.info(f"  📵 Instagram/Facebook: {str(e)[:200]}")
        return out
    cap = caption_for(script, youtube_id, moral)
    try:
        video = meta_ready(video, log)
    except Exception as e:
        log.info(f"  Instagram वाली कॉपी नहीं बनी, असली Short भेज रहे हैं: {str(e)[:150]}")
    reel = video  # (reel_cut() did not help: a 44 s cut failed the same way on 21 Dec)
    out_ref = {}

    def ig_reel():
        try:
            return _retry(lambda: post_instagram_reel(acc, reel, cap), "Instagram Reel", log, tries=2)
        except MetaError as e:
            fb = out_ref.get("fb_reel_id") or have.get("fb_reel_id")
            if "ProcessingFailed" not in str(e) or not fb:
                raise
            log.info("  ↻ Instagram Reel: Facebook वाली वीडियो के link से भेज रहे हैं…")
            return post_instagram_reel_by_url(acc, facebook_video_url(acc, fb), cap)

    jobs = [("fb_reel_id", lambda: post_facebook_reel(acc, video, cap), "Facebook Reel"),
            ("ig_id", ig_reel, "Instagram Reel")]
    if cfg.get("meta_stories", True):
        jobs += [("ig_story_id", lambda: _retry(lambda: post_instagram_story(acc, video), "Instagram Story", log),
                  "Instagram Story"),
                 ("fb_story_id", lambda: post_facebook_story(acc, video), "Facebook Story")]
    for key, fn, name in jobs:
        if have.get(key):
            continue
        try:
            out[key] = out_ref[key] = fn()
            log.info(f"  ✅ {name} पोस्ट हुई ({out[key]})")
        except Exception as e:
            log.info(f"  ⚠️  {name} नहीं गई: {str(e)[:250]}")
    return out


def doctor():
    """Print a Hindi status line for the META_TOKEN secret. Returns 1 if broken, else 0."""
    if not token():
        print("ℹ️  META_TOKEN नहीं है — Instagram/Facebook Reels बंद रहेंगी (YouTube चलता रहेगा)")
        return 0
    try:
        a = pick_account()
        ig = f"@{a['ig_username']}" if a.get("ig_username") else "❌ Instagram जुड़ा नहीं"
        print(f"✅ Meta token सही: Page '{a['page_name']}' + Instagram {ig}")
        return 0 if a.get("ig_id") else 1
    except Exception as e:
        print(f"❌ META_TOKEN काम नहीं कर रहा: {str(e)[:250]}")
        return 1


if __name__ == "__main__":
    raise SystemExit(doctor())
