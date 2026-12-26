"""User rule (2026-12-08): when a job's last date has passed, delete its Shorts, job cards and long videos that did
NOT reach 10,000 views - on YouTube and Instagram. Posts with 10K+ views stay.

Which posts are ours: the job bot's descriptions/captions carry #TeluguJobs. The last date is read from the post's own
text ("⏰ చివరి తేదీ: dd-mm-yyyy"; a long video lists several - the latest one counts). Company (private/software) posts
carry "🆔 SOURCE:id"; they expire when that opening is gone from the company's job board.

Mode comes from state/jobs_cleanup.json {"mode": "report" | "delete"}: "report" only lists what would be deleted.
    python -m bot.jobs_cleanup            # use the mode from the state file
    python -m bot.jobs_cleanup --report   # list only
"""
import datetime as dt
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
MODE_FILE = ROOT / "state" / "jobs_cleanup.json"
LIMIT = 10_000
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
DATE = re.compile(r"చివరి తేదీ:\s*(\d{2})-(\d{2})-(\d{4})")
COMPANY_ID = re.compile(r"🆔\s*((?:LEVER|GREENHOUSE)-[\w-]+):([\w-]+)")
OURS = "#TeluguJobs"


def _today():
    return dt.datetime.now(IST).date()


_board_cache = {}


def expired(text):
    """True only when EVERY job in the post is over (a long video lists several): all last dates have passed and
    every company opening is gone from its board. None when there is nothing to judge by, or a board can't be read."""
    dates = [dt.date(int(y), int(m), int(d)) for d, m, y in DATE.findall(text)]
    company = COMPANY_ID.findall(text)
    if not dates and not company:
        return None
    if dates and max(dates) >= _today():
        return False
    for key in company:
        if key not in _board_cache:
            from . import job_sources
            _board_cache[key] = job_sources.open_on_board(*key)
        if _board_cache[key] is None:
            return None
        if _board_cache[key]:
            return False
    return True


def youtube_items():
    """(id, title, text, views) for every upload of the channel that the job bot made."""
    from . import youtube_upload
    yt = youtube_upload._client()
    uploads = yt.channels().list(part="contentDetails", mine=True).execute()["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, token = [], None
    while True:
        r = yt.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=50, pageToken=token).execute()
        ids += [i["contentDetails"]["videoId"] for i in r["items"]]
        token = r.get("nextPageToken")
        if not token:
            break
    out = []
    for i in range(0, len(ids), 50):
        r = yt.videos().list(part="snippet,statistics", id=",".join(ids[i:i + 50])).execute()
        for v in r["items"]:
            text = v["snippet"].get("description", "")
            if OURS in text:
                out.append((v["id"], v["snippet"]["title"], text, int(v["statistics"].get("viewCount", 0))))
    return yt, out


def _ig(method, path, **params):
    from . import instagram
    token = os.environ["IG_ACCESS_TOKEN"]
    params["access_token"] = token
    url = f"{instagram._graph(token)}/{path}?{urllib.parse.urlencode(params)}"
    with urllib.request.urlopen(urllib.request.Request(url, method=method), timeout=60) as r:
        return json.loads(r.read() or b"{}")


def instagram_items():
    user = os.environ["IG_USER_ID"]
    out, after = [], None
    for _ in range(20):   # up to 500 recent posts
        params = {"fields": "id,caption,media_type,timestamp,permalink", "limit": 25}
        if after:
            params["after"] = after
        r = _ig("GET", f"{user}/media", **params)
        for m in r.get("data", []):
            cap = m.get("caption") or ""
            if OURS not in cap:
                continue
            views = None
            for metric in ("views", "plays", "impressions"):
                try:
                    data = _ig("GET", f"{m['id']}/insights", metric=metric).get("data") or []
                    views = int(data[0]["values"][0]["value"]) if data else None
                    if views is not None:
                        break
                except Exception:
                    continue
            out.append((m["id"], m.get("permalink", ""), cap, views))
        after = (r.get("paging") or {}).get("cursors", {}).get("after")
        if not (r.get("paging") or {}).get("next"):
            break
    return out


def run(mode=None):
    mode = mode or json.loads(MODE_FILE.read_text(encoding="utf-8")).get("mode", "report") if MODE_FILE.exists() else (mode or "report")
    print(f"Cleanup ({mode}): expired job posts under {LIMIT} views")
    gone, kept = [], []
    try:
        yt, items = youtube_items()
        for vid, title, text, views in items:
            if expired(text) is not True:
                continue
            if views >= LIMIT:
                kept.append(f"YouTube {vid} ({views} views) {title[:60]}"); continue
            gone.append(f"YouTube https://youtu.be/{vid} ({views} views) {title[:70]}")
            if mode == "delete":
                try:
                    yt.videos().delete(id=vid).execute()
                except Exception as e:
                    gone[-1] += f"  -> delete FAILED: {str(e)[:120]}"
    except Exception as e:
        print(f"  YouTube check failed: {type(e).__name__}: {str(e)[:200]} (needs the youtube.force-ssl permission)")
    try:
        from . import instagram
        if instagram.configured():
            for mid, link, cap, views in instagram_items():
                if expired(cap) is not True:
                    continue
                if views is None:
                    kept.append(f"Instagram {link} (views unknown - kept)"); continue
                if views >= LIMIT:
                    kept.append(f"Instagram {link} ({views} views)"); continue
                gone.append(f"Instagram {link} ({views} views)")
                if mode == "delete":
                    try:
                        _ig("DELETE", mid)
                    except urllib.error.HTTPError as e:
                        gone[-1] += f"  -> delete FAILED: {e.code} {e.read()[:150]!r}"
    except Exception as e:
        print(f"  Instagram check failed: {type(e).__name__}: {str(e)[:200]}")
    verb = "deleted" if mode == "delete" else "would delete"
    print(f"  {verb} {len(gone)}:")
    for g in gone:
        print("   - " + g)
    for k in kept:
        print("   kept: " + k)
    return gone


if __name__ == "__main__":
    run("report" if "--report" in sys.argv else None)
