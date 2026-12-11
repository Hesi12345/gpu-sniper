import json
import os
import feedparser
import requests

RSS_URL = "https://www.pepper.pl/rss/wszystkie"
SEEN_FILE = "seen.json"
WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]

# Frazy, których szukamy w tytule (wielkość liter bez znaczenia)
KEYWORDS = ["9070", "rx 9070", "9070 gre", "9070 xt"]

# Opcjonalne słowa wykluczające (np. żeby odfiltrować gotowe zestawy PC)
EXCLUDE = ["zestaw komputerowy", "laptop"]


def load_seen():
    if not os.path.exists(SEEN_FILE):
        return []
    with open(SEEN_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_seen(seen_list):
    # Trzymamy tylko ostatnie 500 linków, żeby plik nie rósł w nieskończoność
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(seen_list[-500:], f, indent=2)


def send_discord_alert(title, link):
    payload = {
        "content": "@here Nowa okazja na GPU!",
        "embeds": [
            {
                "title": title,
                "url": link,
                "color": 15158332,  # czerwony (AMD)
            }
        ],
    }
    resp = requests.post(WEBHOOK_URL, json=payload, timeout=10)
    resp.raise_for_status()


def main():
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }
    response = requests.get(RSS_URL, headers=headers, timeout=15)
    response.raise_for_status()

    feed = feedparser.parse(response.text)
    seen = load_seen()
    seen_set = set(seen)
    new_hits = 0

    for entry in feed.entries:
        title = entry.get("title", "")
        link = entry.get("link", "")
        title_lower = title.lower()

        if not link or link in seen_set:
            continue

        matches_keyword = any(kw in title_lower for kw in KEYWORDS)
        is_excluded = any(ex in title_lower for ex in EXCLUDE)

        if matches_keyword and not is_excluded:
            send_discord_alert(title, link)
            seen.append(link)
            seen_set.add(link)
            new_hits += 1

    if new_hits > 0 or not os.path.exists(SEEN_FILE):
        save_seen(seen)

    print(f"Sprawdzono {len(feed.entries)} ofert. Wysłano nowych alertów: {new_hits}")


if __name__ == "__main__":
    main()
