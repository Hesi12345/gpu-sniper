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
    # Zgodność ze starą wersją seen.json (która była listą)
    if isinstance(data, list):
        return {url: 0.0 for url in data}
    return data


def save_seen(seen_dict):
    # Ograniczamy rozmiar pliku do ostatnich 500 wpisów
    items = list(seen_dict.items())[-500:]
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(dict(items), f, indent=2, ensure_ascii=False)


def parse_price(text):
    """Wyciąga cenę z tekstu typu '3 499,00 zł' lub '2999 zł'."""
    if not text:
        return None
    cleaned = text.replace("\xa0", " ").replace(" ", "")
    match = re.search(r"(\d{3,5})(?:[.,](\d{2}))?", cleaned)
    if not match:
        return None
    zl = match.group(1)
    gr = match.group(2) or "00"
    return float(f"{zl}.{gr}")


def get_limit_for_title(title):
    """Zwraca (etykieta_modelu, max_cena) albo (None, None), jeśli to nie szukana karta."""
    t = title.lower()
    if "9070" not in t:
        return None, None
    if any(ex in t for ex in EXCLUDE):
        return None, None
    if "gre" in t:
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
        print(f"[BŁĄD] {url}: {e}")
        return None


def scrape_ceneo():
    url = "https://www.ceneo.pl/Karty_graficzne/Chipset:Radeon_RX_9070/Producent_chipsetu:AMD;0112-0.htm"
    html = fetch_html(url)
    if not html:
        return []

    soup = BeautifulSoup(html, "html.parser")
    offers = []

    for row in soup.select(".cat-prod-row, .js_category-list-item"):
        link_el = row.select_one("a.cat-prod-row__name, strong.cat-prod-row__name a, a.go-to-product")
        price_el = row.select_one(".price-format, .cat-prod-row__price .price")
        if not link_el or not price_el:
            continue

        title = link_el.get_text(" ", strip=True)
        href = urljoin("https://www.ceneo.pl", link_el.get("href", ""))
        price = parse_price(price_el.get_text(" ", strip=True))
        if title and price:
            offers.append({"source": "Ceneo", "title": title, "price": price, "url": href})

    print(f" -> Ceneo: znaleziono {len(offers)} ofert")
    return offers


def scrape_cenowarka():
    url = "https://cenowarka.pl/?fs=RX+9070&hloc=pl&sort=p"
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
        href = urljoin("https://cenowarka.pl/", link_el.get("href", ""))
        price = parse_price(price_el.get_text(" ", strip=True))
        if title and price:
            offers.append({"source": "Cenowarka", "title": title, "price": price, "url": href})

    print(f" -> Cenowarka: znaleziono {len(offers)} ofert")
    return offers


def scrape_skapiec():
    url = "https://www.skapiec.pl/szukaj/14/rx+9070?sort=price_asc"
    html = fetch_html(url)
    if not html:
        return []

    soup = BeautifulSoup(html, "html.parser")
    offers = []

    # Próba 1: dane strukturalne JSON-LD (najbardziej odporne na zmiany wyglądu)
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.string or "")
        except Exception:
            continue
        items = data.get("itemListElement", []) if isinstance(data, dict) else []
        for entry in items:
            prod = entry.get("item", entry) if isinstance(entry, dict) else {}
            title = prod.get("name", "")
            href = prod.get("url", "")
            offer_obj = prod.get("offers", {})
            raw_price = offer_obj.get("lowPrice") or offer_obj.get("price")
            price = parse_price(str(raw_price)) if raw_price else None
            if title and href and price:
                offers.append({"source": "Skąpiec", "title": title, "price": price, "url": href})

    # Próba 2: klasyczne linki do kart produktów w HTML
    if not offers:
        for a in soup.select('a[href*="/site/cat/14/comp/"]'):
            text = a.get_text(" ", strip=True)
            if "9070" not in text.lower():
                continue
            parent = a.find_parent(["article", "div", "li"])
            price = parse_price(parent.get_text(" ", strip=True)) if parent else None
            href = urljoin("https://www.skapiec.pl", a.get("href", ""))
            if price:
                offers.append({"source": "Skąpiec", "title": text, "price": price, "url": href})

    print(f" -> Skąpiec: znaleziono {len(offers)} ofert")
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
        # Na Pepperze cena bywa w tytule, ale czasem jej brakuje — wtedy price=None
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
    all_offers.extend(scrape_ceneo())
    all_offers.extend(scrape_cenowarka())
    all_offers.extend(scrape_skapiec())
    all_offers.extend(scrape_pepper())

    lowest = {}
    alerts_sent = 0

    for offer in all_offers:
        model_label, max_price = get_limit_for_title(offer["title"])
        if not model_label:
            continue

        price = offer["price"]
        url = offer["url"]

        # Logujemy najniższą widzianą cenę do podglądu w GitHub Actions
        if price and price >= MIN_PRICE:
            if model_label not in lowest or price < lowest[model_label]:
                lowest[model_label] = price

        # Dla Peppera (jeśli brak ceny w tytule) puszczamy alert, żeby nie przegapić kodu rabatowego
        if offer["source"] == "Pepper" and price is None:
            if url not in seen:
                send_discord_alert(offer["source"], model_label, offer["title"], None, url)
                seen[url] = 0.0
                alerts_sent += 1
            continue

        # Dla sklepów / porównywarek wymagamy ceny w widełkach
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
