"""YouTube upload using a refresh token stored as a GitHub Secret."""

import time


class UploadLimit(Exception):
    """YouTube refused the upload: the channel's daily upload limit is reached."""


TOKEN_URI = "https://oauth2.googleapis.com/token"
SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]


def service(cfg):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    if not (cfg["yt_client_id"] and cfg["yt_client_secret"] and cfg["yt_refresh_token"]):
        raise RuntimeError("YouTube secrets missing (YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN)")
    creds = Credentials(None, refresh_token=cfg["yt_refresh_token"], token_uri=TOKEN_URI,
                        client_id=cfg["yt_client_id"], client_secret=cfg["yt_client_secret"], scopes=SCOPES)
    creds.refresh(Request())
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def _playlist(yt, state, title, log):
    pls = state.setdefault("playlists", {})
    if title in pls:
        return pls[title]
    pl = yt.playlists().insert(part="snippet,status", body={
        "snippet": {"title": title[:150], "description": f"{title} — KahaniManch4U पर बच्चों की हिंदी कहानियाँ",
                    "defaultLanguage": "hi"}, "status": {"privacyStatus": "public"}}).execute()
    pls[title] = pl["id"]
    log.info(f"  playlist बनाई: {title}")
    time.sleep(5)  # a brand-new playlist can refuse items for a few seconds (HTTP 409)
    return pl["id"]


def add_to_playlists(yt, vid, titles, state, log):
    ok = True
    for title in titles:
        for attempt in range(3):
            try:
                pid = _playlist(yt, state, title, log)
                yt.playlistItems().insert(part="snippet", body={"snippet": {
                    "playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": vid}}}).execute()
                log.info(f"  playlist ✓ {title}")
                break
            except Exception as e:
                if attempt == 2:
                    ok = False
                    log.info(f"  playlist नहीं हुआ ({title}): {str(e)[:160]}")
                else:
                    time.sleep(8)
    return ok


def playlist_titles(story, cfg):
    series = (cfg.get("series_playlists") or {}).get(story.get("series", ""))
    titles = [] if story.get("category") == "D" else [series or cfg["playlist_title"]]
    cat = cfg["categories"].get(story.get("category", ""))
    if cat:
        titles.append(f"{cat} | {cfg['channel_name']}")
    if story.get("festival"):
        titles.append(f"त्योहारों की कहानियाँ | {cfg['channel_name']}")
    return titles


def sync_playlists(cfg, state, stories, log):
    """Put earlier uploads into their playlists if that failed before (old run, or no category yet)."""
    todo = [(sid, r) for sid, r in state.get("done", {}).items() if r.get("video_id") and not r.get("playlists_ok")]
    if not todo:
        return
    yt = service(cfg)
    by_id = {s["id"]: s for s in stories}
    for sid, rec in todo:
        log.info(f"  पुराना वीडियो {sid} playlists में डाल रहे हैं")
        if add_to_playlists(yt, rec["video_id"], playlist_titles(by_id.get(sid, {}), cfg), state, log):
            rec["playlists_ok"] = True


def upload(video, thumb, srt, script, cfg, state, log, playlists=(), privacy_status=None):
    from googleapiclient.http import MediaFileUpload

    yt = service(cfg)
    state["_last_thumb_ok"] = False
    if state.get("playlist_id"):
        state.setdefault("playlists", {}).setdefault(cfg["playlist_title"], state.pop("playlist_id"))
    body = {
        "snippet": {"title": script["yt_title"], "description": script["yt_description"],
                    "tags": script.get("yt_tags", []), "categoryId": cfg.get("yt_category", "1"),
                    "defaultLanguage": "hi", "defaultAudioLanguage": "hi"},
        "status": {"privacyStatus": privacy_status or cfg["privacy_status"], "selfDeclaredMadeForKids": cfg.get("made_for_kids", False),
                   "embeddable": True, "license": "youtube",
                   # owner 28 Dec 2026: photorealistic AI pictures -> YouTube "altered or synthetic content" label
                   "containsSyntheticMedia": bool(cfg.get("ai_disclosure", False))},
    }
    req = yt.videos().insert(part="snippet,status", body=body,
                             media_body=MediaFileUpload(str(video), chunksize=8 * 1024 * 1024, resumable=True,
                                                        mimetype="video/mp4"))
    resp = None
    try:
        while resp is None:
            status, resp = req.next_chunk()
            if status:
                log.info(f"  upload {int(status.progress() * 100)}%")
    except Exception as e:
        if "exceeded the number of videos" in str(e) or "uploadLimitExceeded" in str(e):
            raise UploadLimit(str(e)[:200]) from e
        raise
    vid = resp["id"]
    privacy = resp.get("status", {}).get("privacyStatus")
    log.info(f"  ✅ अपलोड: https://youtu.be/{vid}  ({privacy})")
    if (privacy_status or cfg["privacy_status"]) == "public" and privacy != "public":
        log.info("  ⚠ Google API audit होने तक वीडियो private रहेगा — YouTube Studio में Public कर दो।")
    for what, fn in [x for x in [
        ("thumbnail", lambda: yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumb),
                                                                                          mimetype="image/jpeg")).execute()),
        ("captions", lambda: yt.captions().insert(part="snippet", body={"snippet": {
            "videoId": vid, "language": "hi", "name": "हिंदी"}}, media_body=MediaFileUpload(
            str(srt), mimetype="application/octet-stream")).execute()),
    ] if (x[0] == "thumbnail" and thumb) or (x[0] == "captions" and srt)]:
        try:
            fn()
            log.info(f"  {what} ✓")
            if what == "thumbnail":
                state["_last_thumb_ok"] = True
        except Exception as e:
            log.info(f"  {what} नहीं हुआ: {str(e)[:200]}")
    return vid, privacy, add_to_playlists(yt, vid, playlists, state, log)


def sync_thumbnails(cfg, state, stories, log):
    """Set the thumbnail on earlier uploads where it failed (e.g. before the channel was phone-verified)."""
    from googleapiclient.http import MediaFileUpload
    import json
    import imagegen
    from common import OUTPUT, SCRIPTS, load_cast
    todo = [(sid, r) for sid, r in state.get("done", {}).items() if r.get("video_id") and not r.get("thumb_ok")]
    if not todo:
        return
    yt, cast, by_id = service(cfg), load_cast(), {s["id"]: s for s in stories}
    for sid, rec in todo:
        script_file = SCRIPTS / f"{sid}.json"
        if sid not in by_id or not script_file.exists():
            continue
        story, folder = by_id[sid], OUTPUT / sid
        folder.mkdir(exist_ok=True)
        try:
            log.info(f"  पुराने वीडियो {sid} का thumbnail बना रहे हैं")
            script = json.loads(script_file.read_text(encoding="utf-8"))
            refs = imagegen.ensure_character_refs(story, cfg, cast, folder, log)
            thumb = imagegen.thumbnail(script, story, folder, cfg, cast, refs, log)
            yt.thumbnails().set(videoId=rec["video_id"],
                                media_body=MediaFileUpload(str(thumb), mimetype="image/jpeg")).execute()
            rec["thumb_ok"] = True
            log.info(f"  thumbnail ✓ {sid}")
        except Exception as e:
            log.info(f"  thumbnail नहीं हुआ ({sid}): {str(e)[:200]}")
            if "QuotaExceeded" in type(e).__name__ or "403" in str(e):
                break


def set_channel_seo(cfg, log):
    """Write data/channel.json (description, keywords, country, language) to the channel's settings."""
    import json
    from common import ROOT
    want = json.loads((ROOT / "data" / "channel.json").read_text(encoding="utf-8"))
    yt = service(cfg)
    ch = yt.channels().list(part="brandingSettings,snippet", mine=True).execute()["items"][0]
    b = ch.get("brandingSettings", {})
    c = b.setdefault("channel", {})
    c.setdefault("title", ch["snippet"]["title"])
    c["description"] = want["description"]
    c["keywords"] = " ".join(f'"{k}"' if " " in k else k for k in want["keywords"])
    c["country"] = want["country"]
    c["defaultLanguage"] = want["default_language"]
    from googleapiclient.http import MediaFileUpload
    banner = ROOT / "assets" / "banner.png"
    if banner.exists():
        try:
            url = yt.channelBanners().insert(media_body=MediaFileUpload(str(banner), mimetype="image/png")).execute()["url"]
            b.setdefault("image", {})["bannerExternalUrl"] = url
            log.info("  banner upload ✓")
        except Exception as e:
            log.info(f"  banner नहीं हुआ: {str(e)[:200]}")
    yt.channels().update(part="brandingSettings", body={"id": ch["id"], "brandingSettings": b}).execute()
    if "made_for_kids" in cfg:  # channel-level audience setting
        try:
            yt.channels().update(part="status", body={"id": ch["id"], "status": {
                "selfDeclaredMadeForKids": bool(cfg["made_for_kids"])}}).execute()
            log.info(f"  audience ✓ made for kids = {bool(cfg['made_for_kids'])}")
        except Exception as e:
            log.info(f"  audience setting नहीं हुआ: {str(e)[:200]}")
    wm = ROOT / "assets" / "watermark.png"
    if wm.exists():
        try:
            yt.watermarks().set(channelId=ch["id"], media_body=MediaFileUpload(str(wm), mimetype="image/png"), body={
                "timing": {"type": "offsetFromStart", "offsetMs": "0"},
                "position": {"type": "corner", "cornerPosition": "bottomRight"},
                "targetChannelId": ch["id"]}).execute()
            log.info("  watermark ✓")
        except Exception as e:
            import traceback
            log.info(f"  watermark नहीं हुआ: {str(e)[:200]}\n{traceback.format_exc()[-1500:]}")
    try:
        state = json.loads((ROOT / "state.json").read_text(encoding="utf-8"))
        have = {pid for sec in yt.channelSections().list(part="contentDetails", mine=True).execute().get("items", [])
                for pid in sec.get("contentDetails", {}).get("playlists", [])}
        order = [cfg["playlist_title"]] + list((cfg.get("series_playlists") or {}).values()) + \
            [f"{v} | {cfg['channel_name']}" for v in cfg["categories"].values()]
        for title in order:
            pid = state.get("playlists", {}).get(title)
            if not pid or pid in have:
                continue
            yt.channelSections().insert(part="snippet,contentDetails", body={
                "snippet": {"type": "singlePlaylist", "style": "horizontalRow"},
                "contentDetails": {"playlists": [pid]}}).execute()
            log.info(f"  Home tab section ✓ {title}")
    except Exception as e:
        log.info(f"  Home tab sections नहीं हुए: {str(e)[:200]}")
    got = yt.channels().list(part="brandingSettings,snippet", mine=True).execute()["items"][0]
    gc = got["brandingSettings"]["channel"]
    log.info(f"✅ channel: {got['snippet']['title']} ({got['snippet'].get('customUrl', '')})")
    log.info(f"   country={gc.get('country')} language={gc.get('defaultLanguage')} "
             f"keywords={len(gc.get('keywords', ''))} chars, description={len(gc.get('description', ''))} chars")
