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

# Dolny limit bezpieczeństwa (odsiewa akcesoria i błędne ceny)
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
    "ryzen",
    "intel core",
    "fractal gaming",
]

AVAILABLE_HINTS = [
    "do koszyka",
    "dodaj do koszyka",
    "kup teraz",
    "dostępny",
    "w magazynie",
    "duża ilość",
    "średnia ilość",
    "mała ilość",
]
UNAVAILABLE_HINTS = [
    "niedostępny",
    "niedostępna",
    "brak towaru",
    "wyprzedany",
    "chwilowo brak",
    "produkt wycofany",
    "powiadom o dostępności",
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


def extract_price_pln(text, require_currency=True):
    """Wyciąga najniższą sensowną cenę z tekstu (obsługuje też '4 499, 00 zł')."""
    if not text:
        return None
    if require_currency:
        pattern = r"(?<!\d)((?:\d{1,2}[\s\xa0]\d{3}|\d{4,5})(?:\s*[.,]\s*\d{2})?)\s*(?:zł|pln)"
    else:
        pattern = r"(?<!\d)((?:\d{1,2}[\s\xa0]\d{3}|\d{4,5})\s*[.,]\s*\d{2})(?!\d)"

    matches = re.findall(pattern, text, flags=re.IGNORECASE)
    prices = []
    for m in matches:
        cleaned = re.sub(r"[\s\xa0]+", "", m).replace(",", ".")
        try:
            val = float(cleaned)
            if 500.0 <= val <= 20000.0:
                prices.append(val)
        except ValueError:
            continue
    return min(prices) if prices else None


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


def scrape_generic_store(source, url, base_url, href_filter=None, allow_no_currency=False):
    html = fetch_html(url)
    if not html:
        return []

    soup = BeautifulSoup(html, "html.parser")
    offers = []
    seen_urls = set()
    matched_links = 0

    for a in soup.select("a[href]"):
        raw_text = a.get_text(" ", strip=True)
        raw_title = (a.get("title") or "").strip()
        title = raw_text if "9070" in raw_text.lower() else raw_title

        if "9070" not in title.lower():
            continue

        href = urljoin(base_url, a.get("href", ""))
        if href_filter and href_filter not in href:
            continue
        if href in seen_urls:
            continue

        matched_links += 1
        price = None
        is_unavailable = False

        container = a.parent
        for _ in range(8):
            if not container or container.name in ("body", "html", "table", "tbody", "main"):
                break

            product_links_in_box = {
                urljoin(base_url, x.get("href", ""))
                for x in container.select("a[href]")
                if (not href_filter or href_filter in urljoin(base_url, x.get("href", "")))
                and (
                    "9070" in x.get_text(" ", strip=True).lower()
                    or "9070" in (x.get("title") or "").lower()
                )
            }
            if len(product_links_in_box) > 1:
                break

            block_text = container.get_text(" ", strip=True)
            if len(block_text) > 4000:
                break

            found_price = extract_price_pln(block_text, require_currency=True)
            if found_price is None and allow_no_currency:
                found_price = extract_price_pln(block_text, require_currency=False)

            if found_price is not None:
                price = found_price
                lower_block = block_text.lower()
                has_buy_btn = any(h in lower_block for h in AVAILABLE_HINTS)
                has_unavail = any(u in lower_block for u in UNAVAILABLE_HINTS)
                is_unavailable = has_unavail and not has_buy_btn
                break

            container = container.parent

        if price and not is_unavailable:
            seen_urls.add(href)
            offers.append({"source": source, "title": title, "price": price, "url": href})

    print(f" -> {source}: znaleziono {len(offers)} dostępnych ofert (pasujących linków z '9070': {matched_links})")
    if not offers:
        t = soup.title.get_text(" ", strip=True) if soup.title else "brak"
        print(f" -> {source} (<title>): {t[:90]}")
    return offers


# --- SPRAWDZONE SKLEPY ---

def scrape_morele():
    return scrape_generic_store(
        source="Morele",
        url="https://www.morele.net/wyszukiwarka/?q=rx+9070",
        base_url="https://www.morele.net/",
        href_filter="karta-graficzna",
    )


def scrape_proline():
    url = "https://proline.pl/?qp=9070"
    html = fetch_html(url)
    if not html:
        return []

    soup = BeautifulSoup(html, "html.parser")
    offers = []
    seen_urls = set()

    products = []
    for a in soup.select('a[href*="-p"]'):
        raw_href = a.get("href", "")
        txt = a.get_text(" ", strip=True)
        ttl = (a.get("title") or "").strip()
        name = txt if "9070" in txt.lower() else ttl
        if "9070" not in name.lower():
            continue
        full_url = urljoin("https://proline.pl/", raw_href)
        if full_url in seen_urls:
            continue
        seen_urls.add(full_url)
        products.append((raw_href, full_url, name))

    for i, (raw_href, full_url, title) in enumerate(products):
        pos = html.find(raw_href)
        if pos == -1:
            continue

        end_pos = pos + 3000
        if i + 1 < len(products):
            next_pos = html.find(products[i + 1][0], pos + len(raw_href))
            if next_pos != -1 and next_pos < end_pos:
                end_pos = next_pos

        chunk_text = BeautifulSoup(html[pos:end_pos], "html.parser").get_text(" ", strip=True)
        price = extract_price_pln(chunk_text, require_currency=True)
        if price is None:
            price = extract_price_pln(chunk_text, require_currency=False)

        lower_chunk = chunk_text.lower()
        has_buy_btn = any(h in lower_chunk for h in AVAILABLE_HINTS)
        has_unavail = any(u in lower_chunk for u in UNAVAILABLE_HINTS)
        is_unavailable = has_unavail and not has_buy_btn

        if price and not is_unavailable:
            offers.append({"source": "Proline", "title": title, "price": price, "url": full_url})

    print(f" -> Proline: znaleziono {len(offers)} dostępnych ofert (wykrytych kart: {len(products)})")
    return offers


def scrape_krsystem():
    base_url = "https://www.krsystem.pl/"
    search_url = "https://www.krsystem.pl/index.php?szukaj=9070&kat=0&go=szukanie"

    try:
        session = requests.Session(impersonate="chrome")
        headers = {"Accept-Language": "pl-PL,pl;q=0.9"}
        session.get(base_url, timeout=15, headers=headers)
        resp = session.get(
            search_url,
            timeout=20,
            headers={**headers, "Referer": base_url},
        )
        print(f"[HTTP {resp.status_code}] {search_url}")
        if resp.status_code != 200:
            return []
        html = resp.text
    except Exception as e:
        print(f"[BŁĄD POŁĄCZENIA] {search_url}: {e}")
        return []

    soup = BeautifulSoup(html, "html.parser")
    offers = []
    seen_urls = set()
    matched_links = 0

    for a in soup.select('a[href*="-item-"]'):
        raw_text = a.get_text(" ", strip=True)
        raw_title = (a.get("title") or "").strip()
        img = a.find("img")
        raw_alt = (img.get("alt") or "").strip() if img else ""

        title = next((t for t in (raw_text, raw_title, raw_alt) if "9070" in t.lower()), "")
        if not title:
            continue

        href = urljoin(base_url, a.get("href", ""))
        if href in seen_urls:
            continue

        matched_links += 1
        price = None
        is_unavailable = False

        container = a.parent
        for _ in range(8):
            if not container or container.name in ("body", "html", "table", "tbody", "main"):
                break

            product_links_in_box = {
                urljoin(base_url, x.get("href", ""))
                for x in container.select('a[href*="-item-"]')
            }
            if len(product_links_in_box) > 1:
                break

            block_text = container.get_text(" ", strip=True)
            if len(block_text) > 4000:
                break

            found_price = extract_price_pln(block_text, require_currency=True)
            if found_price is not None:
                price = found_price
                lower_block = block_text.lower()
                has_buy_btn = any(h in lower_block for h in AVAILABLE_HINTS)
                has_unavail = any(u in lower_block for u in UNAVAILABLE_HINTS)
                is_unavailable = has_unavail and not has_buy_btn
                break

            container = container.parent

        if price and not is_unavailable:
            seen_urls.add(href)
            offers.append({"source": "KR System", "title": title, "price": price, "url": href})

    print(f" -> KR System: znaleziono {len(offers)} dostępnych ofert (pasujących linków z '9070': {matched_links})")
    if not offers:
        body_text = soup.body.get_text(" ", strip=True) if soup.body else ""
        count_9070 = body_text.lower().count("9070")
        print(f" -> KR System (diagnostyka): wystąpień '9070' w tekście strony = {count_9070}")
    return offers


def scrape_sferis():
    return scrape_generic_store(
        source="Sferis",
        url="https://www.sferis.pl/karty-graficzne-2889?f=a806:13392",
        base_url="https://www.sferis.pl/",
        href_filter="-i",
    )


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
        price = extract_price_pln(title, require_currency=True)
        offers.append({"source": "Pepper", "title": title, "price": price, "url": link})

    print(f" -> Pepper RSS: sprawdzono {len(offers)} wpisów")
    return offers


# --- NOWE SKLEPY DO TESTU ---

def scrape_proshop():
    return scrape_generic_store(
        source="Proshop",
        url="https://www.proshop.pl/?s=rx+9070",
        base_url="https://www.proshop.pl/",
        href_filter="/Karta-graficzna/",
    )


def scrape_apollo():
    return scrape_generic_store(
        source="Apollo",
        url="https://www.apollo.pl/komputery-serwery/podzespoly/karty-graficzne/?q=9070",
        base_url="https://www.apollo.pl/",
        href_filter="/produkt/",
    )


def scrape_techlord():
    return scrape_generic_store(
        source="TechLord",
        url="https://techlord.pl/wyniki-wyszukiwania.html/szukaj=9070",
        base_url="https://techlord.pl/",
        href_filter="-p-",
    )


def scrape_bitcomputer():
    return scrape_generic_store(
        source="Bit Computer",
        url="https://bitcomputer.pl/pl/searchquery/9070/1/phot/5",
        base_url="https://bitcomputer.pl/",
        href_filter="/pl/p/",
    )


def scrape_pcprojekt():
    return scrape_generic_store(
        source="PCProjekt",
        url="https://www.pcprojekt.pl/130-karty-graficzne?n=200",
        base_url="https://www.pcprojekt.pl/",
        href_filter="/karty-graficzne/",
    )


def scrape_vobis():
    return scrape_generic_store(
        source="Vobis",
        url="https://vobis.pl/catalogsearch/result/?q=rx+9070",
        base_url="https://vobis.pl/",
        href_filter=".html",
    )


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

    scrapers = (
        scrape_morele,
        scrape_proline,
        scrape_krsystem,
        scrape_sferis,
        scrape_pepper,
        scrape_proshop,
        scrape_apollo,
        scrape_techlord,
        scrape_bitcomputer,
        scrape_pcprojekt,
        scrape_vobis,
    )

    for scraper in scrapers:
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
