"""বাংলা সাইটগুলোর বিনোদন/শোবিজ পাতা থেকে খবরের শিরোনাম, ছবি ও লিংক এনে news.json লেখে।"""
import json, re, time, os, threading, unicodedata, datetime as dt
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlparse, unquote, quote
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo
import requests
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept-Language": "bn-BD,bn;q=0.9,en;q=0.8"}
BD = ZoneInfo("Asia/Dhaka")
TARGET = 25                        # প্রতি সাইটে আজকের অন্তত এতগুলো খবরের চেষ্টা
MAX_ARTICLES = 60                  # প্রতি সাইটে সর্বোচ্চ কয়টি লিংক দেখা হবে
SITE_SECONDS = 420                 # একটি সাইটে সর্বোচ্চ সময়
WORKERS = 12                       # একসাথে কয়টি সাইট
ENT_URL = re.compile(r"entertainment|literature-culture/films|showbiz|binodon|glitz|tara-?jhilmil|বিনোদন|শোবিজ", re.I)
ENT_WORD = re.compile(r"বিনোদন|শোবিজ|তারাঝিলমিল|ঢালিউড|ঢালিউড|বলিউড|হলিউড|টলিউড|টেলিভিশন|নাটক|চলচ্চিত্র|সিনেমা|সংগীত|সঙ্গীত|ওটিটি|entertainment|showbiz|glitz", re.I)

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
GLOCK, GLAST = threading.Lock(), [0.0]
GOOGLE_GAP = 2.0               # Google News-এ দুই অনুরোধের মাঝে ন্যূনতম সেকেন্ড

def diag():
    return getattr(LOCAL, "diag", None)

def google_wait():
    """সব থ্রেড মিলে Google-কে ধীরে অনুরোধ পাঠায়, নইলে 429 দেয়।"""
    with GLOCK:
        time.sleep(max(0, GLAST[0] + GOOGLE_GAP - time.time()))
        GLAST[0] = time.time()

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
    google = host == "news.google.com"
    for attempt in (1, 2):
        if google:
            google_wait()
        try:
            r = requests.get(url, headers=UA, timeout=20)
            r.raise_for_status()
            return r
        except Exception as e:
            kind, msg = err_kind(e), str(e)[:80]
        if google and kind == "429" and attempt == 1:
            time.sleep(20)
            continue
        break
    if not google:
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
        key = ("google " if google else "") + kind
        d["errors"][key] = d["errors"].get(key, 0) + 1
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

def is_today(when, now):
    """বাংলাদেশের আজকের তারিখের খবর কি না।"""
    return bool(when) and when.astimezone(BD).date() == now.astimezone(BD).date()

BN_MONTHS = "জানুয়ারি ফেব্রুয়ারি মার্চ এপ্রিল মে জুন জুলাই আগস্ট সেপ্টেম্বর অক্টোবর নভেম্বর ডিসেম্বর".split()

def bn_date(text):
    """পাতায় লেখা 'প্রকাশ: ২৪ ডিসেম্বর ২০২৬' ধরনের তারিখ পড়ে।
    'প্রকাশ' শব্দ ছাড়া তারিখ ধরা হয় না, কারণ অনেক সাইটের মাথায় আজকের তারিখ লেখা থাকে।"""
    nfc = lambda s: unicodedata.normalize("NFC", s)
    t = nfc(text).translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789"))
    bn = [nfc(m) for m in BN_MONTHS]
    en = "january february march april may june july august september october november december".split()
    m = re.search(r"(?:প্রকাশ|Published)[^0-9]{0,40}(\d{1,2})\s*(" + "|".join(bn + en) + r")[,\s]*(\d{4})", t, re.I)
    if not m:
        return None
    name = m.group(2).lower()
    month = (bn.index(name) if name in bn else en.index(name)) + 1
    try:
        return dt.datetime(int(m.group(3)), month, int(m.group(1)), tzinfo=BD)
    except ValueError:
        return None

# ---------- বিনোদন পাতা খোঁজা ও পড়া ----------
def soup_of(url):
    r = get(url)
    content = r.content if r else None
    return (content, BeautifulSoup(content, "html.parser")) if content else (None, None)

def host_of(u):
    return urlparse(u).netloc.lower().replace("www.", "")

SECTION_GUESSES = ("/entertainment", "/category/entertainment", "/category/বিনোদন", "/bangla/entertainment", "/binodon")
JUNK_URL = re.compile(r"/(cdn-cgi|tag|tags|topic|topics|author|category|categories|page|about|contact|privacy|terms|advertise|form-gallery|gallery|video|videos|photo|photos|archive)(/|$)", re.I)

ID_QUERY = re.compile(r"(?:^|&)[\w-]*(?:id|news)[\w-]*=\d+", re.I)

def clean_url(u):
    """#অংশ ও বাড়তি প্যারামিটার বাদ দেয়, তবে খবরের আইডি (যেমন details.php?id=115550) রাখে।"""
    u = u.split("#")[0]
    base, _, query = u.partition("?")
    return u if ID_QUERY.search(query) else base

# ঠিকানায় বিনোদনের প্রমাণ না থাকলে শিরোনাম ও সারাংশে এই শব্দগুলো খোঁজা হয়
ENT_TEXT = re.compile(r"ঢালিউড|বলিউড|হলিউড|টলিউড|অভিনেতা|অভিনেত্রী|চিত্রনায়|সিনেমা|চলচ্চিত্র|ওটিটি|ওয়েব সিরিজ|নাটক|কণ্ঠশিল্পী|গায়ক|গায়িকা|কনসার্ট")
ENT_DESK = re.compile(r"(?:বিনোদন|শোবিজ)\s*(?:ডেস্ক|প্রতিবেদক|রিপোর্ট|প্রতিবেদন)")

def section_pages(site):
    if urlparse(site).path.strip("/"):
        return [site]                       # সরাসরি বিভাগের লিংক দেওয়া হয়েছে
    r, soup = soup_of(site)
    if not soup:
        return []
    found = []
    for a in soup.find_all("a", href=True):
        u = urljoin(site, a["href"]).split("#")[0].split("?")[0]
        label = a.get_text(strip=True)
        path = unquote(urlparse(u).path).strip("/")
        if host_of(u).endswith(host_of(site)) and path.count("/") <= 1 and not re.search(r"\d{4,}", path) \
           and (label in ("বিনোদন", "শোবিজ", "তারাঝিলমিল", "গ্লিটজ") or ENT_URL.search(path)) and u not in found:
            found.append(u)
    return found[:3]

def listing_links(pages):
    links, d = [], diag()
    for page in pages:
        r, soup = soup_of(page)
        if not soup:
            continue
        if d is not None:
            d["pages_ok"].append(page)
        ent, other = [], []
        for a in soup.find_all("a", href=True):
            u = clean_url(urljoin(page, a["href"]))
            path = unquote(urlparse(u).path).rstrip("/")
            last = path.split("/")[-1]
            # খবরের লিংকে সাধারণত আইডি নম্বর বা লম্বা শিরোনাম থাকে
            if JUNK_URL.search(path) or host_of(u) != host_of(page) or not (re.search(r"\d{4,}", path + "?" + urlparse(u).query) or len(last) >= 8 and ("-" in last or len(last) >= 20)):
                continue
            (ent if ENT_URL.search(path) else other).append(u)
        for u in ent + other:
            if u not in links and u not in pages:
                links.append(u)
    return links[:MAX_ARTICLES]

def crumbs(soup):
    parts = [t.get_text(" ") for t in soup.select('[class*=breadcrumb]')]
    parts += [t.string for t in soup.find_all("script", type="application/ld+json")
              if t.string and "BreadcrumbList" in t.string]
    return " ".join(parts)[:3000]

def reject(why, sample):
    d = diag()
    if d is None:
        return
    d["rejected"][why] = d["rejected"].get(why, 0) + 1
    if len(d["samples"].setdefault(why, [])) < 3:
        d["samples"][why].append(unquote(sample or ""))

def article_info(url):
    r, soup = soup_of(url)
    if not soup:
        reject("পাতা খোলেনি", url)
        return None
    def meta(*names):
        for n in names:
            t = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n}) or soup.find("meta", attrs={"itemprop": n})
            if t and t.get("content"):
                return t["content"]
    html = r.decode("utf-8", "replace")
    raw = meta("article:published_time", "og:article:published_time", "datePublished", "pubdate")
    if not raw:
        m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', html)
        t = soup.find("time", attrs={"datetime": True})
        raw = m.group(1) if m else (t["datetime"] if t else None)
    section = meta("article:section", "og:article:section", "articleSection") or ""
    if not section:
        m = re.search(r'"articleSection"\s*:\s*\[?\s*"([^"]+)"', html)
        section = m.group(1) if m else ""
    # শুধু বিনোদন: লিংক, বিভাগ বা breadcrumb-এ প্রমাণ না থাকলে বাদ
    if not (ENT_URL.search(unquote(urlparse(url).path)) or ENT_WORD.search(section) or ENT_WORD.search(crumbs(soup))
            or ENT_DESK.search(soup.get_text(" ", strip=True))
            or ENT_TEXT.search(f"{meta('og:title') or (soup.title.string if soup.title else '') or ''} {meta('og:description', 'description') or ''}")):
        reject("বিনোদন প্রমাণ হয়নি", url)
        return None
    return {"raw_date": raw, "title": (meta("og:title", "twitter:title") or (soup.title.string if soup.title else "") or "").strip(),
            "url": url, "when": (parse_dt(raw) if raw else None) or bn_date(soup.get_text(" ", strip=True)), "image": meta("og:image", "twitter:image"),
            "section": section, "summary": (meta("og:description", "description") or "")[:300]}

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

def norm_url(u):
    q = urlparse(u or "")
    query = "?" + q.query if ID_QUERY.search(q.query) else ""
    return (q.netloc.lower().replace("www.", "") + q.path.rstrip("/") + query).lower()

def classify(text):
    for name, pat in CATEGORIES:
        if re.search(pat, text, re.I):
            return name
    return "অন্যান্য"

# ---------- বিকল্প পথ: পাতা থেকে কিছু না পেলে ----------
def sitemap_entries(site):
    p = urlparse(site)
    base = f"{p.scheme}://{p.netloc}"
    r = get(base + "/robots.txt")
    maps = re.findall(r"(?im)^sitemap:\s*(\S+)", r.text) if r else []
    maps = sorted(maps + [base + "/news-sitemap.xml"], key=lambda m: "news" not in m.lower())
    out = []
    for m in list(dict.fromkeys(maps))[:4]:
        r = get(m)
        if not r:
            continue
        try:
            root = ET.fromstring(r.content)
        except Exception:
            continue
        for node in root:
            d = {}
            for ch in node.iter():
                d.setdefault(ch.tag.split("}")[-1], (ch.text or "").strip())
            u = d.get("loc", "")
            when = parse_dt(d.get("publication_date", ""))
            if d.get("title") and ENT_URL.search(unquote(u)):
                img = next((c.text.strip() for c in node.iter() if c.tag.endswith("image}loc") and c.text), None)
                out.append({"title": d["title"], "url": u, "when": when, "image": img, "section": "", "summary": ""})
    oldest = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    out.sort(key=lambda e: e["when"] or oldest, reverse=True)
    return out

def feed_entries(site):
    """RSS ফিড: বিনোদন বিভাগের ফিড, না পেলে পুরো সাইটের ফিড থেকে বিনোদন খবর।"""
    p = urlparse(site)
    base = f"{p.scheme}://{p.netloc}"
    for path, ent_feed in (("/category/entertainment/feed", True), ("/entertainment/feed", True),
                           ("/feed", False), ("/rss.xml", False)):
        r = get(base + path)
        if not r:
            continue
        try:
            root = ET.fromstring(r.content.strip())
        except Exception:
            continue
        out = []
        for it in root.iter("item"):
            u = (it.findtext("link") or "").strip()
            cats = " ".join(c.text or "" for c in it.findall("category"))
            if not (ent_feed or ENT_URL.search(unquote(u)) or ENT_WORD.search(cats)):
                continue
            raw = it.findtext("pubDate") or it.findtext("{http://purl.org/dc/elements/1.1/}date") or ""
            out.append({"title": (it.findtext("title") or "").strip(), "url": u, "when": parse_dt(raw),
                        "raw_date": raw, "image": None, "section": cats, "summary": ""})
        if out:
            return out[:MAX_ARTICLES]
    return []

def gnews_entries(site):
    p = urlparse(site)
    path = p.path.rstrip('/')
    if not ENT_URL.search(unquote(path)):      # শুধু বিনোদন অংশেই খোঁজা
        path = "/entertainment"
    out = []
    # প্রথমে বিনোদন অংশে; কিছু না পেলে পুরো সাইটে বিনোদনের শব্দ দিয়ে
    for q in (f"site:{host_of(site)}{path} when:1d",
              f"site:{host_of(site)} (বিনোদন OR অভিনেতা OR অভিনেত্রী OR সিনেমা) when:1d"):
        r = get("https://news.google.com/rss/search?q=" + quote(q) + "&hl=bn&gl=BD&ceid=BD:bn")
        if not r:
            break
        try:
            root = ET.fromstring(r.content)
        except Exception:
            break
        for it in root.iter("item"):
            try:
                when = parsedate_to_datetime(it.findtext("pubDate"))
            except Exception:
                continue
            title = (it.findtext("title") or "").rsplit(" - ", 1)[0].strip()
            out.append({"title": title, "url": it.findtext("link"), "when": when, "image": None, "section": "", "summary": ""})
        if out:
            break
    return out[:MAX_ARTICLES]

def page_entries(links):
    for u in links:
        e = article_info(u)
        time.sleep(0.3)
        if e:
            yield e

# ---------- থাম্বনেইল ----------
def real_url(u):
    """Google News লিংক থেকে মূল খবরের লিংক বের করে (না পারলে None)।"""
    try:
        aid = urlparse(u).path.split("/")[-1]
        page = get("https://news.google.com/rss/articles/" + aid)
        google_wait()
        div = BeautifulSoup(page.text, "html.parser").find(attrs={"data-n-a-sg": True})
        req = ["garturlreq", [["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None, None, None, 0, 1],
               "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0], aid, int(div["data-n-a-ts"]), div["data-n-a-sg"]]
        r = requests.post("https://news.google.com/_/DotsSplashUi/data/batchexecute", headers=UA, timeout=20,
                          data={"f.req": json.dumps([[["Fbv4je", json.dumps(req)]]])})
        return json.loads(json.loads(r.text.split("\n\n")[1])[0][2])[1]
    except Exception as e:
        print("   decode fail:", str(e)[:80])
        return None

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
    fails, decoded = 0, 0
    oldest = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    newest = sorted(items, key=lambda i: parse_dt(i.get("published", "")) or oldest, reverse=True)
    todo = [i for i in newest if not i.get("image")][:400]     # নতুন খবরের ছবি আগে
    for it in todo:
        if "news.google.com" in it["url"] and fails < 5 and decoded < 200:
            u = real_url(it["url"])
            decoded += 1
            if u:
                fails, it["url"] = 0, u
            else:
                fails += 1
    todo = [i for i in todo if "news.google.com" not in i["url"]]
    with ThreadPoolExecutor(WORKERS) as pool:
        for it, img in zip(todo, pool.map(lambda i: quick_image(i["url"]), todo)):
            it["image"] = img
    for it in [i for i in todo if not i.get("image")][:READER_LIMIT]:
        html = via_reader(it["url"])
        it["image"] = pick_image(html, it["url"]) if html else None
    for host in sorted({i["source"] for i in items}):
        g = [i for i in items if i["source"] == host]
        print("images", host, sum(1 for i in g if i.get("image")), "of", len(g))

def collect(site, known, now, skip=frozenset(), have=frozenset()):
    """একটি সাইটের আজকের বিনোদন খবর আনে।
    known = আগে আনা আজকের লিংক, skip = আগে দেখা পুরনো লিংক, have = এই সাইটের আগে আনা আজকের শিরোনাম।"""
    start = time.time()
    d = LOCAL.diag = {"errors": {}, "dead": {}, "pages_ok": [], "rejected": {}, "samples": {}, "no_curl": False}
    direct = bool(urlparse(site).path.strip("/"))   # বিনোদন পাতার সরাসরি লিংক
    pages = section_pages(site)
    links = listing_links(pages) if pages else []
    if not links and not direct:                    # শুধু মূল ঠিকানা দিলে অন্য সম্ভাব্য ঠিকানা খোঁজা
        p = urlparse(site)
        for guess in SECTION_GUESSES:
            page = f"{p.scheme}://{p.netloc}{quote(guess)}"
            if page not in pages:
                links = listing_links([page])
            if links:
                break
    old = sum(1 for u in links if norm_url(u) in known)      # আগে আনা খবর আবার পড়া হয় না
    fresh = [u for u in links if norm_url(u) not in known and norm_url(u) not in skip]
    out, found, stale, titles, lookups = [], {}, [], set(have), 0
    for way, source in (("page", lambda: page_entries(fresh)), ("sitemap", lambda: sitemap_entries(site)),
                        ("feed", lambda: feed_entries(site)), ("google", lambda: gnews_entries(site))):
        # আজকের খবর যথেষ্ট না হলে পরের উৎস থেকেও নেওয়া হয়
        if (way != "page" and len(titles) >= TARGET) or time.time() - start > SITE_SECONDS:
            break
        for e in source():
            if time.time() - start > SITE_SECONDS or len(out) >= MAX_ARTICLES:
                break
            u = e["url"]
            if not u or norm_url(u) in known or (way != "page" and norm_url(u) in skip):
                continue
            found[way] = found.get(way, 0) + 1
            w = e["when"]
            if not w and way in ("sitemap", "feed") and lookups < 40:   # খবরটি খুলে তারিখ দেখা
                lookups += 1
                info = article_info(u)
                w = e["when"] = info and info["when"]
            if not w:
                reject("তারিখ পড়া যায়নি", f"{u}  [তারিখ: {e.get('raw_date')}]")
            elif not is_today(w, now):
                stale.append(norm_url(u))
                reject("আজকের নয়", f"{u}  [তারিখ: {w.isoformat()}]")
            elif not e["title"]:
                reject("শিরোনাম নেই", u)
            elif norm(e["title"]) not in titles:
                titles.add(norm(e["title"]))
                out.append(e)
    info = {"links": len(links), "known": old, "found": found, "kept": len(out), "today": len(titles),
            "errors": d["errors"], "rejected": d["rejected"], "samples": d["samples"], "pages": d["pages_ok"][:3],
            "no_curl": d["no_curl"], "timed_out": time.time() - start > SITE_SECONDS, "stale": stale}
    LOCAL.diag = None
    return host_of(site), out, info

# ---------- কোন সাইট থেকে কেন খবর আসেনি ----------
def reason_of(i):
    errs, rej = i.get("errors", {}), i.get("rejected", {})
    site_errs = [k for k in errs if not k.startswith("google ")]
    if "error" in i:
        return "CODE_ERROR", "কোডে ত্রুটি: " + i["error"]
    if i.get("kept"):
        return "DUPLICATE", "খবর পাওয়া গেছে, কিন্তু অন্য সাইটে আগে প্রকাশিত হওয়ায় বাদ"
    if rej.get("তারিখ পড়া যায়নি"):
        return "NO_DATE", "খবরের তারিখ পড়া যায়নি"
    if rej.get("আজকের নয়"):
        return "OLD", "আজকের তারিখের কোনো খবর পাওয়া যায়নি"
    if not i.get("pages") and any(k in ("403", "401", "429", "503") for k in site_errs):
        return "BLOCKED", "সাইট আমাদের অনুরোধ আটকে দিচ্ছে"
    if not i.get("pages") and any(k in ("connection", "timeout", "DNS", "SSL", "redirect-loop") for k in site_errs):
        return "DOWN", "সাইটে সংযোগ করা যায়নি (বন্ধ, ভুল ঠিকানা বা সার্ভার সমস্যা)"
    if rej.get("বিনোদন প্রমাণ হয়নি"):
        return "NOT_ENT", "পাতার লিংকগুলো বিনোদন খবর বলে ধরা যায়নি"
    if i.get("timed_out"):
        return "TIMEOUT", "সাইটের জন্য বরাদ্দ সময় শেষ"
    if "google 429" in errs:
        return "GOOGLE_LIMIT", "বিকল্প পথে Google News বেশি অনুরোধের জন্য ফিরিয়ে দিয়েছে"
    return "NO_LINKS", "বিনোদন পাতা বা খবরের লিংক পাওয়া যায়নি"

def report(debug, status):
    bad = sorted((reason_of(debug.get(h, {})) + (h,)) for h, n in status.items() if not n)
    lines = ["========== সাইট রিপোর্ট ==========",
             f"মোট {len(status)}টি সাইট | খবর এসেছে {len(status) - len(bad)}টি | আসেনি {len(bad)}টি"]
    if any(i.get("no_curl") for i in debug.values()):
        lines.append("সতর্কতা: curl_cffi ইনস্টল নেই! .github/workflows/hourly.yml ফাইলটি আপডেট করুন।")
    for code, text, host in bad:
        i = debug.get(host, {})
        lines.append(f"\n[{code}] {host} — {text}")
        lines.append(f"    ত্রুটি={i.get('errors')} লিংক={i.get('links')} পাওয়া={i.get('found')} বাদ={i.get('rejected')}")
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
    try:
        saved = json.load(open("news.json", encoding="utf-8"))
    except Exception:
        saved = {}
    # আগের দিনের খবর রাখা হয় না
    old_items = [o for o in saved.get("items", []) if is_today(parse_dt(o.get("published", "")), now)]
    known = {norm_url(o.get("url")) for o in old_items}
    skip = dict.fromkeys(saved.get("skip", []))
    urls = [s["url"] if isinstance(s, dict) else s for s in sites]

    def fetch_site(site):
        try:
            have = {norm(o.get("title")) for o in old_items if o.get("source") == host_of(site)}
            return collect(site, known, now, frozenset(skip), have)
        except Exception as e:                  # একটি সাইটের সমস্যায় পুরো কাজ থামবে না
            print("   site error:", site, str(e)[:100])
            return host_of(site), [], {"error": str(e)[:100]}

    with ThreadPoolExecutor(WORKERS) as pool:
        for host, entries, info in pool.map(fetch_site, urls):
            status.setdefault(host, 0)
            skip.update(dict.fromkeys(info.pop("stale", [])))
            debug[host] = info
            print(host, {k: info.get(k) for k in ("links", "known", "found", "kept", "today", "error") if k in info})
            for e in entries:
                u = e["url"]
                if norm_url(u) in seen_urls:
                    continue
                seen_urls.add(norm_url(u))
                items.append({"title": e["title"], "url": u, "source": host,
                              "category": classify(f"{e['title']} {e['section']}"),
                              "image": e["image"], "published": e["when"].isoformat(),
                              "trending": False, "trend_term": None, "_s": e["summary"]})
    # আজ আগের রানে পাওয়া খবরও রাখা হয়
    by_title = {(i["source"], i["title"]): i for i in items}
    for o in old_items:
        twin = by_title.get((o.get("source"), o.get("title")))
        if twin:                        # আগে পাওয়া ছবি ও আসল লিংক আবার ব্যবহার
            if o.get("image"):
                twin["image"], twin["url"] = o["image"], o["url"]
            elif "news.google.com" in twin["url"] and "news.google.com" not in o.get("url", "news.google.com"):
                twin["url"] = o["url"]   # আগে বের করা আসল লিংক রাখা
            continue
        if not o.get("url") or norm_url(o["url"]) in seen_urls:
            continue
        seen_urls.add(norm_url(o["url"]))
        items.append(o)
    add_images(items)
    items = dedupe(items)   # same story on 2 sites: only the earliest-published copy stays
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
    status = {h: 0 for h in status}
    for i in items:
        status[i["source"]] = status.get(i["source"], 0) + 1
    out = {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
           "date_bd": str(today), "per_site": status, "debug": debug, "skip": list(skip)[-5000:], "items": items}
    json.dump(out, open("news.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("saved", len(items), "stories")
    report(debug, status)

if __name__ == "__main__":
    main()
