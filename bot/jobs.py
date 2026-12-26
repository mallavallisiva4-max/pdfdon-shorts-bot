"""Daily job-notification post (11:11 PM India time): a Telugu job card + Reel to Instagram and a Short to YouTube.

Automatic runs (laptop push / GitHub timer) make everything first and publish at JOBS_POST_AT (23:11 IST).
No new notification today: a "last chance" reminder for a posted job that closes in 2-4 days.
Weekly plan (SCHEDULE): one day a Short, one day a long video, one day a job card, each day with its own job
categories (AP/TS state, central govt, bank, software, permanent private). Long days: the laptop builds the
roundup video (with local sounds/memes) and leaves it on a GitHub Release "jobs-long-YYYYMMDD"; this run posts it
and deletes the release. After posting, bot/jobs_cleanup.py removes expired-job posts under 10K views.
Closed / not-recruitment notifications are remembered in state/jobs_closed.json so they are not re-checked daily.

Facts come from Gemini with Google Search, asked to confirm each notification on the official
website. A job is used only if its last date is still ahead, its official site is a government /
public-sector domain that answers, and it was not posted before. Text is written in our own words.
News sites are never copied (Eenadu, for example, blocks AI use in robots.txt; Google honours it).

    python -m bot.jobs                 # find, make, post
    python -m bot.jobs --dry-run       # find and make only
    python -m bot.jobs --sample        # make from a built-in sample (no Gemini), for testing the look
"""
import argparse
import asyncio
import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request

import edge_tts

ROOT = pathlib.Path(__file__).resolve().parent.parent
CARDS = ROOT / "cards"
SFX = ROOT / "stories" / "sfx"
DONE = ROOT / "state" / "jobs_done.json"
CLOSED = ROOT / "state" / "jobs_closed.json"   # key -> last date / reason; never checked again
POSTED = ROOT / "state" / "jobs_posted.json"   # facts of posted jobs (reminders, weekly roundup)
POST_AT = os.environ.get("JOBS_POST_AT", "23:11")   # India time
EARLIEST = "22:30"   # automatic runs before this only wait for the evening slot
OUT = ROOT / "out_jobs"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
OFFICIAL_SUFFIXES = (".gov.in", ".nic.in", ".ac.in", ".edu.in", ".res.in")
OFFICIAL_HOSTS = ("ibps.in", "sbi.co.in", "bankofbaroda.in", "eximbankindia.in", "powergrid.in", "rbi.org.in",
                  "rrbcdg.gov.in", "ssc.gov.in", "upsc.gov.in", "isro.gov.in", "drdo.gov.in", "aai.aero",
                  "licindia.in", "iocl.com", "ongcindia.com", "bel-india.in", "hal-india.co.in", "ntpc.co.in",
                  "nabard.org", "sidbi.in", "canarabank.com", "unionbankofindia.co.in", "pnbindia.in",
                  "indianbank.in", "bankofindia.co.in", "centralbankofindia.co.in", "idbibank.in", "tsrtc.telangana.gov.in")

SAMPLE = {"org": "ఆంధ్రప్రదేశ్ పబ్లిక్ సర్వీస్ కమిషన్ (APPSC)", "posts": "720", "post": "గ్రూప్-2 సర్వీసెస్ (ఎగ్జిక్యూటివ్, నాన్-ఎగ్జిక్యూటివ్)",
          "qual": "ఏదైనా డిగ్రీ", "last_date": "2026-11-30", "official_url": "https://psc.ap.gov.in", "age": "18–42 సంవత్సరాలు"}

SYSTEM = """You find NEW government job notifications useful for candidates from Andhra Pradesh and Telangana:
state jobs (APPSC, TGPSC, AP/TS police, DSC, health, courts, district recruitment) and all-India jobs
(SSC, RRB, UPSC, IBPS, SBI, RBI, public sector banks and PSUs, defence). Use Google Search.
Rules:
- Only notifications whose application LAST DATE is after {today}.
- Confirm each one on the OFFICIAL website of the recruiting body; give that official URL (a gov.in / nic.in / ac.in
  site or the organisation's own site). Never give a news, coaching or job-portal site as official_url.
- Facts only, written in your own simple Telugu words. Do not copy sentences from any news site.
- If a number or date is not confirmed, leave the job out.
Answer with ONLY a JSON array (no other text) of up to 6 objects:
{{"org": "organisation name in Telugu (short English abbreviation in brackets)", "posts": "total vacancies as digits",
 "post": "post name(s) in Telugu, short", "qual": "qualification in Telugu, short", "age": "age limit in Telugu or empty",
 "last_date": "YYYY-MM-DD", "official_url": "https://..."}}"""


def _today():
    return dt.datetime.now(IST).date()


def _host(url):
    return (urllib.parse.urlparse(url).hostname or "").lower().removeprefix("www.")


def _official(url):
    h = _host(url)
    return bool(h) and (h.endswith(OFFICIAL_SUFFIXES) or h in OFFICIAL_HOSTS or any(h.endswith("." + o) for o in OFFICIAL_HOSTS))


def _reachable(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.status < 400
    except Exception as e:  # some government sites block bots or have bad certificates
        print(f"    {url} not reachable ({type(e).__name__})")
        return False


def _key(j):
    return f"{_host(j['official_url'])}|{j['posts']}|{j['last_date']}"


EXTRACT_SYSTEM = """You read an official Indian government recruitment notification (text from its PDF) and
pull out the key facts for a Telugu job card. Use ONLY what the text says; never guess.
- posts: total number of vacancies as digits (sum if the text gives a total; "" if not stated)
- last_date: last date for submitting the online application, as YYYY-MM-DD ("" if not stated)
- post: post name(s) in simple Telugu, short (keep English abbreviations in brackets)
- qual: educational qualification in simple Telugu, one short line
- age: age limit in Telugu, short ("" if not stated)
- is_recruitment: false if this is not a new recruitment notification (results, corrigendum, exam schedule, etc.)
Write the Telugu in your own words."""

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "is_recruitment": {"type": "boolean"},
        "posts": {"type": "string"},
        "last_date": {"type": "string"},
        "post": {"type": "string"},
        "qual": {"type": "string"},
        "age": {"type": "string"},
    },
    "required": ["is_recruitment", "posts", "last_date", "post", "qual", "age"],
}


def _date_in_text(iso, text):
    """The date must really be printed in the notification (dd/mm/yyyy, dd-mm-yyyy, dd.mm.yyyy)."""
    d = dt.date.fromisoformat(iso)
    pats = [f"{d.day:02d}{s}{d.month:02d}{s}{d.year}" for s in "/-."] + [f"{d.day}{s}{d.month}{s}{d.year}" for s in "/-."]
    return any(p in text for p in pats)


PRIVATE_SYSTEM = """You read a job opening from a company's own careers page and write the key facts for a Telugu job card.
Use ONLY what the text says; never guess.
- is_job: false if this is not a real full-time job opening (internship, contract, event, general talent pool)
- post: the role in simple Telugu, short (keep the English job title in brackets)
- qual: required education and experience in simple Telugu, one short line (e.g. "B.Tech / డిగ్రీ, 2+ ఏళ్ల అనుభవం");
  "" if not stated
Write the Telugu in your own words."""

PRIVATE_SCHEMA = {
    "type": "object",
    "properties": {"is_job": {"type": "boolean"}, "post": {"type": "string"}, "qual": {"type": "string"}},
    "required": ["is_job", "post", "qual"],
}

CATEGORY_TAG = {"state": "📢 AP / TS ప్రభుత్వ ఉద్యోగం", "central": "🏛️ కేంద్ర ప్రభుత్వ ఉద్యోగం", "bank": "🏦 బ్యాంక్ ఉద్యోగం",
                "software": "💻 Software ఉద్యోగం", "private": "🏢 Private ఉద్యోగం (Permanent)"}
CATEGORY_TAGS = {"state": "#APJobs #TSJobs #APPSC #TGPSC", "central": "#CentralGovtJobs #SarkariNaukri",
                 "bank": "#BankJobs #BankingJobs", "software": "#SoftwareJobs #ITJobs #HyderabadJobs",
                 "private": "#PrivateJobs #HyderabadJobs"}

# User's weekly plan (2026-12-08): format per day, categories tried first that day (IST weekday, Monday = 0).
# short = animated Short (YouTube) + Reel; card = job card image (Instagram) + card Short (YouTube);
# long = roundup video the laptop builds (Release jobs-long-YYYYMMDD); without it the day falls back to a Short.
SCHEDULE = {0: ("short", ["state"]), 1: ("long", ["central", "bank"]), 2: ("card", ["software"]),
            3: ("short", ["bank"]), 4: ("long", ["state", "private"]), 5: ("card", ["central"]),
            6: ("short", ["software", "private"])}


def todays_plan(day=None):
    return SCHEDULE[(day or _today()).weekday()]


def _company_facts(c, closed, key):
    from . import gemini
    facts = gemini.ask_json(PRIVATE_SYSTEM, f"Company: {c['org']}\nJob title: {c['title']}\nLocation: {c['location']}\n\n{c['text']}",
                            PRIVATE_SCHEMA)
    if not facts:
        print("    no answer from Gemini"); return None
    if not facts.get("is_job"):
        print("    not a full-time opening"); closed[key] = "not-a-job"; return None
    return {"key": key, "source": c["source"], "category": c["category"], "org": c["org"], "posts": "",
            "post": facts["post"] or c["title"], "qual": facts.get("qual", ""), "age": "", "last_date": "",
            "location": c["location"], "posted": c["posted"], "official_url": c["url"], "job_id": c["id"]}


def find_job(done, closed=None, prefer=()):
    """First open job not posted before, with checked facts. Government: still-open notification whose facts and
    last date are in its official PDF. Companies: a full-time opening on the company's own job board.
    closed (dict) is filled with notifications found closed / not a recruitment, so later runs skip them."""
    from . import gemini, job_sources
    closed = {} if closed is None else closed
    today = _today()
    tried = {"gov": 0, "company": 0}   # separate budgets: stale govt PDFs must not hide open company jobs
    for c in job_sources.categorized(prefer):
        key = f"{c['source']}:{c['id']}"
        if key in done or key in closed:
            continue
        if c["end_date"]:
            try:
                if dt.datetime.strptime(c["end_date"], "%d/%m/%Y").date() <= today:
                    closed[key] = c["end_date"]
                    continue  # closed (TGPSC gives the date in its list)
            except ValueError:
                pass
        kind = "company" if c.get("category") in ("software", "private") else "gov"
        if tried[kind] >= (8 if kind == "gov" else 4):
            if all(tried[k] >= (8 if k == "gov" else 4) for k in tried):
                break
            continue
        tried[kind] += 1
        print(f"  checking [{c.get('category')}] {key}: {c['title'][:90]}")
        if c.get("category") in ("software", "private"):
            job = _company_facts(c, closed, key)
            if job:
                return job
            continue
        try:
            text = c.get("text") or job_sources.pdf_text(c["url"])
        except Exception as e:
            print(f"    PDF not readable ({type(e).__name__})"); continue
        if len(text) < 500:
            print("    PDF has no text (scanned) - skipped"); continue
        facts = gemini.ask_json(EXTRACT_SYSTEM, f"Notification title: {c['title']}\n\n{text}", EXTRACT_SCHEMA)
        if not facts:
            print("    no answer from Gemini"); continue
        if not facts.get("is_recruitment"):
            print("    not a recruitment notification"); closed[key] = "not-recruitment"; continue
        posts = str(facts.get("posts", "")).replace(",", "").strip()
        last = str(facts.get("last_date", ""))[:10]
        if not posts.isdigit() or int(posts) < 1 or not re.search(rf"(?<!\d){posts}(?!\d)", text.replace(",", "")):
            # the total is not written in the PDF (only a subject-wise table): post without a number, never a guessed one
            print(f"    total vacancies ({posts or '-'}) not written in the PDF - posting without a number")
            posts = ""
        try:
            if dt.date.fromisoformat(last) <= today + dt.timedelta(days=1):
                print(f"    last date {last} passed or too close")
                if _date_in_text(last, text):
                    closed[key] = last   # really printed in the PDF: closed for good
                continue
        except ValueError:
            print("    no valid last date - skipped"); continue
        if not _date_in_text(last, text):
            print(f"    last date {last} not found in the PDF - skipped"); continue
        return {"key": key, "source": c["source"], "category": c.get("category", "state"), "org": c["org"], "posts": posts,
                "post": facts["post"], "qual": facts["qual"], "age": facts.get("age", ""), "last_date": last,
                "official_url": c["site"], "pdf": c["url"]}
    return None


def _date_te(iso):
    d = dt.date.fromisoformat(iso[:10])
    return d.strftime("%d-%m-%Y")


async def _voice(text, path):
    await edge_tts.Communicate(text, voice="te-IN-MohanNeural", rate="+0%").save(str(path))


def _duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return float(out.strip())


def _fields(job, kind):
    company = not job.get("last_date")
    days = 0 if company else (dt.date.fromisoformat(job["last_date"][:10]) - _today()).days
    return {"org": job["org"], "posts": job["posts"], "post": job["post"], "qual": job["qual"], "days": days,
            "date": "" if company else _date_te(job["last_date"]), "site": _host(job["official_url"]), "age": job.get("age", ""),
            "kind": kind, "tag": CATEGORY_TAG.get(job.get("category", "state"), ""), "company": company,
            "location": job.get("location", ""), "posted": _date_te(job["posted"]) if job.get("posted") else ""}


def _say(job, kind, days):
    if not job.get("last_date"):
        return (f"{job['org']} లో కొత్త ఉద్యోగం. {job['post']}. ప్రదేశం: {job.get('location', '')}. "
                + (f"అర్హత: {job['qual']}. " if job.get("qual") else "")
                + "కంపెనీ అధికారిక careers పేజీలోనే apply చేయండి. లింక్ description లో ఉంది. ఉద్యోగం కోసం ఎవరికీ డబ్బులు కట్టకండి.")
    count = f"మొత్తం {job['posts']} పోస్టులు" if job['posts'] else "పలు పోస్టులు"
    if kind == "reminder":
        return (f"చివరి అవకాశం! {job['org']}. {job['post']}. దరఖాస్తుకు ఇంకా {days} రోజులు మాత్రమే ఉన్నాయి. "
                f"చివరి తేదీ {_date_te(job['last_date'])}. {count}. అర్హత: {job['qual']}. "
                "ఇంకా apply చేయకపోతే, ఈరోజే అధికారిక వెబ్‌సైట్‌లో దరఖాస్తు చేయండి. ఎవరికీ డబ్బులు కట్టకండి.")
    return (f"{job['org']}. {job['post']}. {count}. అర్హత: {job['qual']}. "
            f"దరఖాస్తుకు చివరి తేదీ {_date_te(job['last_date'])}. పూర్తి వివరాలు అధికారిక వెబ్‌సైట్‌లో చూసి, అక్కడే దరఖాస్తు చేయండి. "
            "ఎవరికీ డబ్బులు కట్టకండి.")


def make(job, kind="new", fmt="short"):
    """kind: new | reminder. fmt: short (animated page recorded) | card (the job card image as a Short)."""
    from playwright.sync_api import sync_playwright
    import time
    OUT.mkdir(exist_ok=True)
    fields = _fields(job, kind)
    voice = OUT / "voice.mp3"
    asyncio.run(_voice(_say(job, kind, fields["days"]), voice))
    total = round(_duration(voice) + 2.5, 2)

    channel = os.environ.get("STORY_CHROME")
    card, frame, clip, skip = OUT / "job.jpg", OUT / "frame.png", None, 0.0
    with sync_playwright() as p:
        b = p.chromium.launch(channel=channel or None, headless=True)
        page = b.new_page(viewport={"width": 1080, "height": 1350})
        page.goto((CARDS / "jobcard.html").as_uri())
        page.evaluate("j => window.fill(j)", fields)
        page.wait_for_timeout(600)
        page.screenshot(path=str(card), type="jpeg", quality=92)
        if fmt == "short":   # record the animated page (the animation starts when fill() runs)
            try:
                rec = OUT / "rec"
                ctx = b.new_context(viewport={"width": 1080, "height": 1920}, record_video_dir=str(rec),
                                    record_video_size={"width": 1080, "height": 1920})
                t0 = time.monotonic()
                page = ctx.new_page()
                page.goto((CARDS / "jobshort.html").as_uri())
                page.wait_for_timeout(300)
                skip = time.monotonic() - t0
                page.evaluate("j => window.fill(j)", fields)
                page.wait_for_timeout(int(total * 1000) + 500)
                page.screenshot(path=str(frame))
                ctx.close()
                clip = page.video.path()
            except Exception as e:  # recording failed: fall back to the card
                print(f"  animation recording failed ({type(e).__name__}: {str(e)[:200]}) - using the card")
        b.close()

    video = OUT / "job.mp4"
    if clip:
        inputs = ["-ss", f"{skip:.2f}", "-i", str(clip)]
        vid = "[0:v]fps=30,scale=1080:1920,format=yuv420p,tpad=stop_mode=clone:stop_duration=3[vid]"
    else:   # card day (or failed recording): the card on a blurred copy of itself, slow zoom
        inputs = ["-loop", "1", "-framerate", "30", "-i", str(card)]
        vid = ("[0:v]split[a][b];[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=30:3,"
               "eq=brightness=-0.25[bg];[b]scale=1040:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,"
               "zoompan=z='min(1+0.0005*on,1.05)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=1080x1920:fps=30,"
               "format=yuv420p[vid]")
    inputs += ["-i", str(voice)]
    parts, mix = ["[1:a]adelay=600|600,apad[v]"], ["[v]"]
    bed = SFX / "newsbed.mp3"
    if bed.exists():
        inputs += ["-stream_loop", "-1", "-i", str(bed)]
        parts.append(f"[2:a]volume=0.12,afade=t=out:st={total - 1.5:.2f}:d=1.5[m]"); mix.append("[m]")
    # whoosh when the page opens, a soft ding when the last-date tile appears (jobshort.html: 3.1 s + 0.3 s)
    for path, at, vol in ((SFX / "whoosh.mp3", 0.0, 0.45), (SFX / "ding.mp3", 3.4 if clip else 1.0, 0.4)):
        if path.exists():
            n = inputs.count("-i")
            inputs += ["-i", str(path)]
            ms = int(at * 1000)
            parts.append(f"[{n}:a]volume={vol},adelay={ms}|{ms}[x{n}]"); mix.append(f"[x{n}]")
    aud = ";".join(parts) + ";" + "".join(mix) + f"amix=inputs={len(mix)}:normalize=0:duration=first[a]"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", f"{vid};{aud}",
                    "-map", "[vid]", "-map", "[a]", "-t", str(total), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-crf", "22", "-c:a", "aac", "-b:a", "160k", str(video)], check=True)
    return card, video


HASHTAGS = "#TeluguJobs #GovtJobs #JobNotification"


def texts(job, kind="new"):
    cat = job.get("category", "state")
    tags_line = f"#TeluguJobs {CATEGORY_TAGS.get(cat, '')} #JobNotification"
    warn = "⚠️ ఉద్యోగం కోసం ఎవరికీ డబ్బులు కట్టకండి. Apply చేసే ముందు అధికారిక పేజీ పూర్తిగా చదవండి.\n🔔 రోజూ రాత్రి 11:11 కి కొత్త ఉద్యోగాలు.\n\n"
    if not job.get("last_date"):   # company opening
        title = f"{CATEGORY_TAG[cat].split()[0]} {job['org']}: {job['post']} | {job.get('location', '')} #Shorts"
        desc = (f"{CATEGORY_TAG[cat]}\n{job['org']}\n💼 ఉద్యోగం: {job['post']}\n📍 ప్రదేశం: {job.get('location', '')}\n"
                + (f"🎓 అర్హత: {job['qual']}\n" if job.get("qual") else "")
                + (f"📅 Post చేసిన తేదీ: {_date_te(job['posted'])}\n" if job.get("posted") else "")
                + f"🔗 అధికారిక careers పేజీ (ఇక్కడే apply): {job['official_url']}\n🆔 {job['key']}\n\n" + warn + f"{tags_line} #Shorts")
        return {"title": title[:100], "description": desc, "tags": ["telugu jobs", f"{cat} jobs", "hyderabad jobs", "jobs telugu"]}
    date = _date_te(job["last_date"])
    n = f"{job['posts']} " if job['posts'] else ""
    if kind == "reminder":
        days = (dt.date.fromisoformat(job["last_date"][:10]) - _today()).days
        title = f"⏰ చివరి అవకాశం! {job['org']}: {n}ఉద్యోగాలు | ఇంకా {days} రోజులే #Shorts"
        head = f"⏰ చివరి అవకాశం - దరఖాస్తుకు ఇంకా {days} రోజులు మాత్రమే!\n\n"
    else:
        title = f"{CATEGORY_TAG.get(cat, '📢').split()[0]} {job['org']}: {n}ఉద్యోగాలు | చివరి తేదీ {date} #Shorts"
        head = ""
    desc = (head + f"{CATEGORY_TAG.get(cat, '')}\n{job['org']}\n💼 పోస్టు: {job['post']}\n👥 ఖాళీలు: {job['posts'] or 'పలు (వివరాలు notification లో)'}\n"
            f"🎓 అర్హత: {job['qual']}\n"
            + (f"🎂 వయసు: {job['age']}\n" if job.get("age") else "")
            + f"⏰ చివరి తేదీ: {date}\n🌐 అధికారిక వెబ్‌సైట్: {job['official_url']}\n"
            + (f"📄 అధికారిక notification: {job['pdf']}\n" if job.get("pdf") else "") + "\n" + warn + f"{tags_line} #Shorts")
    tags = ["telugu jobs", "govt jobs", "ap jobs", "ts jobs", "job notification", "sarkari naukri telugu"]
    return {"title": title[:100], "description": desc, "tags": tags}


def _output(key, value):
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"{key}={value}\n")


def _load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _push_state(path, data, message):
    """Save a state file straight to the repo through the GitHub API (on GitHub), so the workflow's own
    'Remember the job' commit (jobs_done.json only) is not disturbed. Locally it just writes the file."""
    import base64
    import time
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GH_TOKEN")
    body = json.dumps(data, ensure_ascii=False, indent=1)
    if not (repo and token):
        (ROOT / path).write_text(body, encoding="utf-8")
        return
    url = f"https://api.github.com/repos/{repo}/contents/{path}"
    head = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "pdfdon-jobs"}
    for attempt in range(3):
        try:
            sha = None
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=head), timeout=30) as r:
                    sha = json.loads(r.read())["sha"]
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
            put = {"message": message, "content": base64.b64encode(body.encode("utf-8")).decode()}
            if sha:
                put["sha"] = sha
            req = urllib.request.Request(url, method="PUT", data=json.dumps(put).encode(), headers=head)
            urllib.request.urlopen(req, timeout=60).close()
            print(f"  saved {path}")
            return
        except Exception as e:   # a parallel commit changed the file: read it again and retry
            print(f"  saving {path} failed ({type(e).__name__}: {str(e)[:120]}) - try {attempt + 1}")
            time.sleep(5)


def find_reminder(posted):
    """A posted government job that closes in 2-4 days and was not reminded yet (the soonest first)."""
    today, best = _today(), None
    for j in posted:
        try:
            days = (dt.date.fromisoformat(j["last_date"][:10]) - today).days
        except (KeyError, ValueError):
            continue
        if not j.get("reminded") and 2 <= days <= 4 and (best is None or j["last_date"] < best["last_date"]):
            best = j
    return best


def _long_tag():
    return f"jobs-long-{_today():%Y%m%d}"


def _long_ready():
    """Did the laptop leave today's long video on a GitHub Release?"""
    try:
        return subprocess.run(["gh", "release", "view", _long_tag()], capture_output=True).returncode == 0
    except OSError:   # no gh here (local test)
        return False


def _build_long(posted, prefer):
    """The laptop left no long video today: make one here (slides, voice, our own sounds). None if it can't be made."""
    try:
        from . import jobs_weekly
        return jobs_weekly.build_for_nightly(posted, prefer)
    except Exception as e:   # never lose the day's post over this: the caller posts a Short instead
        print(f"  long video could not be made ({type(e).__name__}: {str(e)[:300]})")
        return None


def post_long(dry_run, folder=None):
    """folder: a video made in this run; without it, the laptop's video is taken from the GitHub Release."""
    tag, from_release = _long_tag(), folder is None
    if from_release:
        folder = OUT / "long"
        folder.mkdir(parents=True, exist_ok=True)
        subprocess.run(["gh", "release", "download", tag, "-D", str(folder), "--clobber"], check=True)
    script = json.loads((folder / "script.json").read_text(encoding="utf-8"))
    video, thumb = folder / "long.mp4", folder / "thumb.jpg"
    print(f"Long video: {script['title']}")
    if dry_run:
        print("  dry run - not posting the long video"); return
    from . import instagram, youtube_upload
    video_id = youtube_upload.upload(video, thumb if thumb.exists() else video, script, privacy="public")
    print(f"YouTube long: https://youtu.be/{video_id}")
    if from_release:
        subprocess.run(["gh", "release", "delete", tag, "--yes", "--cleanup-tag"], check=False)   # posted: never again
    if instagram.configured():
        try:
            print(f"Instagram long Reel: {instagram.publish(video, script, text=script.get('ig_caption') or script['description'])}")
        except Exception as e:
            print(f"Instagram long failed: {e}")


def _wait_for_slot():
    now = dt.datetime.now(IST)
    h, m = (int(x) for x in POST_AT.split(":"))
    at = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if now < at:
        secs = (at - now).total_seconds()
        print(f"Ready. Waiting {secs / 60:.1f} min to publish at {POST_AT} India time", flush=True)
        import time
        time.sleep(secs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--sample", action="store_true")
    ap.add_argument("--kind", default="new", choices=["new", "reminder"], help="with --sample: which look to make")
    ap.add_argument("--format", choices=["short", "card", "long"], help="override today's format (testing)")
    ap.add_argument("--no-cleanup", action="store_true")
    args = ap.parse_args()
    done = _load(DONE, [])
    closed = _load(CLOSED, {})
    posted = _load(POSTED, [])
    # automatic = laptop push, GitHub timer, or the nightly outside timer (cron-job.org -> workflow_dispatch nightly=true)
    auto = (os.environ.get("GITHUB_EVENT_NAME") in ("push", "schedule") or os.environ.get("JOBS_NIGHTLY") == "true") \
        and not (args.dry_run or args.sample)
    if auto and dt.datetime.now(IST).strftime("%H:%M") < EARLIEST:
        print(f"Job posts go up at {POST_AT} India time - nothing to do at this hour.")
        return
    fmt, prefer = todays_plan()
    fmt = args.format or fmt
    print(f"Today's plan: {fmt}, categories first: {', '.join(prefer)}")
    long_folder = None
    long_ready = fmt == "long" and not args.sample and _long_ready()
    if fmt == "long" and not long_ready and not args.sample:
        print("  no long video from the laptop today - making it here")
        long_folder = _build_long(posted, prefer)
        long_ready = long_folder is not None
    if fmt == "long" and not long_ready:
        print("  no long video today - posting a Short instead")
        fmt = "short"
    job = kind = None
    if not long_ready:
        if args.sample:
            job, kind = dict(SAMPLE, category="state", last_date=(_today() + dt.timedelta(days=3 if args.kind == "reminder" else 20)).isoformat()), args.kind
        else:
            before = len(closed)
            job, kind = find_job(done, closed, prefer), "new"
            if len(closed) != before:
                print(f"  {len(closed) - before} closed / not-recruitment notifications remembered")
                if not args.dry_run:
                    _push_state("state/jobs_closed.json", closed, "Jobs: remember closed notifications")
            if not job:
                job, kind = find_reminder(posted), "reminder"
                if job:
                    print("No new job - last-chance reminder instead")
    if not job and not long_ready:
        print("No new, confirmed job today - nothing posted")
    if job:
        print(f"Job ({kind}, {fmt}, {job.get('category')}): {job['org']} | {job['post'][:50]} | {job.get('last_date') or job.get('location')}")
        card, video = make(job, kind, fmt)
        script = texts(job, kind)
        (OUT / "post.json").write_text(json.dumps({"job": job, "kind": kind, "format": fmt, **script}, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"  made {card.name}, {video.name} ({_duration(video):.0f} s)")
    if args.dry_run or args.sample:
        print("Dry run - not posting")
        if long_ready:
            post_long(dry_run=True, folder=long_folder)
        if not args.no_cleanup and not args.sample:
            from . import jobs_cleanup
            jobs_cleanup.run("report")
        return
    if auto and (job or long_ready):
        _wait_for_slot()
    from . import instagram, youtube_upload
    if job:
        video_id = youtube_upload.upload(video, card, script, privacy="public")
        print(f"YouTube: https://youtube.com/shorts/{video_id}")
        if kind == "new":
            done.append(job.get("key") or _key(job))
            DONE.write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
            _output("saved", "true")
            posted.append({**job, "posted_on": _today().isoformat(), "format": fmt, "youtube": video_id})
        else:
            job["reminded"] = _today().isoformat()
        _push_state("state/jobs_posted.json", posted, "Jobs: posted job facts")
        if instagram.configured():
            caption = script["description"].replace("#Shorts", "#Reels")
            try:
                if fmt == "card":
                    print(f"Instagram card: {instagram.publish_image(card, caption)}")
                else:
                    print(f"Instagram Reel: {instagram.publish(video, script, text=caption)}")
            except Exception as e:
                print(f"Instagram failed: {e}")
    if long_ready:
        post_long(dry_run=False, folder=long_folder)
        done.append(f"LONG:{_today().isoformat()}")   # lets the workflow record "Job posted" for today
        DONE.write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
        _output("saved", "true")
    if not args.no_cleanup:
        try:
            from . import jobs_cleanup
            jobs_cleanup.run()
        except Exception as e:
            print(f"Cleanup failed: {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
