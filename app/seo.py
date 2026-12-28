"""Weekly YouTube SEO helper (owner 26 Dec 2026), used by the "weekly SEO" scheduled task.

  python app/seo.py report   -> prints a JSON report of the channel between ===SEO-REPORT=== markers:
                                every upload (title, tags, short description, age, views, likes) plus,
                                if the token has yt-analytics.readonly, per-video watch data (28 days),
                                YouTube search terms and traffic sources. Changes nothing.
  python app/seo.py apply    -> applies seo/updates.json: [{"video_id", "title"?, "description"?, "tags"?,
                                "why"}] — at most 8 videos, only videos of this channel, title <= 100 chars.
                                Category, language and made-for-kids are kept as they are.
"""

import datetime as dt
import json
import os
import pathlib
import sys

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

ROOT = pathlib.Path(__file__).resolve().parent.parent
MAX_UPDATES = 8


def creds():
    c = Credentials(None, refresh_token=os.environ["YT_REFRESH_TOKEN"],
                    token_uri="https://oauth2.googleapis.com/token",
                    client_id=os.environ["YT_CLIENT_ID"], client_secret=os.environ["YT_CLIENT_SECRET"])
    c.refresh(Request())
    return c


def uploads(yt):
    ch = yt.channels().list(part="contentDetails,snippet,statistics", mine=True).execute()["items"][0]
    pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, tok = [], None
    while True:
        r = yt.playlistItems().list(part="contentDetails", playlistId=pl, maxResults=50, pageToken=tok).execute()
        ids += [i["contentDetails"]["videoId"] for i in r.get("items", [])]
        tok = r.get("nextPageToken")
        if not tok:
            break
    vids = []
    for i in range(0, len(ids), 50):
        r = yt.videos().list(part="snippet,statistics,status,contentDetails", id=",".join(ids[i:i + 50])).execute()
        vids += r.get("items", [])
    return ch, vids


def analytics(c, start, end):
    ya = build("youtubeAnalytics", "v2", credentials=c, cache_discovery=False)
    q = dict(ids="channel==MINE", startDate=start, endDate=end)
    per = ya.reports().query(**q, dimensions="video", sort="-views", maxResults=200,
                             metrics="views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,"
                                     "subscribersGained").execute()
    src = ya.reports().query(**q, dimensions="insightTrafficSourceType", sort="-views",
                             metrics="views,estimatedMinutesWatched").execute()
    try:
        terms = ya.reports().query(**q, dimensions="insightTrafficSourceDetail",
                                   filters="insightTrafficSourceType==YT_SEARCH", sort="-views", maxResults=30,
                                   metrics="views").execute()
        terms = [{"term": r[0], "views": r[1]} for r in terms.get("rows") or []]
    except Exception as e:  # noqa: BLE001
        terms = f"error: {str(e)[:150]}"
    cols = [h["name"] for h in per.get("columnHeaders", [])]
    return ({r[0]: dict(zip(cols[1:], r[1:])) for r in per.get("rows") or []},
            [{"source": r[0], "views": r[1], "minutes": r[2]} for r in src.get("rows") or []], terms)


def report():
    c = creds()
    yt = build("youtube", "v3", credentials=c, cache_discovery=False)
    ch, vids = uploads(yt)
    today = dt.date.today()
    start = (today - dt.timedelta(days=28)).isoformat()
    try:
        per, sources, terms = analytics(c, start, today.isoformat())
        a_err = None
    except Exception as e:  # noqa: BLE001
        per, sources, terms, a_err = {}, [], [], (getattr(e, "reason", None) or str(e))[-200:]
    out = []
    for v in vids:
        sn, st = v["snippet"], v.get("statistics", {})
        age = (today - dt.date.fromisoformat(sn["publishedAt"][:10])).days
        row = {"id": v["id"], "title": sn["title"], "age_days": age, "privacy": v["status"]["privacyStatus"],
               "duration": v["contentDetails"]["duration"], "views": int(st.get("viewCount", 0)),
               "likes": int(st.get("likeCount", 0)), "tags": sn.get("tags", []),
               "desc_start": sn.get("description", "")[:220]}
        if v["id"] in per:
            row["28d"] = per[v["id"]]
        out.append(row)
    out.sort(key=lambda r: r["age_days"])
    rep = {"channel": ch["snippet"]["title"], "subscribers": ch["statistics"].get("subscriberCount"),
           "total_views": ch["statistics"].get("viewCount"), "videos": len(out),
           "analytics_error": a_err, "traffic_sources_28d": sources, "search_terms_28d": terms, "uploads": out}
    print("===SEO-REPORT===")
    print(json.dumps(rep, ensure_ascii=False))
    print("===END-SEO-REPORT===")
    print(f"📊 {rep['channel']}: {len(out)} videos, analytics {'OK' if not a_err else 'नहीं: ' + a_err}")


def apply():
    f = ROOT / "seo" / "updates.json"
    if not f.exists():
        print("seo/updates.json नहीं है — कुछ नहीं बदला")
        return
    ups = json.loads(f.read_text(encoding="utf-8"))[:MAX_UPDATES]
    yt = build("youtube", "v3", credentials=creds(), cache_discovery=False)
    _, vids = uploads(yt)
    mine = {v["id"]: v for v in vids}
    for u in ups:
        v = mine.get(u.get("video_id"))
        if not v:
            print(f"❌ {u.get('video_id')}: इस चैनल का वीडियो नहीं — छोड़ा")
            continue
        sn = v["snippet"]
        new = {"title": sn["title"], "description": sn.get("description", ""), "tags": sn.get("tags", []),
               "categoryId": sn["categoryId"]}
        for k in ("defaultLanguage", "defaultAudioLanguage"):
            if sn.get(k):
                new[k] = sn[k]
        if u.get("title"):
            new["title"] = u["title"].strip()[:100]
        if u.get("description"):
            new["description"] = u["description"][:4900]
        if u.get("tags"):
            tags, n = [], 0
            for t in u["tags"]:
                if n + len(t) + 2 > 480:
                    break
                tags.append(t)
                n += len(t) + 2
            new["tags"] = tags
        yt.videos().update(part="snippet", body={"id": v["id"], "snippet": new}).execute()
        print(f"✅ {v['id']}: \"{sn['title'][:60]}\" → \"{new['title'][:60]}\" ({u.get('why', '')[:80]})")


def ailabel():
    """Owner 28 Dec 2026: mark every upload of this channel as altered/synthetic (AI) content."""
    yt = build("youtube", "v3", credentials=creds(), cache_discovery=False)
    _, vids = uploads(yt)
    n = 0
    for v in vids:
        st = v["status"]
        if st.get("containsSyntheticMedia"):
            continue
        body = {k: st[k] for k in ("privacyStatus", "embeddable", "license", "publicStatsViewable",
                                   "selfDeclaredMadeForKids") if k in st}
        body["containsSyntheticMedia"] = True
        yt.videos().update(part="status", body={"id": v["id"], "status": body}).execute()
        n += 1
        print(f"✅ AI label: {v['id']} {v['snippet']['title'][:60]}")
    print(f"AI label लगाया: {n} videos")


if __name__ == "__main__":
    {"report": report, "apply": apply, "ailabel": ailabel}[sys.argv[1] if len(sys.argv) > 1 else "report"]()
