"""Readers for official recruitment pages (public lists of notifications with PDF links).

Each reader returns newest-first dicts: {source, id, title, url (PDF), site, org, end_date (or "")}.
Government sites often have broken TLS chains, so certificates are not checked here; these are
public read-only pages and nothing is sent to them.
"""
import datetime as dt
import io
import re
import ssl
import urllib.parse
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130 PDFDonTeluguJobsBot"}
_CTX = ssl.create_default_context()
_CTX.check_hostname = False
_CTX.verify_mode = ssl.CERT_NONE


def fetch(url, limit=15_000_000):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60, context=_CTX) as r:
        return r.read(limit)


def _clean(s):
    return re.sub(r"<[^>]+>|&nbsp;|\s+", " ", s).replace("&amp;", "&").strip()


def appsc():
    base = "https://portal-psc.ap.gov.in/HomePages/RecruitmentNotifications.aspx"
    html = fetch(base).decode("utf-8", "ignore")
    out = []
    for href, text in re.findall(r'<a[^>]+href="([^"]+\.pdf)"[^>]*>(.*?)</a>', html, re.S | re.I):
        text = _clean(text)
        m = re.match(r"Notification No\.?\s*(\d+/\d{4})\s*,?\s*Dated\s*:?\s*(\d{2}/\d{2}/\d{4})", text, re.I)
        if not m:
            continue
        dated = dt.datetime.strptime(m.group(2), "%d/%m/%Y").date()
        if (dt.date.today() - dated).days > 60:
            continue  # old notification; its last date has long passed
        out.append({"source": "APPSC", "id": f"{m.group(1)}@{m.group(2)}", "title": text, "url": urllib.parse.urljoin(base, href),
                    "site": "https://psc.ap.gov.in", "org": "ఆంధ్రప్రదేశ్ పబ్లిక్ సర్వీస్ కమిషన్ (APPSC)", "end_date": "",
                    "dated": dated})
    out.sort(key=lambda d: d["dated"], reverse=True)
    for d in out:
        d.pop("dated")
    return out


def tgpsc():
    base = "https://websitenew.tgpsc.gov.in/directRecruitment"
    html = fetch(base).decode("utf-8", "ignore")
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        text = _clean(row)
        m = re.search(r"(\d{2}/[A-Z]{1,3}/[A-Z]{1,3}/\d{4})\s*-\s*(.+?)(?:Start Date|$)", text)
        pdf = re.search(r'href="(/preview/[^"]+)"', row)
        if not m or not pdf:
            continue
        end = re.search(r"End Date\s*(\d{2}/\d{2}/\d{4})", text)
        out.append({"source": "TGPSC", "id": m.group(1), "title": m.group(2).strip(), "url": urllib.parse.urljoin(base, pdf.group(1)),
                    "site": "https://www.tgpsc.gov.in", "org": "తెలంగాణ పబ్లిక్ సర్వీస్ కమిషన్ (TGPSC)",
                    "end_date": end.group(1) if end else ""})
    return out


SSC_API = ("https://ssc.gov.in/api/general-website/portal/notice-boards?page=1&limit=40&contentType=notice-boards"
           "&key=createdAt&order=DESC&isAttachment=true&language=english"
           "&attributes=id,headline,examId,contentType,redirectUrl,startDate,endDate,language,createdAt")
# Notice-board items that are never a new recruitment (answer keys, admit cards, results, ...)
SSC_SKIP = re.compile(r"answer key|admission certificate|admit card|city of exam|result|marks|re-exam|reschedul|"
                      r"pet/pst|advisory|corrigendum|addendum|debarred|scribe|typing test|skill test|final vacanc|"
                      r"tentative vacanc|scheduling|schedule of|exam date|document verification|\bdv\b|selection list|merit list|departmental", re.I)


def ssc():
    """Staff Selection Commission notice board (an Angular site; this is the JSON API its pages call)."""
    import json
    data = json.loads(fetch(SSC_API).decode("utf-8", "ignore")).get("data") or []
    out = []
    for r in data:
        title = re.sub(r"\s+", " ", r.get("headline") or "").strip()
        pdfs = [a for a in (r.get("attachments") or []) if str(a.get("fileName", "")).lower().endswith(".pdf")]
        if not title or not pdfs or SSC_SKIP.search(title):
            continue
        created = dt.date.fromisoformat(r["createdAt"][:10])
        if (dt.date.today() - created).days > 45:
            continue
        path = pdfs[0]["path"].replace("\\", "/")
        out.append({"source": "SSC", "id": r["id"], "title": title,
                    "url": "https://ssc.gov.in/api/attachment/" + urllib.parse.quote(path),
                    "site": "https://ssc.gov.in", "org": "స్టాఫ్ సెలక్షన్ కమిషన్ (SSC)", "end_date": r.get("endDate") and
                    dt.date.fromisoformat(r["endDate"][:10]).strftime("%d/%m/%Y") or ""})
    return out


def ap_inbox():
    """APPSC notifications sent by the user's laptop (AP sites block foreign servers). Text is included."""
    import json
    import pathlib
    path = pathlib.Path(__file__).resolve().parent.parent / "state" / "ap_inbox.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8")).get("items", [])


def _direct_or_inbox(read, source):
    """Direct read when the site answers, else what the laptop sent for that source.

    Even when the list page answers, the PDFs often don't (AP/TS sites block foreign servers), so the PDF
    text the laptop already downloaded is attached to the matching notifications, and laptop items missing
    from the direct list are added too. Items with text come first."""
    inbox = [x for x in ap_inbox() if x.get("source") == source]
    try:
        items = read()
    except Exception as e:
        print(f"  {source} direct read failed ({type(e).__name__}) - using the laptop inbox")
        return inbox
    texts = {x["id"]: x for x in inbox if x.get("text")}
    for it in items:
        if it["id"] in texts:
            it["text"] = texts[it["id"]]["text"]
    seen = {it["id"] for it in items}
    with_text = [it for it in items if it.get("text")] + [x for x in inbox if x["id"] not in seen]
    without = [it for it in items if not it.get("text")]
    print(f"  {source}: {len(with_text)} with laptop PDF text first, then {len(without)} direct-only")
    return with_text + without


def appsc_any():
    return _direct_or_inbox(appsc, "APPSC")


def tgpsc_any():
    return _direct_or_inbox(tgpsc, "TGPSC")


READERS = [appsc_any, tgpsc_any, ssc]


def candidates():
    """All sources, interleaved newest-first, so AP and TS take turns."""
    lists = []
    for read in READERS:
        try:
            items = read()
            print(f"  {read.__name__}: {len(items)} notifications")
            lists.append(items)
        except Exception as e:  # one broken site must not stop the others
            print(f"  {read.__name__} failed: {type(e).__name__}: {str(e)[:120]}")
    out = []
    for i in range(max((len(x) for x in lists), default=0)):
        out += [x[i] for x in lists if i < len(x)]
    return out


def pdf_text(url, pages=8, chars=14000):
    from pypdf import PdfReader
    data = fetch(url)
    if not data.startswith(b"%PDF"):
        return ""
    reader = PdfReader(io.BytesIO(data))
    text = "\n".join((p.extract_text() or "") for p in reader.pages[:pages])
    return re.sub(r"[ \t]+", " ", text)[:chars]


# ---------------------------------------------------------------------------------------------------------------
# More categories (2026-12-08). Every candidate carries "category": state | central | bank | software | private.
# Government pages that just list PDFs share one reader; the facts still come from the PDF itself (jobs.py checks
# the last date is printed in it). Company job boards (Lever / Greenhouse public APIs) are the companies' own data.
# ---------------------------------------------------------------------------------------------------------------
PDF_INC = re.compile(r"advertisement|advt|recruit|engagement|notification|vacanc|walk.?in", re.I)
PDF_EXC = re.compile(r"result|cut.?off|marks|\blist\b|handout|corrigendum|addendum|cancel|interview schedule|admit|call letter|"
                     r"answer key|syllabus|extension|postpone|shortlist|selected|rules|indicative|faculty|certificate|format|application form|"
                     r"annex|date notification|training|psychometric|proficiency|hindi advertisement", re.I)

# (source, category, list page, org in Telugu, official site)
PDF_PAGES = [
    ("NABARD", "bank", "https://www.nabard.org/careers-notices1.aspx?cid=693&id=26",
     "నాబార్డ్ - నేషనల్ బ్యాంక్ ఫర్ అగ్రికల్చర్ అండ్ రూరల్ డెవలప్‌మెంట్ (NABARD)", "https://www.nabard.org"),
    ("CANARA", "bank", "https://canarabank.com/pages/Recruitment", "కెనరా బ్యాంక్ (Canara Bank)", "https://canarabank.com"),
    ("BEL", "central", "https://bel-india.in/job-notifications/", "భారత్ ఎలక్ట్రానిక్స్ లిమిటెడ్ (BEL)", "https://bel-india.in"),
    ("ECIL", "central", "https://www.ecil.co.in/jobs.html", "ఎలక్ట్రానిక్స్ కార్పొరేషన్ ఆఫ్ ఇండియా లిమిటెడ్ (ECIL), హైదరాబాద్", "https://www.ecil.co.in"),
    ("AAI", "central", "https://www.aai.aero/en/careers/recruitment", "ఎయిర్‌పోర్ట్స్ అథారిటీ ఆఫ్ ఇండియా (AAI)", "https://www.aai.aero"),
]


def pdf_page(source, category, page, org, site):
    """Recruitment PDFs listed on one official page (link text + the text just before it as the title)."""
    import hashlib
    html = fetch(page).decode("utf-8", "ignore")
    out, seen = [], set()
    for m in re.finditer(r'<a[^>]+href="([^"]+\.pdf)"[^>]*>(.*?)</a>', html, re.S | re.I):
        url = urllib.parse.quote(urllib.parse.urljoin(page, m.group(1).strip()), safe=":/?&=%#+,;@")   # links with spaces
        before = _clean(html[max(0, m.start() - 600):m.start()])[-160:]
        title = (before + " " + _clean(m.group(2))).strip()
        near = _clean(m.group(2)) + " " + before[-60:]
        if url in seen or not PDF_INC.search(near) or PDF_EXC.search(near):
            continue
        seen.add(url)
        out.append({"source": source, "category": category, "id": hashlib.sha1(url.encode()).hexdigest()[:12],
                    "title": title[-160:], "url": url, "site": site, "org": org, "end_date": ""})
    return out[:12]


def pdf_pages():
    out = []
    for args in PDF_PAGES:
        try:
            items = pdf_page(*args)
            print(f"  {args[0]}: {len(items)} recruitment PDFs")
            out += items
        except Exception as e:
            print(f"  {args[0]} failed: {type(e).__name__}: {str(e)[:100]}")
    return out


def pdf_pages_any():
    """Direct read on GitHub, plus the PDF text the laptop sent (many of these sites block foreign servers)."""
    inbox = {x["id"]: x for x in ap_inbox() if x.get("category") in ("central", "bank") and x.get("source") != "SSC"}
    items = pdf_pages()
    for it in items:
        if it["id"] in inbox:
            it["text"] = inbox[it["id"]].get("text", "")
    seen = {it["id"] for it in items}
    return [x for x in inbox.values() if x["id"] not in seen] + sorted(items, key=lambda x: not x.get("text"))


# Company job boards: (board api, slug, company name in Telugu)
COMPANIES = [
    ("lever", "zeta", "జీటా (Zeta)"), ("lever", "meesho", "మీషో (Meesho)"), ("lever", "paytm", "పేటీఎం (Paytm)"),
    ("greenhouse", "groww", "గ్రో (Groww)"), ("greenhouse", "rubrik", "రూబ్రిక్ (Rubrik)"),
    ("greenhouse", "databricks", "డేటాబ్రిక్స్ (Databricks)"), ("greenhouse", "druva", "డ్రువా (Druva)"),
]
CITIES = ("Hyderabad", "Visakhapatnam", "Vijayawada", "Bengaluru", "Bangalore", "Chennai", "Pune")
SOFTWARE = re.compile(r"engineer|developer|software|\bsde\b|data|qa\b|test|devops|cloud|frontend|front-end|backend|back-end|"
                      r"full.?stack|android|ios\b|machine learning|\bml\b|\bai\b|security|sre\b|programmer|analyst", re.I)
TOO_SENIOR = re.compile(r"\b(director|vp|vice president|head|principal|staff|chief|architect|senior|sr|lead|avp)\b", re.I)
NOT_PERMANENT = re.compile(r"intern|contract|temporary|apprentice|freelance|part.?time", re.I)


def _board(kind, slug):
    import json
    if kind == "lever":
        rows = json.loads(fetch(f"https://api.lever.co/v0/postings/{slug}?mode=json").decode("utf-8", "ignore"))
        for r in rows:
            c = r.get("categories") or {}
            yield {"id": r["id"], "title": r.get("text", ""), "loc": c.get("location") or "", "commitment": c.get("commitment") or "",
                   "url": r.get("hostedUrl", ""), "text": r.get("descriptionPlain", "") + "\n" + "\n".join(
                       f"{x.get('text', '')}\n{_clean(x.get('content', ''))}" for x in r.get("lists") or []),
                   "posted": dt.datetime.fromtimestamp(int(r.get("createdAt", 0)) / 1000).date().isoformat()}
    else:
        import html as H
        rows = json.loads(fetch(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true").decode("utf-8", "ignore"))["jobs"]
        for r in rows:
            yield {"id": str(r["id"]), "title": r.get("title", ""), "loc": (r.get("location") or {}).get("name", ""),
                   "commitment": "", "url": r.get("absolute_url", ""), "text": _clean(H.unescape(r.get("content", ""))),
                   "posted": (r.get("first_published") or r.get("updated_at") or "")[:10]}


def companies():
    """Full-time openings in AP/TS/South India cities from the companies' own job boards, newest first.
    category: software (tech titles) or private (other permanent roles)."""
    out = []
    for kind, slug, name in COMPANIES:
        try:
            for r in _board(kind, slug):
                if not any(c in r["loc"] for c in CITIES) or NOT_PERMANENT.search(r["title"] + " " + r["commitment"]):
                    continue
                if TOO_SENIOR.search(r["title"]) or len(r["text"]) < 400:
                    continue
                if not r["posted"] or (dt.date.today() - dt.date.fromisoformat(r["posted"])).days > 30:
                    continue   # only fresh openings
                out.append({"source": f"{kind.upper()}-{slug}", "category": "software" if SOFTWARE.search(r["title"]) else "private",
                            "id": r["id"], "title": r["title"], "url": r["url"], "site": r["url"], "org": name,
                            "end_date": "", "text": r["text"][:14000], "location": r["loc"], "posted": r["posted"]})
        except Exception as e:
            print(f"  {slug} board failed: {type(e).__name__}: {str(e)[:100]}")
    out.sort(key=lambda x: x["posted"], reverse=True)
    out.sort(key=lambda x: not any(c in x["location"] for c in ("Hyderabad", "Visakhapatnam", "Vijayawada")))   # AP/TS first
    print(f"  companies: {sum(x['category'] == 'software' for x in out)} software, {sum(x['category'] == 'private' for x in out)} private")
    return out


def open_on_board(source, job_id):
    """Is a company posting still listed? (None when the board could not be read.)"""
    kind, slug = source.split("-", 1)
    try:
        return any(r["id"] == job_id for r in _board(kind.lower(), slug))
    except Exception:
        return None


def categorized(prefer=()):
    """All sources with their category; the preferred categories first, then the rest (each newest-first)."""
    state = []
    for read in (appsc_any, tgpsc_any):
        try:
            items = read()
            print(f"  {read.__name__}: {len(items)} notifications")
            state.append(items)
        except Exception as e:
            print(f"  {read.__name__} failed: {type(e).__name__}: {str(e)[:120]}")
    mixed = [x[i] for i in range(max((len(x) for x in state), default=0)) for x in state if i < len(x)]
    for x in mixed:
        x.setdefault("category", "state")
    groups = {"state": mixed, "central": [], "bank": [], "software": [], "private": []}
    try:
        for x in ssc():
            groups["central"].append({**x, "category": "central"})
    except Exception as e:
        print(f"  ssc failed: {type(e).__name__}")
    for x in pdf_pages_any():
        groups[x["category"]].append(x)
    for x in companies():
        groups[x["category"]].append(x)
    order = list(prefer) + [c for c in groups if c not in prefer]
    return [x for c in order for x in groups[c]]
