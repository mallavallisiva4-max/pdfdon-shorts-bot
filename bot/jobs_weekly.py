"""Long job-roundup video for the long-video days of the weekly plan (bot/jobs.py SCHEDULE: Tuesday and Friday).

Two ways to make it: the user's LAPTOP (Task Scheduler, several times on those days) makes it with meme clips and its
sound library; when the laptop was off, the nightly GitHub run makes it itself (build_for_nightly) with our own sounds.

Reads state/jobs_posted.json (jobs the daily bot posted, facts from the official PDFs / company pages), keeps the
ones still open in the day's categories (all categories when that is too few), and makes one 16:9 video: a meme opener, one slide per job with Telugu voice, a meme + subscribe ending.
Meme clips and sound effects come from the laptop's own library (D:\\VIDEO EDITING CLAUD); they are never put
into this public repo. The finished video goes on a GitHub Release "jobs-long-YYYYMMDD"; the 11:11 PM
Daily Jobs run posts it to YouTube + Instagram and deletes the release.

    python -m bot.jobs_weekly             # build + hand over to GitHub (only on long days, when 3+ jobs are open)
    python -m bot.jobs_weekly --dry-run   # build only, copy to OUTPUT VIDEOS
    python -m bot.jobs_weekly --force     # also with fewer than 3 open jobs
"""
import asyncio
import datetime as dt
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

import edge_tts

from .ap_fetch import REPO, TOKEN_FILE, log, read_repo_json

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "out_weekly"
LIB = pathlib.Path(os.environ.get("MEDIA_LIBRARY", r"D:\VIDEO EDITING CLAUD"))
SND = LIB / "SOUNDS"
MEMES = sorted((LIB / "MEMES" / "ALL MEMES").glob("*.mp4"))
FINISHED = LIB / "OUTPUT VIDEOS"
W, H, FPS = 1920, 1080, 30
VOICE = dict(voice="te-IN-MohanNeural", rate="+4%")
MIN_JOBS = 3
HAVE_MEMES = len(MEMES) > 212   # only on the laptop; on GitHub the video is slides + voice + our own sounds
# memes (index in the sorted ALL MEMES list, start, length, caption): crying opener, excited ending
MEME_OPEN = (4, 3.6, 3.4, "ఉద్యోగం కోసం ఎదురు చూపులా? 😩")
MEME_END = (212, 0.0, 3.3, "Notification వచ్చేసింది! 🎉")
WHOOSH = SND / "Cinematic/Whooshes/ES_Crescendo Whoosh 1 - SFX Producer.mp3"
CHIME = SND / "Notifications/ES_Chime Notification - SFX Producer.mp3"
STAB = SND / "Reveals/ES_Synth Stab Reveal 2 - SFX Producer.mp3"
OWN = ROOT / "stories" / "sfx"   # sounds we synthesized ourselves (in the repo)
WHOOSH = WHOOSH if WHOOSH.exists() else OWN / "whoosh.mp3"
CHIME = CHIME if CHIME.exists() else OWN / "ding.mp3"
STAB = STAB if STAB.exists() else OWN / "tada.mp3"
BED = OWN / "newsbed.mp3"   # our own synthesized music bed (no Content ID risk)


def _today():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()


def _d(iso):
    return dt.date.fromisoformat(iso[:10]).strftime("%d-%m-%Y")


def _host(url):
    return re.sub(r"^https?://(www\.)?", "", url or "").split("/")[0]


def _short(j):
    m = re.search(r"\(([A-Z][A-Za-z]+)\)", j["org"])
    post = j["post"] if len(j["post"]) <= 30 else j["post"][:29].rstrip(" ,/") + "…"
    return f"{m.group(1) if m else j['org'][:12]} • {post}"


def dur(p):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)]).decode())


def open_jobs(posted):
    """Government jobs whose last date is ahead, then company openings posted in the last 14 days that are
    still listed on the company's own job board right now (not listed, or board unreadable: left out)."""
    from .job_sources import open_on_board
    today = _today()
    gov = sorted([j for j in posted if j.get("last_date", "") > today.isoformat()], key=lambda j: j["last_date"])
    com = [j for j in posted if not j.get("last_date") and j.get("posted_on", "") >= (today - dt.timedelta(days=14)).isoformat()
           and not j.get("closed_on") and open_on_board(j["source"], j.get("job_id") or j["key"].split(":", 1)[1])]
    return gov + com


def lines_for(jobs):
    n = len(jobs)
    out = [("intro", f"ప్రభుత్వ ఉద్యోగం కోసం ఎదురు చూస్తున్నారా? ఇప్పుడు apply చేయగల {n} ఉద్యోగాలు ఇవే. "
                     "చివరి తేదీ దగ్గరగా ఉన్నవి ముందు చెప్తాను.")]
    for i, j in enumerate(jobs, 1):
        if not j.get("last_date"):
            out.append(("job", f"నంబర్ {i}. {j['org']} లో {j['post']}. ప్రదేశం: {j.get('location', '')}. "
                               + (f"అర్హత: {j['qual']}. " if j.get("qual") else "") + "Careers పేజీ లింక్ description లో ఉంది."))
            continue
        days = (dt.date.fromisoformat(j["last_date"][:10]) - _today()).days
        count = f"మొత్తం {j['posts']} పోస్టులు" if str(j.get("posts", "")).isdigit() else "పలు పోస్టులు"
        out.append(("job", f"నంబర్ {i}. {j['org']}. {j['post']}. {count}. అర్హత: {j['qual']}. "
                           f"చివరి తేదీ {_d(j['last_date'])}, " + ("అంటే రేపే చివరి రోజు." if days == 1 else f"అంటే ఇంకా {days} రోజులు మాత్రమే.")))
    out.append(("end", "Apply చేసి ఉద్యోగం కొట్టండి! ఉద్యోగం కోసం ఎవరికీ డబ్బులు కట్టకండి, అధికారిక వెబ్‌సైట్‌లోనే apply చేయండి. "
                       "రోజూ రాత్రి పదకొండు గంటల పదకొండు నిమిషాలకు కొత్త ఉద్యోగాలు. Subscribe చేయండి."))
    return out


async def _tts(items):
    for i, (_, text) in enumerate(items):
        await edge_tts.Communicate(text, **VOICE).save(str(OUT / f"v{i}.mp3"))


def slides(jobs):
    from playwright.sync_api import sync_playwright
    today = _today()
    data = {"today": today.strftime("%d-%m-%Y"), "jobs": [{"short": _short(j), "date": "⏰ " + _d(j["last_date"]) if j.get("last_date") else
                                                           "📍 " + j.get("location", "").split(",")[0]} for j in jobs]}
    with sync_playwright() as p:
        b = p.chromium.launch(channel=os.environ.get("STORY_CHROME") or ("chrome" if os.name == "nt" else None), headless=True)
        pg = b.new_page(viewport={"width": W, "height": H})
        pg.goto((ROOT / "cards" / "jobweekly.html").as_uri())
        pg.evaluate("d => window.show('intro', d)", data); pg.wait_for_timeout(400)
        pg.screenshot(path=str(OUT / "slide0.png"))
        for i, j in enumerate(jobs, 1):
            company = not j.get("last_date")
            d = {"i": i, "n": len(jobs), "org": j["org"], "posts": j.get("posts", ""), "post": j["post"], "qual": j["qual"],
                 "age": j.get("age", ""), "date": j.get("location", "") if company else _d(j["last_date"]), "site": _host(j["official_url"]),
                 "days": 0 if company else (dt.date.fromisoformat(j["last_date"][:10]) - today).days, "company": company}
            pg.evaluate("d => window.show('job', d)", d); pg.wait_for_timeout(300)
            pg.screenshot(path=str(OUT / f"slide{i}.png"))
        pg.evaluate("() => window.show('end', {})"); pg.wait_for_timeout(300)
        pg.screenshot(path=str(OUT / f"slide{len(jobs) + 1}.png"))
        b.close()


def content_box(path, ss, length):
    err = subprocess.run(["ffmpeg", "-nostdin", "-ss", str(ss), "-t", f"{length:.2f}", "-i", str(path), "-vf",
                          "cropdetect=limit=30:round=2:reset=0", "-f", "null", "-"], capture_output=True, text=True).stderr
    crops = re.findall(r"crop=(\d+:\d+:\d+:\d+)", err)
    return crops[-1] if crops else "iw:ih:0:0"


def build(jobs):
    OUT.mkdir(exist_ok=True)
    for f in OUT.glob("*"):
        if f.is_file():
            f.unlink()
    items = lines_for(jobs)
    asyncio.run(_tts(items))
    slides(jobs)
    # timeline: meme, intro slide, job slides, meme, end slide
    segs = [dict(kind="meme", meme=MEME_OPEN)] if HAVE_MEMES else []
    for i, (kind, text) in enumerate(items):
        if kind == "end" and HAVE_MEMES:
            segs.append(dict(kind="meme", meme=MEME_END))
        v = OUT / f"v{i}.mp3"
        segs.append(dict(kind="slide", png=OUT / f"slide{i}.png", voice=v, text=text, role=kind,
                         len=dur(v) + (1.6 if kind == "end" else 1.0)))
    t = 0.0
    for s in segs:
        if s["kind"] == "meme":
            s["len"] = s["meme"][2]
        s["start"] = t
        t += s["len"]
    total = t
    first = next(s["start"] for s in segs if s["kind"] == "slide")   # where the intro slide starts

    ins, vf, af, mix = [], [], [], []

    def add(args):
        ins.extend(args)
        return ins.count("-i") - 1

    def a(label_in, chain):
        af.append(f"[{label_in}]aformat=sample_rates=48000:channel_layouts=stereo,{chain}[a{len(mix)}]")
        mix.append(f"[a{len(mix)}]")

    ass = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "", "[V4+ Styles]",
           "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, "
           "StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
           "Style: Cap,Nirmala UI,78,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,6,0,2,60,60,70,1",
           "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]

    def ts(x):
        m, sec = divmod(x, 60)
        return f"0:{int(m):02d}:{sec:05.2f}"

    for i, s in enumerate(segs):
        L = s["len"]
        if s["kind"] == "meme":
            n, ss, ml, cap = s["meme"]
            k = add(["-ss", str(ss), "-t", f"{ml:.2f}", "-i", str(MEMES[n])])
            box = content_box(MEMES[n], ss, ml)
            vf.append(f"[{k}:v]fps={FPS},crop={box},split[m{i}a][m{i}b];"
                      f"[m{i}a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:3,eq=brightness=-0.2[m{i}bg];"
                      f"[m{i}b]scale=-2:{H}[m{i}fg];[m{i}bg][m{i}fg]overlay=(W-w)/2:0,"
                      f"tpad=stop_mode=clone:stop_duration={L:.2f},trim=0:{L:.2f},setpts=PTS-STARTPTS,setsar=1,format=yuv420p[s{i}]")
            a(f"{k}:a", f"atrim=0:{ml:.2f},afade=t=out:st={ml - 0.3:.2f}:d=0.3,adelay={int(s['start'] * 1000)}:all=1")
            ass.append(f"Dialogue: 0,{ts(s['start'])},{ts(s['start'] + L)},Cap,,0,0,0,,{{\\fad(120,120)}}{cap}")
        else:
            k = add(["-loop", "1", "-framerate", str(FPS), "-t", f"{L:.2f}", "-i", str(s["png"])])
            vf.append(f"[{k}:v]scale={W}:{H},setsar=1,format=yuv420p,fade=t=in:st=0:d=0.3[s{i}]")
            kv = add(["-i", str(s["voice"])])
            a(f"{kv}:a", f"volume=1.6,adelay={int((s['start'] + 0.4) * 1000)}:all=1")
            if WHOOSH.exists():
                kw = add(["-i", str(WHOOSH)])
                a(f"{kw}:a", f"atrim=0:1.2,volume=0.3,adelay={int(max(s['start'] - 0.5, 0) * 1000)}:all=1")
    if CHIME.exists():
        kc = add(["-i", str(CHIME)]); a(f"{kc}:a", f"atrim=0:2,volume=0.4,adelay={int((first + 0.1) * 1000)}:all=1")
    if STAB.exists():
        ks = add(["-i", str(STAB)]); a(f"{ks}:a", f"atrim=0:2.5,volume=0.35,adelay={int(segs[-1]['start'] * 1000)}:all=1")
    if BED.exists():
        kb = add(["-stream_loop", "-1", "-i", str(BED)])
        a(f"{kb}:a", f"atrim=0:{total:.2f},volume=0.10,afade=t=out:st={total - 2:.2f}:d=2,adelay={int(first * 1000)}:all=1")
    (OUT / "caps.ass").write_text("\n".join(ass), encoding="utf-8")
    subs = str(OUT / "caps.ass").replace("\\", "/").replace(":", "\\:")
    caps = f"ass='{subs}'," if HAVE_MEMES else ""   # captions exist only on the meme clips
    vf.append("".join(f"[s{i}]" for i in range(len(segs))) + f"concat=n={len(segs)}:v=1:a=0,{caps}"
              f"fade=t=out:st={total - 0.6:.2f}:d=0.6[vout]")
    af.append("".join(mix) + f"amix=inputs={len(mix)}:normalize=0:duration=longest,atrim=0:{total:.2f},"
              "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[aout]")
    video = OUT / "long.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-hide_banner", "-loglevel", "error", *ins, "-filter_complex", ";".join(vf + af),
                    "-map", "[vout]", "-map", "[aout]", "-c:v", "libx264", "-preset", "medium", "-crf", "22", "-maxrate", "6M",
                    "-bufsize", "12M", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                    "-t", f"{total:.2f}", str(video)], check=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(OUT / "slide0.png"), "-vf", "scale=1280:720", "-q:v", "3",
                    str(OUT / "thumb.jpg")], check=True)
    return video, segs, total


def script_for(jobs, segs):
    today = _today()
    chapters = ["0:00 ఈ వారం ఉద్యోగాలు"]
    job_segs = [s for s in segs if s.get("role") == "job"]
    for j, s in zip(jobs, job_segs):
        m, sec = divmod(int(s["start"]), 60)
        chapters.append(f"{m}:{sec:02d} {_short(j)}")
    body = []
    for i, j in enumerate(jobs, 1):
        posts = j["posts"] if str(j.get("posts", "")).isdigit() else "పలు (వివరాలు notification లో)"
        body.append(f"{i}. {j['org']}\n   💼 {j['post']}\n   👥 ఖాళీలు: {posts}\n   🎓 అర్హత: {j['qual']}\n"
                    + (f"   🎂 వయసు: {j['age']}\n" if j.get("age") else "")
                    + (f"   ⏰ చివరి తేదీ: {_d(j['last_date'])}\n" if j.get("last_date") else f"   📍 {j.get('location', '')}\n   🆔 {j['key']}\n")
                    + f"   🌐 {j['official_url']}\n"
                    + (f"   📄 {j['pdf']}\n" if j.get("pdf") else ""))
    tags = "#TeluguJobs #GovtJobs #APJobs #TSJobs #JobNotification"
    desc = (f"ఇప్పుడు apply చేయగల {len(jobs)} ఉద్యోగాలు (ప్రభుత్వ notifications అధికారిక PDF ల నుంచి, company jobs వాటి careers పేజీల నుంచి).\n\n"
            + "\n".join(chapters) + "\n\n" + "\n".join(body) + "\n"
            "⚠️ Apply చేసే ముందు అధికారిక notification పూర్తిగా చదవండి. ఉద్యోగం కోసం ఎవరికీ డబ్బులు కట్టకండి.\n"
            "🔔 రోజూ రాత్రి 11:11 కి కొత్త ప్రభుత్వ ఉద్యోగాలు.\n\n" + tags)
    ig = (f"📢 ఈ వారం ఉద్యోగాలు ({len(jobs)})\n\n"
          + "\n".join(f"{i}. {_short(j)} - " + (f"చివరి తేదీ {_d(j['last_date'])}" if j.get("last_date") else f"📍 {j.get('location', '')}")
                      for i, j in enumerate(jobs, 1))
          + "\n\nపూర్తి వివరాలు, official links: YouTube video description లో.\n"
          "⚠️ ఉద్యోగం కోసం ఎవరికీ డబ్బులు కట్టకండి.\n\n" + tags + " #Reels")
    names = {"state": "AP/TS ప్రభుత్వ", "central": "కేంద్ర ప్రభుత్వ", "bank": "బ్యాంక్", "software": "Software", "private": "Private"}
    kinds = ", ".join(dict.fromkeys(names[j.get("category", "state")] for j in jobs))   # only what is in the video
    title = f"ఈ వారం ఉద్యోగాలు | {len(jobs)} Jobs ({kinds}) | {today:%d-%m-%Y} | Telugu Jobs"
    return {"title": title[:100], "description": desc, "ig_caption": ig,
            "tags": ["telugu jobs", "govt jobs", "ap jobs", "ts jobs", "job notification", "weekly jobs telugu"]}


def _api(method, url, token, data=None, ctype="application/json"):
    req = urllib.request.Request(url, method=method, data=data, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "pdfdon-weekly",
        **({"Content-Type": ctype} if data is not None else {})})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise RuntimeError(f"GitHub {method} {url}: {e.code} {e.read()[:200]!r}") from None


def hand_over(token, files):
    """Put the finished files on the GitHub Release jobs-weekly-YYYYMMDD (replaced if it is already there)."""
    tag = f"jobs-long-{_today():%Y%m%d}"
    api = f"https://api.github.com/repos/{REPO}"
    old = _api("GET", f"{api}/releases/tags/{tag}", token)
    if old:
        _api("DELETE", f"{api}/releases/{old['id']}", token)
        _api("DELETE", f"{api}/git/refs/tags/{tag}", token)
    rel = _api("POST", f"{api}/releases", token, json.dumps({
        "tag_name": tag, "name": "Weekly jobs video (temporary)", "prerelease": True,
        "body": "Made on the laptop; posted and deleted by the 11:11 PM Daily Jobs run."}).encode())
    for f in files:
        ctype = {".mp4": "video/mp4", ".jpg": "image/jpeg", ".json": "application/json"}[f.suffix]
        _api("POST", f"https://uploads.github.com/repos/{REPO}/releases/{rel['id']}/assets?name={f.name}", token,
             f.read_bytes(), ctype)
    log(f"long video handed over to GitHub ({tag})")


def pick(posted, cats):
    """Open jobs of the day's categories; all open jobs when those are too few. At most 8."""
    every = open_jobs(posted or [])
    jobs = [j for j in every if j.get("category", "state") in cats]
    return (jobs if len(jobs) >= MIN_JOBS else every)[:8]


def render(jobs):
    video, segs, total = build(jobs)
    (OUT / "script.json").write_text(json.dumps(script_for(jobs, segs), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"made {video.name} ({len(jobs)} jobs, {total:.0f} s, {video.stat().st_size / 1e6:.1f} MB)")
    return video


def build_for_nightly(posted, cats):
    """For the nightly GitHub run when the laptop left no video: the folder with long.mp4, thumb.jpg and script.json,
    or None when fewer than 3 jobs are open."""
    jobs = pick(posted, cats)
    if len(jobs) < MIN_JOBS:
        print(f"  only {len(jobs)} open jobs - no long video today")
        return None
    render(jobs)
    return OUT


def main():
    dry, force = "--dry-run" in sys.argv, "--force" in sys.argv
    token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    if "--from" in sys.argv:   # test with a local file instead of the repo's list
        posted = json.loads(pathlib.Path(sys.argv[sys.argv.index("--from") + 1]).read_text(encoding="utf-8"))
    else:
        posted, _ = read_repo_json("state/jobs_posted.json", token)
    from .jobs import todays_plan
    fmt, cats = todays_plan()
    if fmt != "long" and not force:
        log("long video: today is not a long-video day"); return
    # The task runs several times on a long day (whenever the laptop is on); build only once.
    if not (dry or force) and _api("GET", f"https://api.github.com/repos/{REPO}/releases/tags/jobs-long-{_today():%Y%m%d}", token):
        log("long video: today's video is already on GitHub"); return
    if not (dry or force) and f"LONG:{_today().isoformat()}" in (read_repo_json("state/jobs_done.json", token)[0] or []):
        log("long video: today's video is already posted"); return
    jobs = pick(posted, cats)
    if len(jobs) < MIN_JOBS and not force:
        log(f"weekly: only {len(jobs)} open jobs - no roundup this week"); return
    if not jobs:
        log("weekly: no open jobs"); return
    video = render(jobs)
    if FINISHED.exists():
        shutil.copy2(video, FINISHED / f"Jobs Long {_today():%Y-%m-%d}.mp4")
    if dry:
        print("dry run - not handed over"); return
    hand_over(token, [video, OUT / "thumb.jpg", OUT / "script.json"])


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"weekly ERROR {type(e).__name__}: {e}")
        raise
