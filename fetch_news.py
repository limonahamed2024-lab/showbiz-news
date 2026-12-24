"""বাংলা সাইটগুলোর বিনোদন/শোবিজ পাতা থেকে খবরের শিরোনাম, ছবি ও লিংক এনে news.json লেখে।"""
import json, re, time, os, threading, unicodedata, datetime as dt
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlparse, unquote
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo
import requests
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept-Language": "bn-BD,bn;q=0.9,en;q=0.8"}
BD = ZoneInfo("Asia/Dhaka")
MAX_LINKS = 80                     # একটি পাতা থেকে সর্বোচ্চ লিংক
SITE_SECONDS = 240                 # একটি সাইটে সর্বোচ্চ সময়
VERSION = 2
WORKERS = 12                       # একসাথে কয়টি সাইট
ENT_PATH = re.compile(r"entertainment|showbiz|binodon|glitz|tara-?jhilmil|বিনোদন|শোবিজ|dhall?ywood|[bht]ollywood|/films?(/|$)|/cinema(/|$)", re.I)
ENT_WORD = re.compile(r"বিনোদন|শোবিজ|তারাঝিলমিল|ঢালিউড|বলিউড|হলিউড|টলিউড|entertainment|showbiz|glitz|[bdht]h?ollywood", re.I)
OTHER_SECTIONS = set("national politics sports sport khela cricket football international world country countrywide saradesh whole-country district economy economics business bank crime law law-justice law-and-courts court education campus health technology tech islam religion opinion editorial job jobs probas expatriate capital city metropolis জাতীয় রাজনীতি খেলা আন্তর্জাতিক সারাদেশ অর্থনীতি বাণিজ্য".split())
OTHER_WORD = re.compile(r"জাতীয়|রাজনীতি|খেলা|ক্রিকেট|ফুটবল|আন্তর্জাতিক|সারাদেশ|সারা দেশ|অর্থনীতি|বাণিজ্য|অপরাধ|আইন|শিক্ষা|স্বাস্থ্য|প্রযুক্তি|national|politics|sports|international|countrywide|economy|business|crime|education|opinion", re.I)

def words(w):
    # শব্দের শুরু মিলতে হবে, শেষে বিভক্তি থাকতে পারে
    return r"(?<![\u0980-\u09FF])(?:" + w + ")"

CATEGORIES = [(n, words(p)) for n, p in [
    ("ওটিটি", "ওটিটি|ওয়েব সিরিজ|ওয়েব ফিল্ম|নেটফ্লিক্স|হইচই|চরকি"),
    ("বলিউড", "বলিউড|শাহরুখ|সালমান খান|আমির খান|দীপিকা|আলিয়া"),
    ("হলিউড", "হলিউড|অস্কার|মার্ভেল"),
    ("টেলিভিশন", "নাটক|টেলিভিশন|টিভি|ধারাবাহিক"),
    ("গান", "গান|গায়ক|গায়িকা|কনসার্ট|অ্যালবাম|সংগীত|সঙ্গীত|ব্যান্ড"),
    ("ঢালিউড", "ঢালিউড|ঢাকাই|সিনেমা|চলচ্চিত্র|ছবি মুক্তি|শাকিব"),
]]
MOST_WORK = [(n, words(p)) for n, p in [
    ("মৃত্যু", "মৃত্যু|মারা গে|প্রয়াত|প্রয়াণ|না ফেরার দেশে|ইন্তেকাল|মরদেহ|জানাজা"),
    ("বিচ্ছেদ", "বিচ্ছেদ|ডিভোর্স|তালাক|ভাঙন|আলাদা থাক"),
    ("বিয়ে", "বিয়ে|বিবাহ|বাগদান|আংটিবদল|গায়ে হলুদ"),
    ("অসুস্থতা", "অসুস্থ|হাসপাতাল|ক্যানসার|ক্যান্সার|অস্ত্রোপচার|আইসিইউ|হার্ট অ্যাটাক"),
    ("দুর্ঘটনা", "দুর্ঘটনা|আহত|অগ্নিকাণ্ড"),
    ("আলোচিত", "গ্রেপ্তার|গ্রেফতার|মামলা|বিতর্ক|তোলপাড়|হঠাৎ|অভিযোগ"),
]]

EN = {"ওটিটি": "ott|web series|web film|netflix", "বলিউড": "bollywood|shah ?rukh|salman khan|deepika",
      "হলিউড": "hollywood|oscars?|marvel", "টেলিভিশন": "television|tv|drama serial", "গান": "songs?|singer|concert|album|band",
      "ঢালিউড": "dhallywood|cinema|films?|movies?|shakib", "মৃত্যু": "dies|died|death|passes away|passed away|funeral",
      "বিচ্ছেদ": "divorce[sd]?|split|breakup|separation", "বিয়ে": "wedding|marriage|married|engagement",
      "অসুস্থতা": "hospitali[sz]ed|hospital|cancer|surgery|icu", "দুর্ঘটনা": "accident|injured|fire breaks",
      "আলোচিত": "arrested|lawsuit|controversy|allegations?"}
for _L in (CATEGORIES, MOST_WORK):
    _L[:] = [(n, p + r"|\b(?:" + EN[n] + r")\b") for n, p in _L]

def most_work(text):
    return [name for name, pat in MOST_WORK if re.search(pat, text, re.I)]

LOCAL = threading.local()      # যে সাইটের কাজ চলছে তার হিসাব

def diag():
    return getattr(LOCAL, "diag", None)

def err_kind(e):
    code = getattr(getattr(e, "response", None), "status_code", None)
    if code:
        return str(code)
    t = f"{type(e).__name__} {e}".lower()
    for key, name in (("timed out", "timeout"), ("timeout", "timeout"), ("resolve", "DNS"), ("redirect", "redirect-loop"),
                      ("certificate", "SSL"), ("ssl", "SSL")):
        if key in t:
            return name
    return "connection"

def get(url):
    """প্রথমে সাধারণ অনুরোধ, না হলে Chrome-এর মতো সংযোগ (curl_cffi)।"""
    d = diag()
    host = host_of(url)
    if d is not None and d["dead"].get(host, 0) >= 2:      # বন্ধ সার্ভারে বারবার সময় নষ্ট নয়
        return None
    try:
        r = requests.get(url, headers=UA, timeout=20)
        r.raise_for_status()
        return r
    except Exception as e:
        kind, msg = err_kind(e), str(e)[:80]
    try:
        from curl_cffi import requests as creq
        r = creq.get(url, impersonate="chrome", timeout=20)
        r.raise_for_status()
        return r
    except ImportError:
        if d is not None:
            d["no_curl"] = True
    except Exception as e:
        kind, msg = err_kind(e), str(e)[:80]
    print("   fail:", url, kind, msg)
    if d is not None:
        d["errors"][kind] = d["errors"].get(kind, 0) + 1
        if not kind.isdigit():
            d["dead"][host] = d["dead"].get(host, 0) + 1
    return None

def parse_dt(s):
    for read in (lambda t: dt.datetime.fromisoformat(t.replace("Z", "+00:00")), parsedate_to_datetime):
        try:
            d = read(s.strip())
            return d if d.tzinfo else d.replace(tzinfo=BD)
        except Exception:
            pass
    return None

# ---------- বিনোদন পাতা খোঁজা ও পড়া ----------
def host_of(u):
    return urlparse(u).netloc.lower().replace("www.", "")

def clean_url(u):
    """# এবং ট্র্যাকিং অংশ বাদ। ?id=123 রাখতে হবে, অনেক সাইটে সেটাই খবরের ঠিকানা।"""
    p = urlparse(u.strip())
    q = "&".join(x for x in p.query.split("&") if x and not re.match(r"(utm_|fbclid|ref=)", x))
    return p._replace(query=q, fragment="").geturl()

def norm_url(u):
    q = urlparse(u or "")
    return (q.netloc.replace("www.", "") + q.path.rstrip("/") + ("?" + q.query if q.query else "")).lower()

READ_LOCK, READ_USED = threading.Lock(), [0]
READ_BUDGET = 150                  # সাইট আটকে দিলে রিডার দিয়ে প্রতি রানে সর্বোচ্চ কয়টি পাতা

def fetch(url):
    """সরাসরি আনে; সাইট আটকে দিলে রিডার সার্ভিস দিয়ে ওই একই পাতা আনে।"""
    r = get(url)
    if r is not None and r.content:
        return r.content
    with READ_LOCK:
        if READ_USED[0] >= READ_BUDGET:
            return None
        READ_USED[0] += 1
        return via_reader(url)

def soup_of(url):
    content = fetch(url)
    return (content, BeautifulSoup(content, "html.parser")) if content else (None, None)

JUNK_URL = re.compile(r"/(cdn-cgi|tag|tags|topic|topics|author|authors|about|contact|privacy|terms|advertise|archive|search|login|epaper)(/|\.php|$)", re.I)
LIST_URL = re.compile(r"/(category|categories|menu|page)/|/cat\.php", re.I)

def is_article(u, page):
    p = urlparse(u)
    path = unquote(p.path).rstrip("/")
    last = path.split("/")[-1]
    if host_of(u) != host_of(page) or not path or JUNK_URL.search(path) or LIST_URL.search(path) \
            or re.search(r"\.(jpe?g|png|webp|gif|pdf)$", path, re.I):
        return False
    if re.search(r"\d{4,}", path) or re.search(r"(?:^|&)(?:id|nid|news_id|p)=\d{3,}", p.query):
        return True
    if len(last) >= 8 and ("-" in last or len(last) >= 20):
        return True
    # dailysangram-এর মতো: .../films/zDU3gFXIOGd7
    return len(last) >= 10 and bool(re.search(r"\d", last) and re.search(r"[A-Za-z]", last))

def page_links(page):
    """একটি তালিকা পাতার (খবরের লিংক, সব লিংক)।"""
    _, soup = soup_of(page)
    if not soup:
        return None, []
    arts, every = [], []
    for a in soup.find_all("a", href=True):
        u = clean_url(urljoin(page, a["href"]))
        if u not in every:
            every.append(u)
        if is_article(u, page) and u not in arts and norm_url(u) != norm_url(page):
            arts.append(u)
    return arts, every

def control_page(page, every):
    """একই সাইটের অন্য একটি বিভাগ (খেলা/জাতীয় ইত্যাদি)। দুই পাতাতেই যে লিংক থাকে
    সেগুলো টিকার, 'সর্বশেষ' বা 'সর্বাধিক পঠিত' — বিনোদনের তালিকা নয়।"""
    me = urlparse(page)
    same_kind = []
    for u in every:
        p = urlparse(u)
        if host_of(u) != host_of(page) or norm_url(u) == norm_url(page) or ENT_PATH.search(unquote(p.path)):
            continue
        segs = [s for s in unquote(p.path).lower().split("/") if s]
        if any(s in OTHER_SECTIONS for s in segs) and not re.search(r"\d{4,}", p.path):
            return u
        if (re.search(r"/menu/\d+$", me.path) and re.search(r"/menu/\d+$", p.path)) or \
           (me.path.endswith("cat.php") and p.path.endswith("cat.php") and p.query) or \
           ("/category/" in me.path and "/category/" in p.path):
            same_kind.append(u)
    return same_kind[0] if same_kind else None

def listing_links(pages):
    """আপনার দেওয়া লিংকের পাতা থেকেই খবরের লিংক। ফেরত: [(লিংক, শুধু-বিনোদন-পাতায়-আছে?)]"""
    out, seen, d = [], set(), diag()
    for page in pages:
        arts, every = page_links(page)
        if arts is None:
            continue
        d["pages_ok"].append(page)
        other = control_page(page, every)
        common = None
        if other:
            o_arts, _ = page_links(other)
            if o_arts:
                common = {norm_url(u) for u in o_arts}
        for u in arts[:MAX_LINKS]:
            if norm_url(u) not in seen:
                seen.add(norm_url(u))
                out.append((u, common is not None and norm_url(u) not in common))
    return out

# ---------- তারিখ ----------
BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
MONTHS = {}
for _i, _names in enumerate(("জানুয়ারি january jan", "ফেব্রুয়ারি february feb", "মার্চ march mar", "এপ্রিল april apr",
        "মে may", "জুন june jun", "জুলাই july jul", "আগস্ট august aug অগাস্ট", "সেপ্টেম্বর september sep sept",
        "অক্টোবর october oct", "নভেম্বর november nov", "ডিসেম্বর december dec"), 1):
    for _n in _names.split():
        MONTHS[unicodedata.normalize("NFC", _n)] = _i
TEXT_DATE = re.compile(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(sorted(MONTHS, key=len, reverse=True)) +
                       r")(?![a-z])[\s,]*(?:\([^)]{0,20}\))?[\s,]*(20\d\d)(?:[\s,|]*(\d{1,2}):(\d\d)\s*(পিএম|এএম|[ap]\.?m\.?)?)?", re.I)

def text_date(soup):
    """পাতায় লেখা তারিখ ('প্রকাশ: ... ২৪ ডিসেম্বর, ২০২৬')। শুধু শিরোনামের পরের অংশে খোঁজা হয়,
    কারণ পাতার মাথায় সব সময় আজকের তারিখ থাকে।"""
    h1 = soup.find("h1") or soup.find("h2")
    if not h1:
        return None
    parts, size = [], 0
    for s in h1.find_all_next(string=True):
        if s.parent.name in ("script", "style"):
            continue
        parts.append(s)
        size += len(s)
        if size > 800:
            break
    text = unicodedata.normalize("NFC", " ".join(parts)).translate(BN_DIGITS)
    m = TEXT_DATE.search(text)
    if not m:
        return None
    day, mon, year, hh, mm, ap = m.groups()
    hour, minute = int(hh or 0), int(mm or 0)
    if ap:
        hour = hour % 12 + (12 if ap.lower().startswith(("p", "পি")) else 0)
    try:
        return dt.datetime(int(year), MONTHS[mon.lower()], int(day), hour, minute, tzinfo=BD), hh is not None
    except ValueError:
        return None

# ---------- বিনোদন যাচাই ----------
def crumbs(soup):
    """breadcrumb-এর ছোট নামগুলো (লম্বা শিরোনাম বাদ)।"""
    names = [s.strip() for t in soup.select('[class*=breadcrumb]') for s in t.stripped_strings]
    for t in soup.find_all("script", type="application/ld+json"):
        if t.string and "BreadcrumbList" in t.string:
            names += re.findall(r'"name"\s*:\s*"([^"]{1,30})"', t.string)
    return " | ".join(n for n in names if len(n) <= 30)

def is_entertainment(url, section, crumb, exclusive):
    path = unquote(urlparse(url).path).lower()
    if ENT_PATH.search(path):
        return True
    if any(s in OTHER_SECTIONS for s in path.split("/")[:-1]):
        return False
    if ENT_WORD.search(section):
        return True
    if OTHER_WORD.search(section):
        return False
    if ENT_WORD.search(crumb):
        return True
    if OTHER_WORD.search(crumb):
        return False
    return exclusive      # ঠিকানায় বিভাগ নেই: শুধু বিনোদন পাতার নিজস্ব খবর হলে নেওয়া হয়

def reject(why, sample):
    d = diag()
    if d is None:
        return
    d["rejected"][why] = d["rejected"].get(why, 0) + 1
    if len(d["samples"].setdefault(why, [])) < 3:
        d["samples"][why].append(unquote(sample or ""))

def article_info(url, exclusive, now):
    content, soup = soup_of(url)
    if not soup:
        reject("পাতা খোলেনি", url)
        return None
    def meta(*names):
        for n in names:
            t = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n}) or soup.find("meta", attrs={"itemprop": n})
            if t and t.get("content"):
                return t["content"]
    html = content.decode("utf-8", "replace")
    section = meta("article:section", "og:article:section", "articleSection") or ""
    if not section:
        m = re.search(r'"articleSection"\s*:\s*\[?\s*"([^"]+)"', html)
        section = m.group(1) if m else ""
    if not is_entertainment(url, section, crumbs(soup), exclusive):
        reject("বিনোদন নয়", url)
        return None
    raw = meta("article:published_time", "og:article:published_time", "datePublished", "pubdate")
    if not raw:
        m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', html)
        raw = m.group(1) if m else None
    when, has_time = (parse_dt(raw) if raw else None), bool(raw and ":" in raw)
    if not when:
        found = text_date(soup)
        if found:
            when, has_time = found
    if not when:
        t = soup.find("time", attrs={"datetime": True})
        when = parse_dt(t["datetime"]) if t else None
        has_time = bool(t and ":" in t["datetime"])
    title = (meta("og:title", "twitter:title") or (soup.title.string if soup.title else "") or "").strip()
    return {"url": url, "title": title, "when": when, "has_time": has_time, "image": meta("og:image", "twitter:image"),
            "section": section, "summary": (meta("og:description", "description") or "")[:300]}

def fix_when(when, has_time, now):
    """আজকের (বাংলাদেশ সময়) খবর হলে সঠিক সময় ফেরত দেয়, নইলে None।"""
    if when > now + dt.timedelta(hours=1):          # কিছু সাইট দেশি সময়কে UTC বলে লেখে
        when = when.replace(tzinfo=BD)
    today = now.astimezone(BD).date()
    if when.astimezone(BD).date() != today or when > now + dt.timedelta(hours=1):
        return None
    return when if has_time else now                # সময় না থাকলে: যখন প্রথম পাওয়া গেল

def collect(host, pages, known, old_urls, now):
    """একটি সাইটের আজকের বিনোদন খবর আনে।"""
    start = time.time()
    d = LOCAL.diag = {"errors": {}, "dead": {}, "pages_ok": [], "rejected": {}, "samples": {}, "no_curl": False}
    links = listing_links(pages)
    out, stale = [], []
    for url, exclusive in links:
        if time.time() - start > SITE_SECONDS:
            break
        key = norm_url(url)
        if key in known or key in old_urls:          # আগে পড়া পাতা আবার পড়া হয় না
            continue
        e = article_info(url, exclusive, now)
        time.sleep(0.3)
        if not e:
            continue
        if not e["when"]:
            reject("তারিখ পড়া যায়নি", url)
            continue
        when = fix_when(e["when"], e["has_time"], now)
        if not when:
            reject("আজকের নয়", url)
            stale.append(key)
        elif e["title"]:
            out.append({**e, "when": when})
        else:
            reject("শিরোনাম নেই", url)
    info = {"links": len(links), "kept": len(out), "errors": d["errors"], "rejected": d["rejected"],
            "samples": d["samples"], "pages": d["pages_ok"], "no_curl": d["no_curl"],
            "timed_out": time.time() - start > SITE_SECONDS, "old": stale}
    LOCAL.diag = None
    return out, info

# ---------- কোন সাইট থেকে কেন খবর আসেনি ----------
def reason_of(i):
    errs, rej = i.get("errors", {}), i.get("rejected", {})
    if "error" in i:
        return "CODE_ERROR", "কোডে ত্রুটি: " + i["error"]
    if i.get("kept"):
        return "DUPLICATE", "খবর পাওয়া গেছে, কিন্তু অন্য সাইটে আগে প্রকাশিত হওয়ায় বাদ"
    if not i.get("pages"):
        if any(k in ("403", "401", "429", "503") for k in errs):
            return "BLOCKED", "সাইট আমাদের অনুরোধ আটকে দিচ্ছে"
        return "DOWN", "বিনোদন পাতা খোলা যায়নি (বন্ধ, ভুল ঠিকানা বা সার্ভার সমস্যা)"
    if not i.get("links"):
        return "NO_LINKS", "পাতা খুলেছে, কিন্তু খবরের লিংক পাওয়া যায়নি"
    if rej.get("তারিখ পড়া যায়নি"):
        return "NO_DATE", "খবরের তারিখ পড়া যায়নি"
    if i.get("timed_out"):
        return "TIMEOUT", "সাইটের জন্য বরাদ্দ সময় শেষ"
    if rej.get("আজকের নয়") or not rej:
        return "NONE_TODAY", "বিনোদন পাতায় আজকের তারিখের কোনো খবর পাওয়া যায়নি"
    return "NOT_ENT", "পাতার লিংকগুলো বিনোদন খবর বলে ধরা যায়নি"

# ---------- Shared ----------
STOP = set("এবং কিন্তু থেকে জন্য নিয়ে করে করা করলেন করেছেন হয়ে হলো হলেন হবে ছিল আছে তার তিনি এই সেই যে যা কী কেন কবে আর না নতুন এবার যখন সঙ্গে সাথে পর আগে বলে বললেন জানালেন অভিনেতা অভিনেত্রী তারকা".split())

def norm(text):
    return re.sub(r"[^a-z0-9\u0980-\u09FF]+", " ", (text or "").lower()).strip()

STOP |= set("the a an and or of to in on for with from at by is are was were be new his her its as after before says said film actor actress".split())

@lru_cache(maxsize=50000)
def toks(text):
    return frozenset(w for w in norm(text).split() if len(w) >= 2 and w not in STOP)

def overlap(a, b):
    """Two headlines are about the same story if they share 3+ key words (and half of the shorter one)."""
    if not a or not b:
        return False
    s = len(a & b)
    return s >= 3 and s / min(len(a), len(b)) >= 0.5

def traffic_num(txt):
    m = re.match(r"\s*(\d[\d,]*)\s*([KkMm]?)", txt or "")
    if not m:
        return 0
    n = int(m.group(1).replace(",", ""))
    return n * {"": 1, "k": 1000, "m": 1000000}[m.group(2).lower()]

def trends_us():
    """Google Trends (US): each trend has a term, approx. traffic and related news headlines."""
    r = get("https://trends.google.com/trending/rss?geo=BD")
    out = []
    if not r:
        return out
    try:
        root = ET.fromstring(r.content)
    except Exception:
        return out
    for item in root.iter("item"):
        term, traffic, news = "", 0, []
        for ch in item:
            tag = ch.tag.split("}")[-1]
            if tag == "title":
                term = (ch.text or "").strip()
            elif tag == "approx_traffic":
                traffic = traffic_num(ch.text)
            elif tag == "news_item":
                for n in ch:
                    if n.tag.split("}")[-1] == "news_item_title" and n.text:
                        news.append(toks(n.text))
        if term:
            out.append({"term": term, "traffic": traffic, "low": norm(term),
                        "tokens": toks(term), "news": news})
    return out

def match_trend(text, tset, trends):
    """Best Google trend for a story: phrase match, all key words present, or same headline as a trend's news."""
    best = None
    padded = f" {text} "
    for t in trends:
        hit = False
        if len(t["low"]) > 3 and f" {t['low']} " in padded:
            hit = True
        elif len(t["tokens"]) >= 2 and t["tokens"] <= tset:
            hit = True
        elif len(t["tokens"]) == 1 and len(next(iter(t["tokens"]))) >= 5 and t["tokens"] <= tset:
            hit = True
        elif any(overlap(tset, n) for n in t["news"]):
            hit = True
        if hit and (best is None or t["traffic"] > best["traffic"]):
            best = t
    return best

def fam(source):
    return source

def add_buzz(items):
    """it['buzz'] = number of different sites covering the same story."""
    sets = [toks(i["title"]) for i in items]
    for a, it in enumerate(items):
        srcs = {fam(it["source"])}
        for b, o in enumerate(items):
            if a != b and overlap(sets[a], sets[b]):
                srcs.add(fam(o["source"]))
        it["buzz"] = len(srcs)

def dedupe(items):
    """Same story on different sites -> keep only the one published FIRST, drop the later copies.
    Stories match if their headlines share 3+ key words (see overlap), or they use the same
    image and share 2+ key words. The kept story remembers the other sites in it['also']."""
    def when(i):
        return parse_dt(i.get("published", "")) or dt.datetime.max.replace(tzinfo=dt.timezone.utc)
    kept, dropped = [], 0
    for it in sorted(items, key=when):          # oldest first = first uploader wins
        t = toks(it["title"])
        twin = None
        for k in kept:
            if fam(k["source"]) == fam(it["source"]):
                continue                        # only compare across different websites
            kt = toks(k["title"])
            same_img = it.get("image") and it.get("image") == k.get("image") and len(t & kt) >= 2
            if overlap(t, kt) or same_img:
                twin = k
                break
        if twin is None:
            it.setdefault("also", [])
            kept.append(it)
        else:
            dropped += 1
            also = set(twin.get("also", [])) | set(it.get("also", [])) | {fam(it["source"])}
            twin["also"] = sorted(also - {fam(twin["source"])})
    print("duplicates removed:", dropped)
    return kept

def classify(text):
    for name, pat in CATEGORIES:
        if re.search(pat, text, re.I):
            return name
    return "অন্যান্য"

# ---------- থাম্বনেইল ----------
def pick_image(html, url):
    """HTML থেকে খবরের মূল ছবি বের করে।"""
    soup = BeautifulSoup(html, "html.parser")
    for key, val in (("property", "og:image"), ("name", "og:image"), ("name", "twitter:image"), ("property", "twitter:image")):
        t = soup.find("meta", attrs={key: val})
        if t and t.get("content", "").strip():
            return urljoin(url, t["content"].strip())
    m = re.search(r'"(?:image|thumbnailUrl)"\s*:\s*(?:\[\s*)?(?:\{[^{}]*?"url"\s*:\s*)?"(https?:[^"]+)"', str(soup))
    return m.group(1).replace("\\/", "/") if m else None

def via_direct(url):
    r = get(url)
    return r.content if r else None

def via_browser(url):
    """আসল Chrome-এর মতো সংযোগ (curl_cffi) — কিছু সাইট সাধারণ Python অনুরোধ আটকে দেয়।"""
    try:
        from curl_cffi import requests as creq
        r = creq.get(url, impersonate="chrome", timeout=20)
        r.raise_for_status()
        return r.content
    except Exception as e:
        print("   browser fail:", url, str(e)[:80])
        return None

def via_reader(url):
    """শেষ চেষ্টা: r.jina.ai রিডার সার্ভিস পাতাটি এনে দেয়।"""
    time.sleep(3.5)                 # ফ্রি সীমা: মিনিটে প্রায় ২০টি
    try:
        r = requests.get("https://r.jina.ai/" + url, headers={"X-Return-Format": "html"}, timeout=40)
        r.raise_for_status()
        return r.content
    except Exception as e:
        print("   reader fail:", url, str(e)[:80])
        return None

READER_LIMIT = 60                   # প্রতি রানে সর্বোচ্চ; বাকিগুলো পরের ঘণ্টায়
def quick_image(url):
    for way in (via_direct, via_browser):
        html = way(url)
        img = pick_image(html, url) if html else None
        if img:
            return img
    return None

def add_images(items):
    oldest = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    newest = sorted(items, key=lambda i: parse_dt(i.get("published", "")) or oldest, reverse=True)
    todo = [i for i in newest if not i.get("image")][:400]     # নতুন খবরের ছবি আগে
    with ThreadPoolExecutor(WORKERS) as pool:
        for it, img in zip(todo, pool.map(lambda i: quick_image(i["url"]), todo)):
            it["image"] = img
    for it in [i for i in todo if not i.get("image")][:READER_LIMIT]:
        html = via_reader(it["url"])
        it["image"] = pick_image(html, it["url"]) if html else None
    for host in sorted({i["source"] for i in items}):
        g = [i for i in items if i["source"] == host]
        print("images", host, sum(1 for i in g if i.get("image")), "of", len(g))

def report(debug, status):
    bad = sorted((reason_of(debug.get(h, {})) + (h,)) for h, n in status.items() if not n)
    lines = ["========== সাইট রিপোর্ট ==========",
             f"মোট {len(status)}টি সাইট | খবর এসেছে {len(status) - len(bad)}টি | আসেনি {len(bad)}টি"]
    if any(i.get("no_curl") for i in debug.values()):
        lines.append("সতর্কতা: curl_cffi ইনস্টল নেই! .github/workflows/hourly.yml ফাইলটি আপডেট করুন।")
    for code, text, host in bad:
        i = debug.get(host, {})
        lines.append(f"\n[{code}] {host} — {text}")
        lines.append(f"    ত্রুটি={i.get('errors')} লিংক={i.get('links')} বাদ={i.get('rejected')}")
        if i.get("pages"):
            lines.append("    খোলা পাতা: " + ", ".join(unquote(p) for p in i["pages"]))
        for why, urls in i.get("samples", {}).items():
            lines += [f"    নমুনা ({why}): {u}" for u in urls]
    lines.append("========== রিপোর্ট শেষ ==========")
    text = "\n".join(lines)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):          # GitHub-এর রান পাতাতেও দেখাবে
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("```\n" + text + "\n```\n")

def main():
    sites = json.load(open("sites.json"))
    trends = trends_us()
    print("trending terms:", len(trends))
    today = dt.datetime.now(BD).date()
    now = dt.datetime.now(dt.timezone.utc)
    items, status, seen_urls, debug = [], {}, set(), {}
    # একই সাইটের একাধিক লিংক (যেমন dailyinqilab-এর তিনটি) একসাথে
    by_host = {}
    for s in sites:
        u = (s["url"] if isinstance(s, dict) else s).strip()
        if not u.lower().startswith("http"):
            u = "https://" + u
        by_host.setdefault(host_of(u), []).append(u)
    try:
        prev = json.load(open("news.json", encoding="utf-8"))
    except Exception:
        prev = {}
    # শুধু এই সংস্করণে যাচাই করা, আজকের তারিখের, এখনকার তালিকার সাইটের খবর রাখা হয়
    old_items = []
    for o in prev.get("items", []) if prev.get("version") == VERSION else []:
        w = parse_dt(o.get("published", ""))
        if w and w.astimezone(BD).date() == today and o.get("source") in by_host:
            old_items.append(o)
    same_day = prev.get("version") == VERSION and prev.get("date_bd") == str(today)
    old_urls = set(prev.get("old_urls", []) if same_day else [])
    known = {norm_url(o["url"]) for o in old_items} | set(prev.get("dup_urls", []) if same_day else [])

    def fetch_site(host):
        try:
            return (host,) + collect(host, by_host[host], known, old_urls, now)
        except Exception as e:                  # একটি সাইটের সমস্যায় পুরো কাজ থামবে না
            print("   site error:", host, str(e)[:100])
            return host, [], {"error": str(e)[:100]}

    with ThreadPoolExecutor(WORKERS) as pool:
        for host, entries, info in pool.map(fetch_site, list(by_host)):
            status.setdefault(host, 0)
            old_urls.update(info.pop("old", []))
            debug[host] = info
            print(host, {k: info.get(k) for k in ("links", "kept", "rejected", "error") if k in info})
            for e in entries:
                u = e["url"]
                if norm_url(u) in seen_urls:
                    continue
                seen_urls.add(norm_url(u))
                items.append({"title": e["title"], "url": u, "source": host,
                              "category": classify(f"{e['title']} {e['section']}"),
                              "image": e["image"], "published": e["when"].isoformat(),
                              "trending": False, "trend_term": None, "_s": e["summary"]})
    for o in old_items:
        if norm_url(o["url"]) not in seen_urls:
            seen_urls.add(norm_url(o["url"]))
            items.append(o)
    add_images(items)
    before = {norm_url(i["url"]) for i in items}
    items = dedupe(items)   # same story on 2 sites: only the earliest-published copy stays
    dup_urls = set(prev.get("dup_urls", []) if same_day else []) | (before - {norm_url(i["url"]) for i in items})
    # Trending = matches a Google Trends (US) topic, OR the same story is covered by 2+ of our sites.
    for it in items:
        was = (it.get("trending"), it.get("trend_term"))
        text = norm(f"{it['title']} {it.get('_s', '')}")
        t = match_trend(text, toks(text), trends)
        it["trending"], it["trend_term"], it["trend_score"] = False, None, 0
        if t:
            it["trending"], it["trend_term"], it["trend_score"] = True, t["term"], t["traffic"]
        elif was[0] and was[1] and not str(was[1]).endswith("টি সাইটে"):
            old_term = re.sub(r"(\s*·\s*\d+টি সাইটে)+$", "", str(was[1]))
            it["trending"], it["trend_term"] = True, old_term   # was trending in an earlier run, keep it
    for it in items:
        n = 1 + len(it.get("also", []))      # this site + the other sites that had the same story
        if n >= 2:
            it["trend_score"] = it.get("trend_score", 0) + n * 1000
            label = f"{n}টি সাইটে"
            it["trend_term"] = f"{it['trend_term']} · {label}" if it["trending"] else label
            it["trending"] = True
    for it in items:
        if "mw" not in it:            # computed once, then remembered in news.json
            it["mw"] = most_work(f"{it['title']} {it.get('_s', '')}")
        it.pop("_s", None)
    # Newest first, oldest last (trending stories are no longer pushed to the top).
    items.sort(key=lambda i: parse_dt(i["published"]) or dt.datetime.min.replace(tzinfo=dt.timezone.utc), reverse=True)
    print("trending stories:", sum(1 for i in items if i["trending"]))
    status = {h: 0 for h in by_host}
    for i in items:
        status[i["source"]] = status.get(i["source"], 0) + 1
    out = {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
           "date_bd": str(today), "version": VERSION, "per_site": status,
           "old_urls": sorted(old_urls), "dup_urls": sorted(dup_urls), "debug": debug, "items": items}
    json.dump(out, open("news.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("saved", len(items), "stories")
    report(debug, status)

if __name__ == "__main__":
    main()
