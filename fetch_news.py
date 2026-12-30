"""বাংলা সাইটগুলোর বিনোদন/শোবিজ পাতা থেকে খবরের শিরোনাম, ছবি ও লিংক এনে news.json লেখে।"""
import json, re, time, unicodedata, datetime as dt
from urllib.parse import urljoin, urlparse, unquote
from zoneinfo import ZoneInfo
from email.utils import parsedate_to_datetime
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor
import requests
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept-Language": "bn-BD,bn;q=0.9,en;q=0.8"}
BD = ZoneInfo("Asia/Dhaka")
MAX_ARTICLES = 80
KEEP_DAYS = 3          # আজ + আগের দুই দিন (বাংলাদেশ সময়)
ENT_URL = re.compile(r"entertainment|showbiz|binodon|glitz|বিনোদন|শোবিজ", re.I)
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

def most_work(text):
    return [name for name, pat in MOST_WORK if re.search(pat, text, re.I)]

def load_rules():
    """সাইটভিত্তিক বিশেষ নিয়ম। ফাইল না থাকলে বা ভুল হলে সাধারণ নিয়মে চলে।"""
    try:
        return json.load(open("site_rules.json", encoding="utf-8"))
    except Exception as e:
        print("site_rules.json পড়া যায়নি:", e)
        return {}

SITE_RULES = load_rules()

def since(days=KEEP_DAYS):
    first = dt.datetime.now(BD).date() - dt.timedelta(days=days - 1)
    return dt.datetime.combine(first, dt.time.min, tzinfo=BD)

def get(url):
    try:
        r = requests.get(url, headers=UA, timeout=20)
        r.raise_for_status()
        return r
    except Exception as e:
        print("   fail:", url, str(e)[:80])
        return None

def parse_dt(s):
    try:
        d = dt.datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=BD)
    except Exception:
        return None

# ---------- বিনোদন পাতা খোঁজা ও পড়া ----------
def soup_of(url):
    r = get(url)
    return (r, BeautifulSoup(r.content, "html.parser")) if r else (None, None)

def host_of(u):
    return urlparse(u).netloc.lower().replace("www.", "")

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

def clean_url(base, href):
    """লিংক পরিষ্কার করে। keep_query নিয়ম থাকলে ?id=… রাখা হয় (গণকণ্ঠ)।"""
    u = urljoin(base, href).split("#")[0]
    return u if SITE_RULES.get(host_of(u), {}).get("keep_query") else u.split("?")[0]

JUNK_IMG = re.compile(r"^data:|logo|placeholder|default|lazy[_-]|artboard|avatar|favicon|sprite|blank\.|spinner|"
                      r"play[-_ ]?store|google[-_ ]?play|app[-_ ]?store|\.svg(\?|$)|\.gif(\?|$)|/ads?/|advert|banner", re.I)

def pick_image(soup, url):
    """meta ট্যাগ, JSON-LD, তারপর খবরের লেখার ভেতরের ছবি থেকে প্রথম আসল ছবি।"""
    found = [m.get("content") for n in ("og:image", "og:image:secure_url", "twitter:image", "twitter:image:src", "image", "thumbnail")
             for m in soup.find_all("meta", attrs={"property": n}) + soup.find_all("meta", attrs={"name": n}) + soup.find_all("meta", attrs={"itemprop": n})]
    found += [l.get("href") for l in soup.find_all("link", rel="image_src")]
    for s in soup.find_all("script", type="application/ld+json"):
        found += re.findall(r'"(?:image|thumbnailUrl)"\s*:\s*(?:\[\s*)?(?:\{[^{}]*?"url"\s*:\s*)?"([^"]+)"', s.string or "")
    for img in soup.select('[itemprop="articleBody"] img, article img, figure img'):
        if not img.find_parent(["header", "footer", "nav", "aside"]):
            found.append(img.get("data-src") or img.get("data-original") or img.get("src"))
    gif_ok = SITE_RULES.get(host_of(url), {}).get("allow_gif")
    for src in found:
        if not src:
            continue
        src = src.replace("\\/", "/").strip()
        test = re.sub(r"\.gif(?=\?|$)", "", src) if gif_ok else src
        if not JUNK_IMG.search(test):
            return urljoin(url, src).replace(" ", "%20")
    return None

def embedded_links(html, base):
    """site_rules.json-এ link_pattern থাকলে পাতার ভেতরের ডেটা থেকেও খবরের লিংক নেয়।"""
    pat = SITE_RULES.get(host_of(base), {}).get("link_pattern")
    if not pat:
        return []
    text = re.sub(r"\\u002[fF]", "/", html).replace("\\/", "/")
    return list(dict.fromkeys(urljoin(base, p) for p in re.findall(pat, text)))

def post_pages(rule):
    """"আরো পড়ুন" বোতাম POST দিয়ে খবর আনলে (সংবাদ) সেই অংশগুলো আনে।"""
    lm = rule.get("load_more_post")
    for p in range(1, lm["pages"] + 1) if lm else []:
        try:
            r = requests.post(lm["url"], data={"page": p, **lm["data"]},
                              headers={**UA, "X-Requested-With": "XMLHttpRequest"}, timeout=20)
            r.raise_for_status()
        except Exception as e:
            print("   fail: load more", p, str(e)[:80])
            return
        yield BeautifulSoup(r.content.decode("utf-8", "replace"), "html.parser")

def listing_links(pages):
    links = []
    site_rule = SITE_RULES.get(host_of(pages[0]), {}) if pages else {}
    scope = site_rule.get("link_scope")          # শুধু মূল তালিকার ভেতরের লিংক (পাশের অন্য বিভাগ বাদ)
    selector = site_rule.get("link_selector")    # যে ধরনের লিংক শুধু মূল তালিকায় থাকে (আজকালের খবর)
    def sources():
        for page in pages:
            r, soup = soup_of(page)
            if soup:
                yield page, r, soup.select(selector or scope + " a[href]") if selector or scope else soup.find_all("a", href=True)
        for part in post_pages(site_rule):
            yield pages[0], None, part.find_all("a", href=True)
    for page, r, anchors in sources():
        ent, other = [], []
        for a in anchors:
            u = clean_url(page, a["href"])
            path = unquote(urlparse(u).path).rstrip("/")
            last = path.split("/")[-1]
            # খবরের লিংকে সাধারণত আইডি নম্বর বা লম্বা শিরোনাম থাকে
            # নির্দিষ্ট সাইটের বিশেষ নিয়ম আছে কিনা (site_rules.json)
            rule = SITE_RULES.get(host_of(u), {}).get("article_path")
            if rule and not re.match(rule, path):
                continue
            # বিশেষ নিয়ম থাকলে সেটিই চূড়ান্ত; না থাকলে সাধারণ নিয়ম
            if host_of(u) != host_of(page) or not (rule or re.search(r"\d{4,}", path) or len(last) >= 8 and ("-" in last or len(last) >= 20)):
                continue
            (ent if ENT_URL.search(path) else other).append(u)
        for u in ent + other + ([] if scope or selector else embedded_links(r.text, page)):
            if u not in links and u not in pages:
                links.append(u)
    limit = SITE_RULES.get(host_of(pages[0]), {}).get("max_links", MAX_ARTICLES) if pages else MAX_ARTICLES
    return links[:limit]

MONTHS = "জানুয়ারি ফেব্রুয়ারি মার্চ এপ্রিল মে জুন জুলাই আগস্ট সেপ্টেম্বর অক্টোবর নভেম্বর ডিসেম্বর".split()

def bangla_date(text):
    """'প্রকাশিত: ১২:৪৩, ২৪ ডিসেম্বর ২০২৬' থেকে সময় বের করে।"""
    nfc = lambda x: unicodedata.normalize("NFC", x)
    m = re.search(nfc(r"প্রকাশিত:\s*(\d{1,2}):(\d{2}),\s*(\d{1,2})\s+(\S+)\s+(\d{4})"), nfc(text))
    months = [nfc(x) for x in MONTHS]
    # "প্রকাশ: মঙ্গলবার, ২২ ডিসেম্বর ২০২৬, ১৫:৫১" ধরন (সময় নিউজ)
    s = re.search(nfc(r"প্রকাশ\s*:\s*[^,\d]+,\s*(\d{1,2})\s+(\S+)\s+(\d{4}),\s*(\d{1,2}):(\d{2})"), nfc(text))
    if s and s.group(2) in months:
        d, y, h, mi = (int(s.group(i)) for i in (1, 3, 4, 5))
        return dt.datetime(y, months.index(s.group(2)) + 1, d, h, mi, tzinfo=BD).isoformat()
    j = re.search(nfc(r"(\d{1,2})\s+(\S+)\s+(\d{4}),\s*(\d{1,2}):(\d{2})\s*(এএম|পিএম)"), nfc(text))
    if not m and j and j.group(2) in months:
        d, y, h, mi = (int(j.group(i)) for i in (1, 3, 4, 5))
        h = h % 12 + (12 if j.group(6) == nfc("পিএম") else 0)
        return dt.datetime(y, months.index(j.group(2)) + 1, d, h, mi, tzinfo=BD).isoformat()
    if not m or m.group(4) not in months:
        return None
    h, mi, d, y = (int(m.group(i)) for i in (1, 2, 3, 5))
    return dt.datetime(y, months.index(m.group(4)) + 1, d, h, mi, tzinfo=BD).isoformat()

def article_info(url):
    r, soup = soup_of(url)
    if not soup:
        return None
    def meta(*names):
        for n in names:
            t = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n}) or soup.find("meta", attrs={"itemprop": n})
            if t and t.get("content"):
                return t["content"]
    html = r.content.decode("utf-8", "replace")
    raw = meta("article:published_time", "og:article:published_time", "datePublished", "pubdate")
    if not raw:
        m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', html)
        t = soup.find("time", attrs={"datetime": True})
        raw = m.group(1) if m else (t["datetime"] if t else None)
    if not raw:
        raw = bangla_date(soup.get_text(" ", strip=True))
    if not raw:
        raw = meta("og:updated_time")
    if not raw:                              # শেষ উপায়: লিংকের ভেতরের তারিখ
        m = re.search(r"/(\d{4})/(\d{2})/(\d{2})/", url)
        raw = "-".join(m.groups()) + "T00:00:00+06:00" if m else None
    image = pick_image(soup, url)
    if not raw and image and SITE_RULES.get(host_of(url), {}).get("date_from_image"):
        m = re.search(r"/(20\d\d)/(\d\d)/(\d\d)/", image)
        raw = "-".join(m.groups()) + "T00:00:00+06:00" if m else None
    section = meta("article:section", "og:article:section", "articleSection") or ""
    if not section:
        m = re.search(r'"articleSection"\s*:\s*\[?\s*"([^"]+)"', html)
        section = m.group(1) if m else ""
    # অন্য বিভাগের খবর (সাইডবারের লিংক) বাদ
    if not ENT_URL.search(unquote(url)) and section and not ENT_WORD.search(section):
        return None
    return {"title": (meta("og:title", "twitter:title") or (soup.title.string if soup.title else "") or "").split("|")[0].strip(),
            "url": url, "when": parse_dt(raw) if raw else None, "image": image,
            "section": section, "summary": (meta("og:description", "description") or "")[:300],
            "related": embedded_links(html, url) + [clean_url(url, a["href"]) for a in soup.find_all("a", href=True)]}

# ---------- Shared ----------
STOP = set("এবং কিন্তু থেকে জন্য নিয়ে করে করা করলেন করেছেন হয়ে হলো হলেন হবে ছিল আছে তার তিনি এই সেই যে যা কী কেন কবে আর না নতুন এবার যখন সঙ্গে সাথে পর আগে বলে বললেন জানালেন অভিনেতা অভিনেত্রী তারকা".split())

def norm(text):
    return re.sub(r"[^a-z0-9\u0980-\u09FF]+", " ", (text or "").lower()).strip()

def toks(text):
    return {w for w in norm(text).split() if len(w) >= 2 and w not in STOP}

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
        d = parse_dt(i.get("published", ""))
        if d and i.get("date_only"):
            d += dt.timedelta(hours=23, minutes=59)
        return d or dt.datetime.max.replace(tzinfo=dt.timezone.utc)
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
            it.pop("dup", None)
            it.setdefault("also", [])
            kept.append(it)
        else:
            dropped += 1
            also = set(twin.get("also", [])) | set(it.get("also", [])) | {fam(it["source"])}
            twin["also"] = sorted(also - {fam(twin["source"])})
            it["dup"] = True      # "সব উৎস"-এ লুকানো, সাইট বেছে নিলে দেখাবে
            it["also"] = []
    print("duplicates hidden:", dropped)
    return kept + [i for i in items if i.get("dup")]

def norm_url(u):
    q = urlparse(u or "")
    path = q.path.rstrip("/")
    if q.query and SITE_RULES.get(host_of(u or ""), {}).get("keep_query"):
        path += "?" + q.query
    return q.netloc.lower().replace("www.", "") + (path if "news.google" in q.netloc else path.lower())

def classify(text):
    for name, pat in CATEGORIES:
        if re.search(pat, text):
            return name
    return "অন্যান্য"

def google_news(site):
    """সাইট সরাসরি ঢুকতে না দিলে Google News-এর প্রকাশ্য RSS থেকে শিরোনাম আনে (ছবি থাকে না)।"""
    p = urlparse(site)
    q = quote(f"site:{host_of(site)}{p.path.rstrip('/')} when:3d")
    r = get(f"https://news.google.com/rss/search?q={q}&hl=bn&gl=BD&ceid=BD:bn")
    out = []
    if not r:
        return out
    try:
        root = ET.fromstring(r.content)
    except Exception:
        return out
    for item in root.iter("item"):
        title = (item.findtext("title") or "").rsplit(" - ", 1)[0].split("|")[0].strip()
        link = item.findtext("link")
        try:
            when = parsedate_to_datetime(item.findtext("pubDate"))
        except Exception:
            continue
        if title and link:
            out.append((link, {"title": title, "when": when, "image": None, "section": "", "summary": ""}))
    return out[:MAX_ARTICLES]

def quintype_news(site):
    """যে সাইটের নিয়মে quintype_collection আছে (যেমন প্রথম আলো), তার নিজস্ব JSON থেকে ছবি ও আসল লিংকসহ খবর আনে।"""
    rule = SITE_RULES.get(host_of(site), {})
    slug = rule.get("quintype_collection")
    if not slug:
        return []
    base = "https://" + urlparse(site).netloc
    out, seen = [], set()

    def walk(node):
        if isinstance(node, list):
            for x in node:
                walk(x)
            return
        if not isinstance(node, dict):
            return
        title, stamp = node.get("headline"), node.get("published-at") or node.get("first-published-at")
        link = node.get("url") or (f"{base}/{node['slug']}" if node.get("slug") else None)
        if title and stamp and link:
            if link not in seen:
                seen.add(link)
                key = node.get("hero-image-s3-key")
                out.append((link, {"title": title.strip(), "when": dt.datetime.fromtimestamp(stamp / 1000, BD),
                                   "image": rule["image_base"] + quote(key) + "?w=640&auto=format%2Ccompress" if key else None,
                                   "section": " ".join(s.get("name") or "" for s in node.get("sections") or []),
                                   "summary": node.get("subheadline") or ""}))
            return
        for x in node.values():
            walk(x)

    for offset in range(0, 200, 50):
        r = get(f"{base}/api/v1/collections/{slug}?limit=50&offset={offset}")
        if not r:
            break
        try:
            before = len(out)
            walk(r.json().get("items", []))
        except Exception as e:
            print("   collection পড়া যায়নি:", e)
            break
        if len(out) == before:
            break
    print(f"   collection {slug}: {len(out)} stories")
    return out

def feed_news(site):
    """json_feed নিয়ম থাকলে সাইটের বিনোদন ডেটা-ফাইল থেকে খবর (এটিএন নিউজ)।"""
    f = SITE_RULES.get(host_of(site), {}).get("json_feed")
    r = get(f["url"]) if f else None
    if not r:
        return []
    try:
        posts = r.json()["posts"]
        posts = list(posts.values()) if isinstance(posts, dict) else posts
    except Exception as e:
        print("   feed পড়া যায়নি:", e)
        return []
    out = []
    for p in posts:
        url = f["link"] + str(p["post_id"])
        when = parse_dt(str(p.get("publish_time") or ""))
        if not when:
            info = article_info(url)
            when = info and info["when"]
        if p.get("title") and when:
            out.append((url, {"title": p["title"].strip(), "when": when, "section": "বিনোদন", "summary": "",
                              "image": f["image"] + p["img_path"] if p.get("img_path") else None}))
    print(f"   feed: {len(posts)} posts, {len(out)} used")
    return out

def timed_cards(site, rule):
    """card নিয়ম: তালিকার ব্লকে লিংক, ছবি ও সঠিক প্রকাশের সময় থাকে (দেশ রূপান্তর)।"""
    c, out, seen = rule["card"], [], set()
    for page in [site] + rule.get("extra_pages", []):
        r = get(page)
        if not r:
            continue
        html = r.content.decode("utf-8", "replace")
        if html.lstrip().startswith("{"):          # "আরও" বোতামের JSON উত্তর
            try:
                html = json.loads(html).get("html") or ""
            except Exception:
                continue
        for box in BeautifulSoup(html, "html.parser").select(c["item"]):
            a, pic = box.select_one(c["link"]), box.find("img")
            src = pic and (pic.get("data-original") or pic.get("data-src") or pic.get("src"))
            if c.get("time_from_image"):            # ছবির নামের ইউনিক্স সময় (গণকণ্ঠ)
                m = re.search(r"_(\d{10})(?=_|\.)", src or "")
                when = dt.datetime.fromtimestamp(int(m.group(1)), BD) if m else None
            elif c.get("time_text"):                # "শুক্রবার, ২৫ ডিসেম্বর, ২০২৬" (খবরপত্র)
                t = box.select_one(c["time_text"])
                nfc = lambda x: unicodedata.normalize("NFC", x)
                months = [nfc(x) for x in MONTHS]
                m = re.search(r"(\d{1,2})\s+([^\s,]+),?\s+(\d{4})", nfc(t.get_text(" ", strip=True))) if t else None
                when = dt.datetime(int(m[3]), months.index(m[2]) + 1, int(m[1]), tzinfo=BD) if m and m[2] in months else None
            else:
                t = box.select_one(c["time"])
                when = parse_dt(t.get("data-published", "")) if t else None
            if not (a and a.get("href") and when):
                continue
            url = clean_url(page, a["href"])
            if url in seen:
                continue
            seen.add(url)
            if src and JUNK_IMG.search(src):
                src = None                          # ছবি পরে খবরের পাতা থেকে নেওয়া হবে
            out.append((url, {"title": a.get_text(" ", strip=True), "when": when, "section": "বিনোদন", "summary": "",
                              "image": urljoin(page, src) if src else None,
                              **({"date_only": True} if c.get("time_text") else {})}))
    print(f"   timed cards: {len(out)} stories")
    return out

def card_news(site):
    """listing_cards নিয়ম: তালিকার পাতার প্রতিটি কার্ড থেকেই শিরোনাম, তারিখ ও ছবি (দৈনিক বাংলা)।"""
    rule = SITE_RULES.get(host_of(site), {})
    if not rule.get("listing_cards"):
        return []
    if rule.get("card"):
        return timed_cards(site, rule)
    nfc = lambda x: unicodedata.normalize("NFC", x)
    months = [nfc(x) for x in MONTHS]
    out, seen = [], set()
    for page in [site] + rule.get("extra_pages", []):
        r, soup = soup_of(page)
        if not soup:
            continue
        for a in soup.find_all("a", href=True):
            url = clean_url(page, a["href"])
            head, pic = a.find(["h2", "h3", "h4"]), a.find("img")
            m = re.search(r"(\d{1,2})\s+(\S+)\s+(\d{4})", nfc(a.get_text(" ", strip=True).split(nfc("•"))[-1]))
            if url in seen or host_of(url) != host_of(site) or not re.match(rule["article_path"], urlparse(url).path) \
               or not (head and m and m.group(2) in months):
                continue
            seen.add(url)
            when = dt.datetime(int(m.group(3)), months.index(m.group(2)) + 1, int(m.group(1)), tzinfo=BD)
            src = pic and (pic.get("data-src") or pic.get("src"))
            out.append((url, {"title": head.get_text(" ", strip=True), "when": when, "section": "বিনোদন", "summary": "",
                              "image": urljoin(page, src) if src else None, "date_only": True}))
    print(f"   listing cards: {len(out)} stories")
    return out

def more_pages(site):
    lm = SITE_RULES.get(host_of(site), {}).get("load_more")
    r = get(site) if lm else None
    m = re.search(lm["pattern"], r.text) if r else None
    return [f"{m[1]}{p}{m[2]}{m[3]}" for p in range(1, lm["pages"] + 1)] if m else []

def add_images(items, site):
    """ছবি নেই এমন খবরের জন্য Bing News-এর প্রকাশ্য RSS থেকে থাম্বনেইল মেলায় (সব খবরে না-ও পাওয়া যেতে পারে)।"""
    host = host_of(site)
    need = [i for i in items if i["source"] == host and not i.get("image")]
    if not need:
        return
    pics = []
    for q in (f"site:{host}/entertainment", f"site:{host} বিনোদন"):
        r = get(f"https://www.bing.com/news/search?q={quote(q)}&format=rss&setlang=bn&cc=BD")
        if not r:
            continue
        try:
            root = ET.fromstring(r.content)
        except Exception:
            continue
        for item in root.iter("item"):
            img = next((c.text for c in item if c.tag.split("}")[-1] == "Image" and c.text), None)
            if img:
                pics.append((toks((item.findtext("title") or "").split("|")[0]), img.replace("http://", "https://", 1)))
    for it in need:
        t = toks(it["title"])
        it["image"] = next((img for k, img in pics if t == k or overlap(t, k)), None)
    print("   images added:", sum(1 for i in need if i["image"]), "of", len(need))

def keep_old_images(items, old_items):
    """আগের রানে পাওয়া ছবি হারাতে দেয় না (Google News থেকে খবর প্রতিবার ছবি ছাড়া আসে)।"""
    old = {(o.get("source"), norm(o.get("title"))): o["image"] for o in old_items if o.get("image")}
    for i in items:
        if not i.get("image"):
            i["image"] = old.get((i["source"], norm(i["title"])))

def bing_image(item):
    """Google News থেকে আসা একটি খবরের শিরোনাম দিয়ে Bing-এ খোঁজে; একই সাইটের মিল থাকলেই ছবি নেয়।"""
    r = get(f"https://www.bing.com/news/search?q={quote(item['title'] + ' ' + item['source'])}&format=rss&setlang=bn&cc=BD")
    if not r:
        return None
    try:
        root = ET.fromstring(r.content)
    except Exception:
        return None
    want = toks(item["title"])
    for x in root.iter("item"):
        img = next((c.text for c in x if c.tag.split("}")[-1] == "Image" and c.text), None)
        found = toks((x.findtext("title") or "").split("|")[0])
        if img and item["source"] in unquote(x.findtext("link") or "") and (want == found or overlap(want, found)):
            return img.replace("http://", "https://", 1)
    return None

def add_images_by_title(items):
    need = [i for i in items if not i.get("image") and "news.google." in i["url"]]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i, img in zip(need, pool.map(bing_image, need)):
            i["image"] = img
    print("title search images:", sum(1 for i in need if i["image"]), "of", len(need))

def fix_images(items):
    """একই ছবি ৩ বা বেশি খবরে থাকলে সেটি সাইটের সাধারণ ছবি, তাই বাদ। ছবিহীন খবরের পাতা আবার দেখা হয়।"""
    count = {}
    for i in items:
        if i.get("image"):
            count[(i["source"], i["image"])] = count.get((i["source"], i["image"]), 0) + 1
    generic = {k for k, n in count.items() if n >= 3}
    for i in items:
        if (i["source"], i.get("image")) in generic:
            i["image"] = None
    need = [i for i in items if not i.get("image") and "news.google." not in i["url"]]
    with ThreadPoolExecutor(max_workers=6) as pool:
        for i, e in zip(need, pool.map(article_info, [i["url"] for i in need])):
            if e and e["image"] and (i["source"], e["image"]) not in generic:
                i["image"] = e["image"]
    print("missing images retried:", len(need), "still missing:", sum(1 for i in need if not i.get("image")))

def main():
    sites = json.load(open("sites.json"))
    trends = trends_us()
    print("trending terms:", len(trends))
    today = dt.datetime.now(BD).date()
    now = dt.datetime.now(dt.timezone.utc)
    items, status, seen_urls = [], {}, set()
    scoped = {}                                  # link_scope সাইটে এবার তালিকায় পাওয়া লিংক
    for site in sites:
        if isinstance(site, dict):
            site = site["url"]
        try:
            host = host_of(site)
            found = quintype_news(site) or feed_news(site) or card_news(site)
            links = [u for u, _ in found]
            if not SITE_RULES.get(host, {}).get("json_feed") and not any(e["when"] >= since() for _, e in found):
                links = listing_links(section_pages(site) + SITE_RULES.get(host, {}).get("extra_pages", []) + more_pages(site))
                found = []
                rule = SITE_RULES.get(host, {})
                if (rule.get("link_scope") or rule.get("link_selector")) and links:
                    scoped[host] = {norm_url(u) for u in links}
                queued = set(links)
                pool = ThreadPoolExecutor(max_workers=6)   # একসঙ্গে ৬টি খবরের পাতা পড়া
                for u, e in zip(links, pool.map(article_info, links)) if not rule.get("crawl_related") else []:
                    found.append((u, e))
                for u in links if rule.get("crawl_related") else []:   # তালিকাটি চলার মধ্যে বড় হয়
                    e = article_info(u)
                    found.append((u, e))
                    if rule.get("crawl_related") and e and e["when"] and e["when"] >= since():
                        for r in e.get("related", []):
                            if (r not in queued and len(links) < rule.get("max_links", MAX_ARTICLES)
                                    and host_of(r) == host and re.match(rule["article_path"], urlparse(r).path)):
                                queued.add(r)
                                links.append(r)
                    time.sleep(0.3)
                pool.shutdown()
            if not any(e and e["when"] and e["title"] and e["when"] >= since() for _, e in found):
                print("   direct fetch gave nothing, trying Google News")
                found = google_news(site)
            kept = 0
            for u, e in found:
                if not e or not e["when"] or not e["title"]:
                    continue
                when = e["when"]
                if when < since() or when > now + dt.timedelta(hours=1):
                    continue
                if norm_url(u) in seen_urls:
                    continue
                seen_urls.add(norm_url(u))
                items.append({"title": e["title"], "url": u, "source": host,
                              "category": classify(f"{e['title']} {e['section']}"),
                              "image": e["image"], "published": when.isoformat(),
                              "trending": False, "trend_term": None, "_s": e["summary"],
                              **({"date_only": True} if e.get("date_only") else {})})
                kept += 1
            status[host] = status.get(host, 0) + kept
            print(f"{host}: links={len(links)} kept={kept}")
        except Exception as e:          # এই সাইট বাদ দিয়ে পরেরটিতে যাও
            print("site failed:", site, e)
    # Keep stories saved by earlier runs (feeds only show the newest posts), drop anything from before the 3-day window.
    try:
        old_items = json.load(open("news.json", encoding="utf-8")).get("items", [])
    except Exception:
        old_items = []
    hosts = {host_of(x["url"] if isinstance(x, dict) else x) for x in sites}
    for o in old_items:
        if o.get("source") not in hosts:
            continue
        w = parse_dt(o.get("published", ""))
        if not w or not o.get("url") or norm_url(o["url"]) in seen_urls:
            continue
        if w < since():
            continue
        # আগে পাশের তালিকা থেকে ঢুকে পড়া অন্য বিভাগের পুরোনো খবর বাদ
        if o["source"] in scoped and norm_url(o["url"]) not in scoped[o["source"]]:
            continue
        # আগে Google News থেকে আসা ছবিহীন কপি থাকলে, আসল লিংকের খবরটিই রাখা হবে
        if "news.google." in o["url"] and any(i["source"] == o["source"] and norm(i["title"]) == norm(o.get("title"))
                                              for i in items):
            continue
        seen_urls.add(norm_url(o["url"]))
        items.append(o)
    # বিভাগ-পাতার নাম (যেমন "শোবিজ") খবর নয়; site_rules.json-এ সাইট অনুযায়ী লেখা থাকে
    items = [i for i in items
             if i["title"].strip() not in SITE_RULES.get(i["source"], {}).get("not_news_titles", [])]
    keep_old_images(items, old_items)
    fix_images(items)
    for site in sites:
        add_images(items, site["url"] if isinstance(site, dict) else site)
    add_images_by_title(items)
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
    out = {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
           "date_bd": str(today), "per_site": status, "items": items}
    json.dump(out, open("news.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("saved", len(items), "stories")

if __name__ == "__main__":
    main()
