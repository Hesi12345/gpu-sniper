import json
import os
import re
from urllib.parse import urljoin

import feedparser
from bs4 import BeautifulSoup
from curl_cffi import requests

WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]
SEEN_FILE = "seen.json"

# Twoje progi cenowe (w PLN)
MAX_PRICE_9070_GRE = 3000.0
MAX_PRICE_9070 = 3600.0

# Dolny limit bezpieczeństwa (odsiewa kable, podpórki, bloki wodne)
MIN_PRICE = 1500.0

# Ponowny alert dla tego samego linku, jeśli cena spadnie o co najmniej tyle zł
PRICE_DROP_STEP = 50.0

EXCLUDE = [
    "zestaw komputerowy",
    "komputer ",
    "laptop",
    "blok wodny",
    "waterblock",
    "uchwyt",
    "podpórka",
    "kabel",
]


def load_seen():
    if not os.path.exists(SEEN_FILE):
        return {}
    with open(SEEN_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return {url: 0.0 for url in data}
    return data


def save_seen(seen_dict):
    items = list(seen_dict.items())[-500:]
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(dict(items), f, indent=2, ensure_ascii=False)


def parse_price(text):
    """Wyciąga cenę z tekstu typu '3 499,00 zł' lub '2999.5'."""
    if not text:
        return None
    cleaned = str(text).replace("\xa0", " ").replace(" ", "")
    match = re.search(r"(\d{3,5})(?:[.,](\d{1,2}))?", cleaned)
    if not match:
        return None
    zl = match.group(1)
    gr = match.group(2) or "00"
    return float(f"{zl}.{gr}")


def get_limit_for_title(title):
    t = title.lower()
    if "9070" not in t:
        return None, None
    if any(ex in t for ex in EXCLUDE):
        return None, None
    if "gre" in t or "12gb" in t or "12 gb" in t:
        return "RX 9070 GRE", MAX_PRICE_9070_GRE
    if "xt" in t:
        return "RX 9070 XT", MAX_PRICE_9070
    return "RX 9070", MAX_PRICE_9070


def fetch_html(url):
    try:
        resp = requests.get(
            url,
            impersonate="chrome",
            timeout=20,
            headers={"Accept-Language": "pl-PL,pl;q=0.9"},
        )
        print(f"[HTTP {resp.status_code}] {url}")
        if resp.status_code != 200:
            return None
        return resp.text
    except Exception as e:
        print(f"[BŁĄD POŁĄCZENIA] {url}: {e}")
        return None


def log_page_title(soup, source):
    title_tag = soup.title.get_text(" ", strip=True) if soup.title else "brak"
    print(f" -> {source} (diagnostyka <title>): {title_tag[:100]}")


def extract_jsonld_offers(soup, source, base_url):
    """Bezpiecznie wyciąga oferty z bloków application/ld+json."""
    offers = []
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            raw = json.loads(script.string or "")
        except Exception:
            continue

        blocks = raw if isinstance(raw, list) else [raw]
        for data in blocks:
            if not isinstance(data, dict):
                continue
            items = data.get("itemListElement", [])
            if not isinstance(items, list):
                continue

            for entry in items:
                if not isinstance(entry, dict):
                    continue
                item_field = entry.get("item")
                prod = item_field if isinstance(item_field, dict) else entry

                title = prod.get("name", "") if isinstance(prod, dict) else ""
                href = prod.get("url", "") if isinstance(prod, dict) else ""
                if not href and isinstance(item_field, str):
                    href = item_field

                offer_obj = prod.get("offers") if isinstance(prod, dict) else None
                if isinstance(offer_obj, list) and offer_obj:
                    offer_obj = offer_obj[0]

                raw_price = None
                if isinstance(offer_obj, dict):
                    raw_price = offer_obj.get("lowPrice") or offer_obj.get("price")

                price = parse_price(raw_price)
                if title and href and price:
                    offers.append({
                        "source": source,
                        "title": title,
                        "price": price,
                        "url": urljoin(base_url, href),
                    })
    return offers


def scrape_ceneo():
    url = "https://www.ceneo.pl/Karty_graficzne/Seria:Radeon_RX_9xxx;0112-0.htm"
    html = fetch_html(url)
    if not html:
        return []

    soup = BeautifulSoup(html, "html.parser")
    offers = extract_jsonld_offers(soup, "Ceneo", "https://www.ceneo.pl")

    if not offers:
        for row in soup.select(".cat-prod-row, [data-pid]"):
            link_el = row.select_one(
                "a.cat-prod-row__name, strong.cat-prod-row__name a, a.go-to-product, a[href*='/']"
            )
            price_el = row.select_one(".price-format, .price, [data-price]")
            if not link_el:
                continue

            title = link_el.get_text(" ", strip=True)
            if "9070" not in title.lower():
                continue

            href = urljoin("https://www.ceneo.pl", link_el.get("href", ""))
            price_text = (
                price_el.get("data-price") or price_el.get_text(" ", strip=True)
                if price_el
                else row.get_text(" ", strip=True)
            )
            price = parse_price(price_text)
            if title and price:
                offers.append({"source": "Ceneo", "title": title, "price": price, "url": href})

    print(f" -> Ceneo: znaleziono {len(offers)} ofert")
    if not offers:
        log_page_title(soup, "Ceneo")
    return offers


def scrape_geizhals():
    url = "https://geizhals.eu/?fs=RX+9070&hloc=pl&sort=p"
    html = fetch_html(url)
    if not html:
        return []

    soup = BeautifulSoup(html, "html.parser")
    offers = []

    for row in soup.select(".listview__item, .productlist__product"):
        link_el = row.select_one(".listview__name-link, a.productlist__link")
        price_el = row.select_one(".listview__price-link, .gh_price")
        if not link_el or not price_el:
            continue

        title = link_el.get_text(" ", strip=True)
        href = urljoin("https://geizhals.eu/", link_el.get("href", ""))
        price = parse_price(price_el.get_text(" ", strip=True))
        if title and price:
            offers.append({"source": "Geizhals PL", "title": title, "price": price, "url": href})

    print(f" -> Geizhals PL: znaleziono {len(offers)} ofert")
    if not offers:
        log_page_title(soup, "Geizhals PL")
    return offers


def scrape_skapiec():
    url = "https://www.skapiec.pl/szukaj/14/rx+9070?sort=price_asc"
    html = fetch_html(url)
    if not html:
        return []

    soup = BeautifulSoup(html, "html.parser")
    offers = extract_jsonld_offers(soup, "Skąpiec", "https://www.skapiec.pl")

    if not offers:
        seen_hrefs = set()
        for a in soup.select('a[href*="/site/cat/14/comp/"]'):
            text = a.get_text(" ", strip=True)
            href = urljoin("https://www.skapiec.pl", a.get("href", ""))
            if "9070" not in text.lower() or href in seen_hrefs:
                continue
            parent = a.find_parent(["article", "section", "li", "div"])
            # Szukamy ceny w karcie produktu (często 2 poziomy wyżej)
            price = None
            for _ in range(3):
                if not parent:
                    break
                parent_text = parent.get_text(" ", strip=True)
                if "zł" in parent_text.lower():
                    price = parse_price(parent_text)
                    break
                parent = parent.parent
            if price:
                seen_hrefs.add(href)
                offers.append({"source": "Skąpiec", "title": text, "price": price, "url": href})

    print(f" -> Skąpiec: znaleziono {len(offers)} ofert")
    if not offers:
        log_page_title(soup, "Skąpiec")
    return offers


def scrape_pepper():
    url = "https://www.pepper.pl/rss/wszystkie"
    xml = fetch_html(url)
    if not xml:
        return []

    feed = feedparser.parse(xml)
    offers = []
    for entry in feed.entries:
        title = entry.get("title", "")
        link = entry.get("link", "")
        if not title or not link:
            continue
        price = parse_price(title)
        offers.append({"source": "Pepper", "title": title, "price": price, "url": link})

    print(f" -> Pepper RSS: sprawdzono {len(offers)} wpisów")
    return offers


def send_discord_alert(source, model_label, title, price, url):
    price_text = f"{price:.2f} zł" if price else "Sprawdź w linku"
    payload = {
        "content": f"@here **{model_label}** za **{price_text}** ({source})!",
        "embeds": [
            {
                "title": title[:250],
                "url": url,
                "color": 15158332,
                "fields": [
                    {"name": "Źródło", "value": source, "inline": True},
                    {"name": "Cena", "value": price_text, "inline": True},
                ],
            }
        ],
    }
    resp = requests.post(WEBHOOK_URL, json=payload, timeout=15)
    resp.raise_for_status()


def main():
    seen = load_seen()
    all_offers = []

    for scraper in (scrape_ceneo, scrape_geizhals, scrape_skapiec, scrape_pepper):
        try:
            all_offers.extend(scraper())
        except Exception as e:
            print(f"[BŁĄD PARSERA {scraper.__name__}]: {e}")

    lowest = {}
    alerts_sent = 0

    for offer in all_offers:
        model_label, max_price = get_limit_for_title(offer["title"])
        if not model_label:
            continue

        price = offer["price"]
        url = offer["url"]

        if price and price >= MIN_PRICE:
            if model_label not in lowest or price < lowest[model_label]:
                lowest[model_label] = price

        if offer["source"] == "Pepper" and price is None:
            if url not in seen:
                send_discord_alert(offer["source"], model_label, offer["title"], None, url)
                seen[url] = 0.0
                alerts_sent += 1
            continue

        if price is None or price < MIN_PRICE or price > max_price:
            continue

        prev_price = seen.get(url)
        should_alert = (prev_price is None) or (price <= prev_price - PRICE_DROP_STEP)

        if should_alert:
            send_discord_alert(offer["source"], model_label, offer["title"], price, url)
            seen[url] = price
            alerts_sent += 1

    save_seen(seen)
    print(f"Najniższe wykryte ceny w tym obiegu: {lowest}")
    print(f"Wysłano nowych alertów: {alerts_sent}")


if __name__ == "__main__":
    main()
