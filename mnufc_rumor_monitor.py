import hashlib
import json
import os
import re
import time
import urllib.request
import xml.etree.ElementTree as ET

FEEDS = [
    "https://www.mnufc.com/news/topics/transfer-news/",  # swap for RSS if exposed
    "https://www.transferfeed.com/clubs/minnesota-united/",
    "https://www.transfermarkt.us/",
    "https://www.fotmob.com/transfers/",
    "https://www.skysports.com/football/transfer-news/",
    "https://www.espn.com/soccer/transfers-news-and-features/",
    "https://www.sofascore.com/news?category=transfers/",
    "https://www.marca.com/en/football/transfer-market.html/",
    "https://www.teamtalk.com/".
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
KEYWORDS = re.compile(
    r"\b(transfer|rumor|rumour|loan|sign|signed|option|bid|fee|medical|out of contract|free agent|mnufc|loons|minnesota united|interest|discussion to sign)\b",
    re.I,
)
STATE_FILE = "seen_rumors.json"
# WEBHOOK_URL = os.environ.get("ALERT_WEBHOOK_URL", "")
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/1584277162134085664/wGPAtBLyIawuNSlKor-j0GA9904VIENFmPOOtRDke9ZdLzk5nqqsKx_AchgQMyXUnLwN")


def load_seen() -> set[str]:
    if not os.path.exists(STATE_FILE):
        return set()
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        return set(json.load(f))


def save_seen(seen: set[str]) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(seen), f)


def send_alert(title: str, url: str) -> None:
    if not DISCORD_WEBHOOK_URL:
        print(f"[ALERT] {title} -> {url}")
        return
    payload = json.dumps({"content": f"**MNUFC Rumor:** {title}\n{url}"}).encode("utf-8")
    req = urllib.request.Request(
        DISCORD_WEBHOOK_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15):
        pass


def parse_rss_items(xml_bytes: bytes) -> list[tuple[str, str]]:
    root = ET.fromstring(xml_bytes)
    items = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        if title:
            items.append((title, link))
    return items


def run_once() -> None:
    seen = load_seen()
    for url in FEEDS:
        if not url.endswith((".xml", ".rss")):
            continue
        try:
            with urllib.request.urlopen(url, timeout=15) as resp:
                for title, link in parse_rss_items(resp.read()):
                    if not KEYWORDS.search(title):
                        continue
                    key = hashlib.sha256(f"{title}|{link}".encode("utf-8")).hexdigest()
                    if key not in seen:
                        send_alert(title, link)
                        seen.add(key)
        except Exception as exc:
            print(f"[WARN] Failed {url}: {exc}")
    save_seen(seen)


if __name__ == "__main__":
    run_once()
    time.sleep(0)
