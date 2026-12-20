import hashlib
import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

# 1. Configuration
STATE_FILE = "seen_rumors.json"
DISCORD_WEBHOOK_URL = os.environ.get("https://discord.com/api/webhooks/1584277162134085664/wGPAtBLyIawuNSlKor-j0GA9904VIENFmPOOtRDke9ZdLzk5nqqsKx_AchgQMyXUnLwN", "")
# X_BEARER_TOKEN = os.environ.get("X_BEARER_TOKEN", "")  # Optional: X API v2

# RSS feeds (add any .xml/.rss feeds you track)
RSS_FEEDS = [
    # ("Label", "https://example.com/feed.xml", 1),
]

# Bluesky handles to monitor directly (Tier 1 = beat reporters/official)
BLUESKY_ACCOUNTS = [
    ("andygreder.bsky.social", 1),
    # ("jonmarthaler.bsky.social", 1),
]

# Bluesky & X keyword search queries (Tier 2 = community/broad chatter)
BLUESKY_SEARCH_QUERIES = [
    "MNUFC transfer",
    "Minnesota United loan",
    "Minnesota United signing",
]
X_SEARCH_QUERY = '(MNUFC OR "Minnesota United") (transfer OR loan OR sign OR signed OR bid OR fee OR medical OR "free agent") -is:retweet'

KEYWORDS = re.compile(
    r"\b(transfer|rumor|rumour|loan|sign|signed|signing|option|bid|fee|medical|out of contract|free agent|dp|tam|gam|mnufc|loons)\b",
    re.I,
)

TIER_COLORS = {
    1: 0x00A859,  # Green: beat reporters / official
    2: 0x2B90D9,  # Blue: keyword / aggregator hits
}


# 2. State helpers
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


# 3. Discord webhook
def send_discord_alert(source: str, text: str, url: str, tier: int = 2) -> None:
    if not DISCORD_WEBHOOK_URL:
        print(f"[Tier {tier} | {source}] {text}\n  {url}")
        return

    embed = {
        "title": f"MNUFC Rumor · {source}",
        "description": text[:400] + ("…" if len(text) > 400 else ""),
        "url": url,
        "color": TIER_COLORS.get(tier, 0x2B90D9),
        "footer": {"text": f"Tier {tier} signal"},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    payload = json.dumps({"embeds": [embed]}).encode("utf-8")
    req = urllib.request.Request(
        DISCORD_WEBHOOK_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "MNUFC-Rumor-Monitor/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15):
        pass


# 4. Pollers
def fetch_json(url: str, headers: dict | None = None) -> dict:
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "MNUFC-Rumor-Monitor/1.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def bsky_post_url(handle: str, uri: str) -> str:
    # at://did:plc:.../app.bsky.feed.post/rkey -> https://bsky.app/profile/handle/post/rkey
    rkey = uri.rsplit("/", 1)[-1]
    return f"https://bsky.app/profile/{handle}/post/{rkey}"


def poll_rss(seen: set[str]) -> None:
    for label, feed_url, tier in RSS_FEEDS:
        try:
            req = urllib.request.Request(feed_url, headers={"User-Agent": "MNUFC-Rumor-Monitor/1.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                root = ET.fromstring(resp.read())
            for item in root.findall(".//item"):
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                if not title or not KEYWORDS.search(title):
                    continue
                key = make_key(label, title, link)
                if key not in seen:
                    send_discord_alert(label, title, link, tier=tier)
                    seen.add(key)
        except Exception as exc:
            print(f"[WARN] RSS {label} failed: {exc}")


def poll_bluesky_accounts(seen: set[str]) -> None:
    for handle, tier in BLUESKY_ACCOUNTS:
        params = urllib.parse.urlencode({"actor": handle, "limit": 15})
        url = f"https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed?{params}"
        try:
            data = fetch_json(url)
            for entry in data.get("feed", []):
                post = entry.get("post", {})
                record = post.get("record", {})
                text = (record.get("text") or "").strip()
                if not text or not KEYWORDS.search(text):
                    continue
                post_url = bsky_post_url(handle, post.get("uri", ""))
                key = make_key(f"bsky:{handle}", text, post_url)
                if key not in seen:
                    send_discord_alert(f"Bluesky @{handle}", text, post_url, tier=tier)
                    seen.add(key)
        except Exception as exc:
            print(f"[WARN] Bluesky @{handle} failed: {exc}")


def poll_bluesky_search(seen: set[str]) -> None:
    for query in BLUESKY_SEARCH_QUERIES:
        params = urllib.parse.urlencode({"q": query, "limit": 15, "sort": "latest"})
        url = f"https://public.api.bsky.app/xrpc/app.bsky.feed.searchPosts?{params}"
        try:
            data = fetch_json(url)
            for post in data.get("posts", []):
                author = post.get("author", {}).get("handle", "unknown")
                text = (post.get("record", {}).get("text") or "").strip()
                if not text:
                    continue
                post_url = bsky_post_url(author, post.get("uri", ""))
                key = make_key("bsky:search", text, post_url)
                if key not in seen:
                    send_discord_alert(f"Bluesky Search (@{author})", text, post_url, tier=2)
                    seen.add(key)
        except Exception as exc:
            print(f"[WARN] Bluesky search '{query}' failed: {exc}")


def poll_twitter(seen: set[str]) -> None:
    if not X_BEARER_TOKEN:
        return
    params = urllib.parse.urlencode({
        "query": X_SEARCH_QUERY,
        "max_results": 20,
        "tweet.fields": "created_at,author_id",
    })
    url = f"https://api.twitter.com/2/tweets/search/recent?{params}"
    try:
        data = fetch_json(url, headers={"Authorization": f"Bearer {X_BEARER_TOKEN}"})
        for tweet in data.get("data", []):
            tweet_id = tweet.get("id", "")
            text = (tweet.get("text") or "").strip()
            tweet_url = f"https://x.com/i/web/status/{tweet_id}"
            key = make_key("x:search", text, tweet_url)
            if key not in seen:
                send_discord_alert("X / Twitter", text, tweet_url, tier=2)
                seen.add(key)
    except Exception as exc:
        print(f"[WARN] X/Twitter search failed: {exc}")


def run_once() -> None:
    seen = load_seen()
    poll_rss(seen)
    poll_bluesky_accounts(seen)
    poll_bluesky_search(seen)
    poll_twitter(seen)
    save_seen(seen)


if __name__ == "__main__":
    run_once()