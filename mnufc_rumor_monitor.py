import hashlib
import html
import json
import os
import re
import urllib.parse
import urllib.request
import urllib.error
from datetime import datetime, timezone
from html.parser import HTMLParser


# 1. Configuration
STATE_FILE = "seen_rumors.json"
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")
X_BEARER_TOKEN = os.environ.get("X_BEARER_TOKEN", "")

# BEFORE
from datetime import datetime, timezone
# AFTER
from datetime import datetime, timedelta, timezone
MAX_AGE_DAYS = 7

# Add X/Twitter handles (without the @) you want to monitor directly
X_ACCOUNTS = [
    "andygreder",
    "tombogert",
    "benwright",
    "CLMerlo",
    "ManuelVeth",
    "MNUFC_News",
    "DiMarzio",
    "BundesligaSpot",
    "football_oranje",
    "BurleJunior",
    "Record_portugal",
    "MatteMotetto",
    "Marca",
    "Yagosaboncuoglu",
    "Solofichajes123",
    "Footmercato",
    "Joost_Blaauwhof",
    "nonleaguepaper"
]

X_SEARCH_QUERY = (
    '(MNUFC OR "Minnesota United" OR "Loons") '
    '(transfer OR loan OR sign OR signed OR signing OR bid OR fee OR medical OR "free agent") '
    '-is:retweet'
)

TRANSFER_SITES = [
    "https://www.mnufc.com/news/topics/transfer-news/",
    "https://www.transferfeed.com/clubs/minnesota-united/",
    "https://www.transfermarkt.us/",
    "https://www.fotmob.com/transfers/",
    "https://www.skysports.com/football/transfer-news/",
    "https://www.espn.com/soccer/transfers-news-and-features/",
    "https://www.sofascore.com/news?category=transfers/",
    "https://www.marca.com/en/football/transfer-market.html/",
    "https://www.teamtalk.com/",
    "https://www.footballtransfers.com/us/transfers/",
    "https://www.si.com/soccer/transfers/",
    "https://www.football365.com/transfer-gossip/",
    "https://www.caughtoffside.com/tags/transfer-news-rumours/",
    "https://footballwhispers.com/transfers/",
    "https://www.90min.com/categories/transfer/",
    "https://talksport.com/football/transfer-rumours/",
    "https://www.101greatgoals.com/news/transfers/",
    "https://bleacherreport.com/transfer-window/",
    "https://www.sportinglife.com/football/transfer-centre/",
    "https://www.sbnation.com/transfer-rumors/",
    "https://www.sportbible.com/transfers/",
    "https://www.mirror.co.uk/sport/football/transfer-news/",
    "https://thisisfutbol.com/category/transfers/",
    "https://www.thesun.co.uk/topic/transfer-news/",
    "https://www.footballshoot.com/",
    "https://www.foottheball.com/transfers/",
    "https://goalballlive.com/transfer-news/",
    "https://www.e360hubs.com/",
]

# Sites dedicated purely to MNUFC don't require the team name in every headline
MNUFC_DEDICATED_DOMAINS = ("mnufc.com", "transferfeed.com/clubs/minnesota-united")

TEAM_RE = re.compile(r"\b(minnesota united|mnufc|loons|allianz field)\b", re.I)
TRANSFER_RE = re.compile(
    r"\b(transfer|rumor|rumour|loan|sign|signed|signing|option|bid|fee|medical|"
    r"out of contract|free agent|dp|tam|gam|deal|target|linked|join|exit|depart)\b",
    re.I,
)

# Common stopwords stripped when clustering similar rumors from multiple sources
STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "minnesota", "united",
    "mnufc", "loons", "transfer", "rumor", "rumour", "rumors", "rumours", "news",
    "update", "updates", "report", "reports", "says", "said", "linked", "target",
    "deal", "sign", "signing", "signed", "loan", "mls", "club", "player", "move",
    "into", "over", "amid", "after", "near", "close", "could", "will", "have",
    "has", "are", "was", "were", "new", "more", "latest", "here", "what", "about",
}

# UPDATED: Add ScraperAPI key (leave empty to disable fallback)
SCRAPERAPI_KEY = os.environ.get("SCRAPERAPI_KEY", "")
SCRAPERAPI_RENDER_JS = os.environ.get("SCRAPERAPI_RENDER_JS", "true").lower() == "true"

# HTTP codes that trigger the scraping API fallback
BLOCKED_STATUS_CODES = {403, 429, 503, 520, 521, 522, 523}
CHALLENGE_MARKERS = (
    "cf-browser-verification",
    "just a moment...",
    "enable javascript and cookies",
    "attention required! | cloudflare",
)

# 2. HTML Link Extractor (stdlib only)
class LinkExtractor(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__()
        self.base_url = base_url
        self.links: list[tuple[str, str]] = []
        self._current_href: str | None = None
        self._current_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            attr_dict = dict(attrs)
            href = attr_dict.get("href")
            if href:
                self._current_href = urllib.parse.urljoin(self.base_url, href)
                self._current_text = []

    def handle_data(self, data: str) -> None:
        if self._current_href is not None:
            self._current_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._current_href is not None:
            text = html.unescape(" ".join(self._current_text))
            text = re.sub(r"\s+", " ", text).strip()
            if len(text) >= 18:  # skip nav buttons / short labels
                self.links.append((text, self._current_href))
            self._current_href = None
            self._current_text = []



# 3. State & Deduplication Helpers
def load_seen() -> set[str]:
    if not os.path.exists(STATE_FILE):
        return set()
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        return set(json.load(f))


def save_seen(seen: set[str]) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(seen), f, indent=2)


def make_key(source: str, text: str, url: str) -> str:
    norm = re.sub(r"\s+", " ", text.lower()).strip()[:160]
    return hashlib.sha256(f"{source}|{norm}|{url}".encode("utf-8")).hexdigest()


def tokenize(text: str) -> set[str]:
    words = re.findall(r"[a-z]{3,}", text.lower())
    return {w for w in words if w not in STOPWORDS}


def cluster_items(items: list[dict]) -> list[list[dict]]:
    """Group new rumor items covering the same story/player across sources."""
    clusters: list[list[dict]] = []
    for item in items:
        tokens = tokenize(item["text"])
        placed = False
        for cluster in clusters:
            rep_tokens = tokenize(cluster[0]["text"])
            if not tokens or not rep_tokens:
                continue
            overlap = len(tokens & rep_tokens)
            # Match if at least 2 meaningful words overlap (e.g. player's first + last name)
            # and Jaccard similarity is reasonable
            jaccard = overlap / len(tokens | rep_tokens)
            if overlap >= 2 or jaccard >= 0.45:
                cluster.append(item)
                placed = True
                break
        if not placed:
            clusters.append([item])
    return clusters


# 4. Discord Webhook (Aggregated Embeds)
def send_discord_cluster(cluster: list[dict]) -> None:
    primary = cluster[0]
    unique_sources = sorted({i["source"] for i in cluster})
    is_multi = len(cluster) > 1
    has_tier1 = any(i["tier"] == 1 for i in cluster)

    if not DISCORD_WEBHOOK_URL:
        print(f"[{'MULTI' if is_multi else 'SINGLE'} | {', '.join(unique_sources)}] {primary['text']}")
        return

    if is_multi:
        lines = [f"• **[{i['source']}]({i['url']})**: {i['text'][:180]}" for i in cluster[:8]]
        description = "\n".join(lines)
        title = f"Aggregated MNUFC Rumor ({len(cluster)} updates)"
        color = 0x00A859 if has_tier1 else 0xF5A623  # Green if Tier 1 involved, amber for multi-source
    else:
        description = primary["text"][:400] + ("…" if len(primary["text"]) > 400 else "")
        title = f"MNUFC Rumor · {primary['source']}"
        color = 0x00A859 if has_tier1 else 0x2B90D9

    embed = {
        "title": title,
        "description": description[:4000],
        "url": primary["url"],
        "color": color,
        "footer": {"text": f"Sources: {', '.join(unique_sources)[:200]}"},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    payload = json.dumps({"embeds": [embed]}).encode("utf-8")
    req = urllib.request.Request(
        DISCORD_WEBHOOK_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "MNUFC-Rumor-Monitor/2.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15):
        pass

def cutoff_utc(days: int = MAX_AGE_DAYS) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


def parse_iso_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def extract_url_date(url: str) -> datetime | None:
    """Best-effort date check for URLs containing /YYYY/MM/DD/ or /YYYY/MM/."""
    m = re.search(r"/(20\d{2})/(\d{2})/(\d{2})(?:/|$)", url)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def is_fresh(published_at: datetime | None, days: int = MAX_AGE_DAYS) -> bool:
    """True if undated (for scraped links) or published within the last N days."""
    if published_at is None:
        return True
    return published_at >= cutoff_utc(days)


# 5. Pollers

# old simple fetch_text

# def fetch_text(url: str, headers: dict | None = None) -> str:
#    req_headers = {
#        "User-Agent": (
#            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
#            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
#        ),
#        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
#    }
#    if headers:
#        req_headers.update(headers)
#    req = urllib.request.Request(url, headers=req_headers)
#    with urllib.request.urlopen(req, timeout=20) as resp:
#        return resp.read().decode("utf-8", errors="ignore")
#


def fetch_via_scraperapi(target_url: str, render_js: bool = True) -> str:
    """Fallback fetch using ScraperAPI when urllib is blocked or hits JS/Cloudflare."""
    if not SCRAPERAPI_KEY:
        raise RuntimeError("SCRAPERAPI_KEY not set; skipping fallback.")

    # Note: ScraperAPI recommends listing parameters before 'url'
    params = {"api_key": SCRAPERAPI_KEY}
    if render_js:
        params["render"] = "true"
    params["url"] = target_url

    api_url = f"https://api.scraperapi.com?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(api_url, headers={"User-Agent": "MNUFC-Rumor-Monitor/2.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def looks_blocked(html_text: str) -> bool:
    """Detect Cloudflare/JS challenge pages returned with HTTP 200."""
    sample = html_text[:4000].lower()
    return any(marker in sample for marker in CHALLENGE_MARKERS)


def fetch_text(url: str, headers: dict | None = None, allow_fallback: bool = True) -> str:
    req_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    }
    if headers:
        req_headers.update(headers)

    req = urllib.request.Request(url, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read().decode("utf-8", errors="ignore")
            if allow_fallback and SCRAPERAPI_KEY and looks_blocked(body):
                print(f"[INFO] JS/Cloudflare challenge on {url}; retrying via ScraperAPI...")
                return fetch_via_scraperapi(url, render_js=SCRAPERAPI_RENDER_JS)
            return body
    except urllib.error.HTTPError as exc:
        if allow_fallback and SCRAPERAPI_KEY and exc.code in BLOCKED_STATUS_CODES:
            print(f"[INFO] HTTP {exc.code} on {url}; retrying via ScraperAPI...")
            return fetch_via_scraperapi(url, render_js=SCRAPERAPI_RENDER_JS)
        raise
    except urllib.error.URLError:
        if allow_fallback and SCRAPERAPI_KEY:
            print(f"[INFO] Connection error on {url}; retrying via ScraperAPI...")
            return fetch_via_scraperapi(url, render_js=SCRAPERAPI_RENDER_JS)
        raise


def poll_sites(seen: set[str]) -> list[dict]:
    found: list[dict] = []
    for site_url in TRANSFER_SITES:
        domain = urllib.parse.urlparse(site_url).netloc.replace("www.", "")
        is_dedicated = any(d in site_url for d in MNUFC_DEDICATED_DOMAINS)
        tier = 1 if "mnufc.com" in domain else 2

        try:
            page_html = fetch_text(site_url)
            parser = LinkExtractor(site_url)
            parser.feed(page_html)

            for text, href in parser.links:
                # Require MNUFC mention on general sites; require transfer keyword everywhere
                if not is_dedicated and not TEAM_RE.search(text):
                    continue
                if not TRANSFER_RE.search(text):
                    continue

                # NEW: Skip links whose URL date is older than 7 days
                url_dt = extract_url_date(href)
                if not is_fresh(url_dt):
                    continue

                key = make_key(domain, text, href)

                key = make_key(domain, text, href)
                if key not in seen:
                    seen.add(key)
                    found.append({
                        "source": domain,
                        "text": text,
                        "url": href,
                        "tier": tier,
                    })
        except Exception as exc:
            print(f"[WARN] Site {domain} failed: {exc}")
    return found


def poll_twitter(seen: set[str]) -> list[dict]:
    if not X_BEARER_TOKEN:
        return []

    found: list[dict] = []
    headers = {"Authorization": f"Bearer {X_BEARER_TOKEN}"}

    # 1. General MNUFC transfer search
    queries = [(X_SEARCH_QUERY, "X / Twitter", 2)]

    # 2. Specific Twitter accounts you add to X_ACCOUNTS
    for handle in X_ACCOUNTS:
        clean = handle.lstrip("@")
        queries.append((
            f"from:{clean} (MNUFC OR \"Minnesota United\" OR Loons OR transfer OR loan OR signing) -is:retweet",
            f"X @{clean}",
            1,
        ))
        
    start_time_iso = cutoff_utc().strftime("%Y-%m-%dT%H:%M:%SZ")
    
    for query, source_label, tier in queries:
        params = urllib.parse.urlencode({
            "query": query,
            "start_time": start_time_iso,
            "max_results": 20,
            "tweet.fields": "created_at,author_id",
        })
        url = f"https://api.twitter.com/2/tweets/search/recent?{params}"
        try:
            data = json.loads(fetch_text(url, headers=headers))
            for tweet in data.get("data", []):
                created_dt = parse_iso_timestamp(tweet.get("created_at"))
                if not is_fresh(created_dt):
                    continue
                tweet_id = tweet.get("id", "")
                text = (tweet.get("text") or "").strip()
                if not text:
                    continue
                tweet_url = f"https://x.com/i/web/status/{tweet_id}"
                key = make_key(source_label, text, tweet_url)
                if key not in seen:
                    seen.add(key)
                    found.append({
                        "source": source_label,
                        "text": text,
                        "url": tweet_url,
                        "tier": tier,
                    })
        except Exception as exc:
            print(f"[WARN] {source_label} failed: {exc}")

    return found


def run_once() -> None:
    seen = load_seen()
    new_items = []
    new_items.extend(poll_sites(seen))
    new_items.extend(poll_twitter(seen))

    for cluster in cluster_items(new_items):
        try:
            send_discord_cluster(cluster)
        except Exception as exc:
            print(f"[WARN] Discord webhook failed: {exc}")

    save_seen(seen)


if __name__ == "__main__":
    run_once()
