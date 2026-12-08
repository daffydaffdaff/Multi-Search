#!/usr/bin/env python3
"""
Universeller Multi-Scraper für Vinted + Kleinanzeigen.

Liest config.json (wird von der Web-UI gepflegt), arbeitet alle aktiven Suchaufträge
parallel ab, filtert Treffer, vermeidet Duplikate (seen_ads.json), schreibt history.json
und schickt Benachrichtigungen per ntfy und/oder E-Mail.

Aufruf:  python scraper.py            (Normalbetrieb)
         python scraper.py --dry-run  (nichts senden, nichts speichern)

Umgebungsvariablen (GitHub Secrets):
  SMTP_HOST (Standard smtp.gmail.com), SMTP_PORT (Standard 465), SMTP_USER, SMTP_PASSWORD,
  MAIL_FROM (optional), NTFY_TOPIC / NOTIFY_EMAIL (optional, globale Fallbacks).
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import smtplib
import ssl
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote, unquote, urljoin

import requests
from bs4 import BeautifulSoup

import categories

ROOT = Path(__file__).resolve().parent
CONFIG_FILE = ROOT / "config.json"
SEEN_FILE = ROOT / "seen_ads.json"
HISTORY_FILE = ROOT / "history.json"

MAX_SEEN_PER_SEARCH = 3000
MAX_HISTORY = 300
MAX_WORKERS = 4
TIMEOUT = 25
KL_BASE = "https://www.kleinanzeigen.de"

EURO_DOMAINS = {
    "vinted.de", "vinted.fr", "vinted.at", "vinted.nl", "vinted.be", "vinted.es",
    "vinted.it", "vinted.lt", "vinted.lu", "vinted.pt", "vinted.fi", "vinted.ie",
}

DEFAULT_SETTINGS = {
    "ntfy_server": "https://ntfy.sh",
    "ntfy_topic": "",
    "email_to": "",
    "vinted_domains": ["vinted.de"],
    "max_alerts_per_run": 10,
}

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0",
]


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ----------------------------------------------------------------------------
# JSON-Helfer
# ----------------------------------------------------------------------------
def load_json(path: Path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except json.JSONDecodeError as e:
        log(f"WARNUNG: {path.name} ist kein gültiges JSON ({e}) – verwende Standardwert")
        return default


def save_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    tmp.replace(path)


# ----------------------------------------------------------------------------
# HTTP
# ----------------------------------------------------------------------------
def new_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": random.choice(USER_AGENTS),
        "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    })
    return s


def http_get(session: requests.Session, url: str, **kw) -> requests.Response:
    last = None
    for attempt in range(3):
        try:
            r = session.get(url, timeout=TIMEOUT, **kw)
            if r.status_code == 429 or r.status_code >= 500:
                last = f"HTTP {r.status_code}"
                time.sleep(3 * (attempt + 1))
                continue
            return r
        except requests.RequestException as e:
            last = e
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"GET fehlgeschlagen: {url} ({last})")


def polite_pause() -> None:
    time.sleep(random.uniform(0.8, 2.0))


# ----------------------------------------------------------------------------
# Parsing-Helfer
# ----------------------------------------------------------------------------
def parse_price(text: str | None) -> float | None:
    if not text:
        return None
    m = re.search(r"(\d[\d.]*)(?:,(\d{1,2}))?", text)
    if not m:
        return 0.0 if "verschenken" in text.casefold() else None
    whole = m.group(1).replace(".", "")
    return float(f"{whole}.{m.group(2) or 0}")


def to_float(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fmt_price(ad: dict) -> str:
    p = ad.get("price")
    if p is None:
        return "Preis k. A."
    cur = ad.get("currency") or "EUR"
    sym = "€" if cur == "EUR" else cur
    return f"{p:.0f} {sym}" if float(p).is_integer() else f"{p:.2f} {sym}"


# ----------------------------------------------------------------------------
# Kleinanzeigen
# ----------------------------------------------------------------------------
def kl_resolve_location(plz: str) -> str | None:
    """PLZ -> interne Kleinanzeigen-Orts-ID."""
    s = new_session()
    r = http_get(s, f"{KL_BASE}/s-ort-empfehlungen.json", params={"query": plz})
    if r.status_code != 200:
        return None
    try:
        data = r.json()
    except ValueError:
        return None
    for key in data:
        if key.startswith("_") and key[1:].isdigit() and key != "_0":
            return key[1:]
    return None


def kl_url(keyword: str, max_price, plz: str | None, loc_id: str | None, radius: int | None,
           with_price=True, cat: dict | None = None, ship=False) -> str:
    slug = quote("-".join(keyword.strip().lower().split()), safe="-")
    price = int(max_price) if (max_price and with_price) else None
    tail = "k0" + (f"c{cat['id']}" if cat else "") + (f"l{loc_id}r{int(radius or 50)}" if loc_id else "")
    if cat and ship and cat["id"] in categories.SHIP_ATTR:
        tail += f"+{categories.SHIP_ATTR[cat['id']]}.versand_s:ja"
    if cat:
        parts = [f"s-{cat['slug']}"] + ([plz] if loc_id else []) + ([f"preis::{price}"] if price else []) + [slug, tail]
    elif loc_id:
        parts = [f"s-{plz}"] + ([f"preis::{price}"] if price else []) + [slug, tail]
    elif price:
        parts = [f"s-preis::{price}", slug, tail]
    else:
        parts = [f"s-{slug}", tail]
    return f"{KL_BASE}/" + "/".join(parts)


SHIP_RE = re.compile(r"(^|\+\s*)versand(\s+möglich|\s+ab\b|\s*:|$)", re.I)


def detect_shipping(art, *skip) -> bool:
    """Versand nur erkennen, wenn ein KURZES Badge/Label es sagt – nicht irgendwo in Titel/Beschreibung."""
    skip = [x for x in skip if x is not None]
    for el in art.find_all(["span", "p", "div", "li"]):
        if any(el is x or any(p is x for p in el.parents) for x in skip):
            continue
        txt = el.get_text(" ", strip=True)
        if not txt or len(txt) > 45:
            continue
        t = txt.casefold()
        if "kein versand" in t or "nur abholung" in t or "versand nicht" in t:
            continue
        if "versand möglich" in t or SHIP_RE.search(t):
            return True
    return False


def ka_title(art, href: str) -> str:
    """Titel robust bestimmen: Überschrift > längster Link-Text > URL-Slug > Bild-Alt (nie nur Zahlen)."""
    cands = []
    h2 = art.select_one("h2")
    if h2:
        cands.append(h2.get_text(" ", strip=True))
    links = [a.get_text(" ", strip=True) for a in art.select("a[href*='/s-anzeige/']")]
    cands += sorted(links, key=len, reverse=True)
    m = re.search(r"/s-anzeige/([^/]+)/", href or "")
    if m:
        cands.append(unquote(m.group(1)).replace("-", " "))
    img = art.select_one("img")
    if img and img.get("alt"):
        cands.append(img["alt"].strip())
    for c in cands:
        if c and len(c) >= 3 and not c.replace(" ", "").isdigit():
            return c
    return ""


def text_of(node) -> str:
    return node.get_text(" ", strip=True) if node else ""


def parse_kleinanzeigen(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    rows = (soup.select("#srchrslt-adtable article[data-adid]")
            or soup.select("article[data-adid]") or soup.select("article.aditem"))
    ads = []
    for row in rows:
        ad_id = row.get("data-adid")
        if not ad_id:
            continue
        link = row.select_one("h3 a, h3 span[data-url]")
        heading = link.find_parent("h3") if link else None
        href = (row.get("data-href") or (link.get("href") if link else None)
                or (link.get("data-url") if link else None) or f"/s-anzeige/x/{ad_id}")
        title = text_of(link)
        if not title or title.replace(" ", "").isdigit():
            title = ka_title(row, href)
        if not title:
            continue
        snippet_node = heading.find_next_sibling("p") if heading else None
        snippet = text_of(snippet_node) or text_of(row.select_one("[class*='description']"))
        price_node = row.select_one("p.text-title3.font-strong, [class*='price-shipping--price']")
        price_txt = text_of(price_node)
        if not price_txt:
            m = re.search(r"\d[\d.]*(?:,\d{1,2})?\s*€|zu verschenken", row.get_text(" ", strip=True), re.I)
            price_txt = m.group(0) if m else ""
        pin = row.select_one("svg[data-title='locationOutline']")
        location = text_of(pin.parent) if pin else text_of(row.select_one("[class*='aditem-main--top--left']"))
        dm = re.search(r"([\d.,]+)\s*km", location)
        try:
            distance = float(dm.group(1).replace(",", ".")) if dm else None
        except ValueError:
            distance = None
        img = row.select_one("img")
        src = (img.get("src") or "") if img else ""
        ads.append({
            "id": f"kl:{ad_id}",
            "platform": "kleinanzeigen",
            "title": title,
            "description": snippet,
            "price": parse_price(price_txt),
            "currency": "EUR",
            "url": urljoin(KL_BASE, href),
            "image": src if src.startswith("http") else None,
            "location": location,
            "distance": distance,
            "ships": detect_shipping(row, snippet_node, heading),
        })
    return ads


def fetch_kl_url(url: str) -> list[dict]:
    """Eine fertige Kleinanzeigen-URL (aus dem Browser kopiert) laden und parsen."""
    r = http_get(new_session(), url)
    if r.status_code != 200:
        raise RuntimeError(f"Kleinanzeigen HTTP {r.status_code} für {url}")
    ads = parse_kleinanzeigen(r.text)
    if not ads:
        t = re.search(r"<title>(.*?)</title>", r.text, re.S | re.I)
        log(f"  DIAGNOSE Kleinanzeigen: 0 Anzeigen geparst | URL {url} | HTML {len(r.text)} Zeichen | "
            f"<article>: {r.text.count('<article')} | Titel: {(t.group(1).strip()[:80] if t else '–')}")
    return ads


def fetch_kleinanzeigen(keyword, max_price, plz, loc_id, radius, cat=None, ship=False) -> list[dict]:
    s = new_session()
    url = kl_url(keyword, max_price, plz, loc_id, radius, cat=cat, ship=ship)
    r = http_get(s, url)
    if r.status_code == 404 and max_price:
        r = http_get(s, kl_url(keyword, max_price, plz, loc_id, radius, with_price=False, cat=cat, ship=ship))
    if r.status_code != 200:
        raise RuntimeError(f"Kleinanzeigen HTTP {r.status_code} für {url}")
    ads = parse_kleinanzeigen(r.text)
    if not ads:
        t = re.search(r"<title>(.*?)</title>", r.text, re.S | re.I)
        log(f"  DIAGNOSE Kleinanzeigen: 0 Anzeigen geparst | URL {url} | HTML {len(r.text)} Zeichen | "
            f"<article>: {r.text.count('<article')} | Titel: {(t.group(1).strip()[:80] if t else '–')}")
    return ads


def kl_variants(search: dict) -> list[tuple[bool, bool]]:
    """Liefert (Umkreissuche?, nur Anzeigen mit Versand?) je nach Versand-Option."""
    ship = search.get("shipping", "egal")
    has_loc = bool(search.get("plz"))
    if ship == "versand":
        return [(False, True)]
    if ship == "umkreis":
        return [(True, False)] if has_loc else [(False, False)]
    if ship == "umkreis_oder_versand":
        return ([(True, False)] if has_loc else []) + [(False, True)]
    return [(False, False)]


# ----------------------------------------------------------------------------
# Vinted
# ----------------------------------------------------------------------------
VINTED_ITEM_RE = re.compile(r"items\\?/(\d{6,})-([\w%\-]+)")


class VintedClient:
    def __init__(self, domain: str):
        self.domain = domain
        self.base = f"https://www.{domain}"
        self.s = new_session()
        self.s.headers["Accept"] = "application/json, text/plain, */*"
        self.ready = False

    def _init(self) -> None:
        http_get(self.s, self.base + "/")
        self.ready = True

    def search(self, keyword: str, max_price) -> list[dict]:
        """Vinted hat /api/v2/catalog/items abgeschaltet -> normale /catalog-Seite lesen,
        Artikel-ID + Titel (aus dem URL-Slug) herausziehen."""
        if not self.ready:
            self._init()
        params = {"search_text": keyword, "order": "newest_first"}
        if max_price and self.domain in EURO_DOMAINS:
            params["price_to"] = int(max_price)
        html_headers = {"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
        r = None
        for attempt in range(2):
            r = http_get(self.s, f"{self.base}/catalog", params=params, headers=html_headers)
            if r.status_code in (401, 403) and attempt == 0:
                time.sleep(2)
                self._init()
                continue
            break
        if r is None or r.status_code != 200:
            raise RuntimeError(f"Vinted ({self.domain}) HTTP {getattr(r, 'status_code', '?')}")

        items: dict[str, dict] = {}
        for m in VINTED_ITEM_RE.finditer(r.text):
            item_id, slug = m.group(1), m.group(2)
            if item_id in items:
                continue
            items[item_id] = {
                "id": f"vi:{item_id}",
                "platform": "vinted",
                "title": unquote(slug).replace("-", " "),
                "description": "",
                "price": None,  # steht nicht in der Katalogseite; price_to filtert bereits in der Abfrage
                "currency": "EUR",
                "url": f"{self.base}/items/{item_id}-{slug}",
                "image": None,
                "location": self.domain,
                "ships": True,
            }
            if len(items) >= 40:
                break
        if not items:
            t = re.search(r"<title>(.*?)</title>", r.text, re.S)
            low = r.text.lower()
            log(f"  DIAGNOSE Vinted ({self.domain}) '{keyword}': HTTP {r.status_code}, {len(r.text)} Zeichen, "
                f"Titel: {t.group(1).strip()[:80] if t else '–'}, '/items/' {r.text.count('/items/')}x, "
                f"Block-Hinweis: {any(w in low for w in ('captcha', 'datadome', 'cloudflare', 'access denied'))}")
        return list(items.values())


# ----------------------------------------------------------------------------
# Filter
# ----------------------------------------------------------------------------
def split_terms(v) -> list[str]:
    if isinstance(v, str):
        v = v.split(",")
    return [t.strip().casefold() for t in (v or []) if t and t.strip()]


# ----------------------------------------------------------------------------
# Filter-Profil "Konsole mit Controller" (aus dem bewährten Xbox-Bot übernommen)
# ----------------------------------------------------------------------------
HARMLESS = re.compile(
    r"(nicht|nichts|kein\w*|ohne( jegliche)?)\s+(defekt\w*|kaputt\w*)"
    r"|(bei|im falle eines)\s+defekt\w*")
PROF_NEGATIVE = [
    r"\bdefekt", r"\bkaputt", r"\bbastler", r"ersatzteil",
    r"\b(konsole|xbox|gerät|laufwerk|controll?er)\s+(\w+\s+)?(funktioniert|geht|startet)\s+(leider\s+)?nicht",
    r"\bohne\s+(den\s+|einen\s+)?(original\w*\s+)?controll?er(?![\s-]*(drift|problem))",
    r"\bkein(en)?\s+controll?er(?![\s-]*(drift|problem))",
    r"controll?er\s+(ist\s+|sind\s+)?nicht\s+(dabei|enthalten|inklusive|inbegriffen)",
    r"\bnur\s+(die\s+)?(ovp|originalverpackung|verpackung|karton|controll?er)\b",
    r"\bleer(e|er)?[\s-]*(ovp|karton|verpackung)", r"\bleerkarton",
]
PROF_TITLE_NEGATIVE = [r"^\s*(ich )?suche\b", r"\bgesuch\b", r"^\s*tausche\b"]
ACCESSORY_WORDS = r"controll?er|gamepad|ladeschale|ladestation|ladegerät|akku|headset|lenkrad|dock|halterung|hülle|skin|kabel|netzteil|fernbedienung|standfuß|ständer|festplatte|kamera|kinect"
BUNDLE_HINT = r"konsole|\bmit\b|inkl|\bund\b|\bsamt\b|\+|&|,|\d\s?(gb|tb)\b"
CONSOLE_HINT = [r"konsole", r"\b(500\s?gb|1\s?tb|2\s?tb)\b", r"all[\s-]?digital",
                r"x[\s-]?box[\s-]*(one|1)[\s-]*s\b.{0,40}(mit|inkl|\+|und|&).{0,30}controll?er"]


def profile_reject(ad: dict) -> str | None:
    title = (ad.get("title") or "").lower()
    text = HARMLESS.sub(" ", f"{title}\n{(ad.get('description') or '').lower()}")
    if any(re.search(p, title) for p in PROF_TITLE_NEGATIVE):
        return "Gesuch/Tausch"
    # Titel nennt nur Zubehör und nichts deutet auf eine Konsole hin
    if re.search(ACCESSORY_WORDS, title) and not re.search(BUNDLE_HINT, title):
        return "Zubehör (Titel)"
    if any(re.search(p, text) for p in PROF_NEGATIVE):
        return "defekt/ohne Controller/Leerkarton"
    if not any(re.search(p, text) for p in CONSOLE_HINT):
        return "keine Konsole erkennbar"
    return None


# ----------------------------------------------------------------------------
# Hauptartikel-Filter (für jeden Artikel nutzbar)
# ----------------------------------------------------------------------------
MAX_DETAILS_PER_RUN = 10   # Detailseiten pro Lauf (insgesamt) – schont Kleinanzeigen
DEFAULT_ACCESSORY = ("controller, gamepad, hülle, case, schutzfolie, folie, panzerglas, ladekabel, ladegerät, "
                     "ladeschale, ladestation, netzteil, kabel, adapter, akku, headset, kopfhörer, halterung, "
                     "ständer, dock, tasche, skin, fernbedienung")
DEFAULT_EXCLUDE = ["defekt", "kaputt", "bastler", "ersatzteil", "funktioniert nicht", "geht nicht", "startet nicht",
                   "leerer karton", "leere ovp", "nur ovp", "nur karton", "nur verpackung"]
TITLE_NEG_RE = [r"^\s*(ich )?suche\b", r"\bgesuch\b", r"^\s*tausche\b"]
BUNDLE_RE = r"\bmit\b|\binkl|\binklusive|\bsamt\b|\bplus\b|\bzzgl|\bset\b|\bbundle\b|\bkomplett|\+|&|\d\s?(gb|tb)\b"


def squash(t: str) -> str:
    return norm_text(t).replace(" ", "")


def main_item_ok(text: str, main_item: str) -> bool:
    alts = [a.strip() for a in re.split(r"[,|]", main_item) if a.strip()]
    nt, st = norm_text(text), squash(text)
    return any(norm_text(a) in nt or squash(a) in st for a in alts)


def generic_reject(ad: dict, search: dict) -> str | None:
    main = (search.get("main_item") or "").strip()
    if not main:
        return None
    title = (ad.get("title") or "").lower()
    full = HARMLESS.sub(" ", f"{title}\n{(ad.get('description') or '').lower()}")
    if not main_item_ok(f"{title} {ad.get('description') or ''}", main):
        return "Hauptartikel nicht erkennbar"
    if any(re.search(p, title) for p in TITLE_NEG_RE):
        return "Gesuch/Tausch"
    words = split_terms(search.get("accessory_words")) or split_terms(DEFAULT_ACCESSORY)
    acc = "|".join(re.escape(w) for w in words)
    if acc:
        if re.search(rf"\b({acc})\w*(\s+\S+){{0,2}}\s+(für|passend|kompatibel|geeignet)\b", title):
            return "Zubehör („… für …“)"
        if re.search(rf"\b({acc})", title) and not re.search(BUNDLE_RE, title):
            return "nur Zubehör (kein Hinweis auf Set/Mit)"
    if search.get("std_excludes", True):
        for phrase in DEFAULT_EXCLUDE:
            if re.search(r"\b" + re.escape(phrase), full):
                return f"Standard-Ausschluss '{phrase}'"
    for term in split_terms(search.get("must_include")):
        for alt in (a.strip() for a in term.split("|") if a.strip()):
            t = re.escape(alt)
            if (re.search(rf"\bohne\s+(?:den\s+|einen\s+|das\s+|die\s+|ein\s+)?(?:original\w*\s+)?{t}", full)
                    or re.search(rf"\bkein(?:en|e|er)?\s+{t}", full)
                    or re.search(rf"{t}\w*\s+(?:ist\s+|sind\s+)?nicht\s+(?:dabei|enthalten|inklusive)", full)):
                return f"'{alt}' fehlt („ohne/kein/nicht dabei“)"
    return None


def load_detail_description(url: str) -> str | None:
    """Volle Beschreibung der Kleinanzeigen-Anzeige. None = Anzeige gelöscht, '' = nicht lesbar."""
    r = http_get(new_session(), url)
    if r.status_code == 404:
        return None
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    if not r.url.startswith(f"{KL_BASE}/s-anzeige/"):
        return None
    node = BeautifulSoup(r.text, "html.parser").select_one("#viewad-description-text")
    return node.get_text("\n", strip=True) if node else ""


def reject_reason(ad: dict, search: dict, stage: str = "full") -> str | None:
    hay = f"{ad.get('title', '')} {ad.get('description', '')}".casefold()
    # Mit Detailprüfung steht die volle Beschreibung erst später zur Verfügung -> "Muss enthalten" dann erst dort
    if not (stage == "list" and search.get("deep_check")):
        for term in split_terms(search.get("must_include")):
            if not any(alt.strip() and alt.strip() in hay for alt in term.split("|")):
                return f"'{term}' fehlt"
    for term in split_terms(search.get("must_exclude")):
        if term in hay:
            return f"enthält '{term}'"
    why = generic_reject(ad, search)
    if why:
        return why
    if search.get("profile") == "console_bundle":
        why = profile_reject(ad)
        if why:
            return f"Profil: {why}"
    mp, mn = search.get("max_price"), search.get("min_price")
    if ad.get("price") is not None and (ad.get("currency") or "EUR") == "EUR":
        if mp and ad["price"] > float(mp):
            return f"Preis {ad['price']:.0f} € > {mp} €"
        if mn and ad["price"] < float(mn):
            return f"Preis {ad['price']:.0f} € < {mn} €"
    return None


def matches(ad: dict, search: dict) -> bool:
    return reject_reason(ad, search) is None


# ----------------------------------------------------------------------------
# Suchjob (läuft im Thread)
# ----------------------------------------------------------------------------
def split_keyword(kw: str) -> tuple[str, bool]:
    """'"fliggsy for the people"' -> ('fliggsy for the people', True): in Anführungszeichen = exakte Wortfolge."""
    kw = kw.strip()
    m = re.fullmatch(r'["“”„](.+?)["“”„]', kw)
    return (m.group(1).strip(), True) if m else (kw, False)


def norm_text(t: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", t.casefold()).split())


def phrase_ok(ad: dict, phrase: str) -> bool:
    return norm_text(phrase) in norm_text(f"{ad.get('title', '')} {ad.get('description', '')}")


def run_job(search: dict, platform: str, settings: dict, loc_cache: dict) -> list[dict]:
    keywords = [split_keyword(k) for k in search.get("keywords", []) if k and k.strip()]
    max_price = search.get("max_price")
    found: dict[str, dict] = {}
    dropped: list[tuple[str, str]] = []

    if platform == "kleinanzeigen":
        plz = (search.get("plz") or "").strip()
        radius = int(search.get("radius_km") or 50)
        custom = [u.strip() for u in (search.get("kl_urls") or []) if u and u.strip()]
        for i, url in enumerate(custom, 1):
            m = re.search(r"l\d+r(\d+)", url)
            url_radius = int(m.group(1)) if m else None
            for ad in fetch_kl_url(url):
                if url_radius and ad.get("distance") is not None and ad["distance"] > url_radius:
                    dropped.append((ad["title"], f"{ad['distance']:.0f} km > {url_radius} km"))
                    continue
                ad["via"] = f"URL {i}"
                found.setdefault(ad["id"], ad)
            polite_pause()
        cat = categories.by_id(search.get("kl_category"))
        for use_loc, need_ship in ([] if custom else kl_variants(search)):
            url_ship = bool(need_ship and cat and cat["id"] in categories.SHIP_ATTR)
            loc_id = loc_cache.get(plz) if use_loc else None
            if use_loc and not loc_id:
                raise RuntimeError(f"PLZ {plz} konnte nicht aufgelöst werden")
            for kw, exact in keywords:
                for ad in fetch_kleinanzeigen(kw, max_price, plz if use_loc else None, loc_id, radius, cat, url_ship):
                    if exact and not phrase_ok(ad, kw):
                        dropped.append((ad["title"], f"Phrase \"{kw}\" nicht zusammenhängend"))
                        continue
                    if need_ship and not url_ship and not ad["ships"]:
                        dropped.append((ad["title"], "kein Versand erkannt"))
                        continue
                    if use_loc and ad.get("distance") is not None and ad["distance"] > radius:
                        dropped.append((ad["title"], f"{ad['distance']:.0f} km > {radius} km"))
                        continue
                    ad["via"] = "Umkreis" if use_loc else ("Versand" if need_ship else "bundesweit")
                    found.setdefault(ad["id"], ad)
                polite_pause()

    elif platform == "vinted":
        domains = settings.get("vinted_domains") or ["vinted.de"]
        for domain in domains:
            client = VintedClient(domain)
            for kw, exact in keywords:
                for ad in client.search(kw, max_price):
                    if exact and not phrase_ok(ad, kw):
                        dropped.append((ad["title"], f"Phrase \"{kw}\" nicht zusammenhängend"))
                        continue
                    found.setdefault(ad["id"], ad)
                polite_pause()
    else:
        raise RuntimeError(f"Unbekannte Plattform: {platform}")

    if dropped:
        log(f"  [{search['name']}] {platform}: {len(dropped)} vorab verworfen, z. B.: "
            + " | ".join(f"{t[:50]} ({r})" for t, r in dropped[:4]))
    return list(found.values())


# ----------------------------------------------------------------------------
# Benachrichtigungen
# ----------------------------------------------------------------------------
def send_ntfy(server: str, topic: str, title: str, message: str, click: str, image: str | None = None) -> bool:
    payload = {"topic": topic, "title": title[:200], "message": message, "click": click, "tags": ["mag"], "priority": 4}
    if image:
        payload["attach"] = image
    try:
        r = requests.post(server.rstrip("/"), json=payload, timeout=15)
        if r.status_code >= 300:
            log(f"ntfy-Fehler {r.status_code}: {r.text[:120]}")
            return False
        return True
    except requests.RequestException as e:
        log(f"ntfy-Fehler: {e}")
        return False


def send_email(to: str, subject: str, body: str) -> bool:
    user = os.environ.get("SMTP_USER", "")
    pwd = os.environ.get("SMTP_PASSWORD", "")
    if not user or not pwd:
        log("E-Mail übersprungen: SMTP_USER/SMTP_PASSWORD fehlen")
        return False
    # Leere Secrets (in GitHub Actions nicht gesetzt) kommen als "" an -> "or" statt Default-Argument
    host = os.environ.get("SMTP_HOST") or "smtp.gmail.com"
    try:
        port = int(os.environ.get("SMTP_PORT") or 465)
    except ValueError:
        log("E-Mail-Fehler: SMTP_PORT ist keine Zahl")
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = os.environ.get("MAIL_FROM") or user
    msg["To"] = to
    msg.set_content(body)
    try:
        ctx = ssl.create_default_context()
        if port == 465:
            with smtplib.SMTP_SSL(host, port, context=ctx, timeout=20) as srv:
                srv.login(user, pwd)
                srv.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=20) as srv:
                srv.starttls(context=ctx)
                srv.login(user, pwd)
                srv.send_message(msg)
        return True
    except Exception as e:  # noqa: BLE001
        log(f"E-Mail-Fehler: {e}")
        return False


def notify(search: dict, settings: dict, alerts: list[dict], overflow: int, dry: bool) -> bool:
    """True, wenn mindestens ein Kanal geklappt hat – oder gar keiner konfiguriert ist."""
    topic = (search.get("ntfy_topic") or settings.get("ntfy_topic") or "").strip()
    emails = (search.get("email_to") or settings.get("email_to") or "").strip()
    name = search.get("name", "Suche")
    if not topic and not emails:
        log(f"[{name}] WARNUNG: weder ntfy-Topic noch E-Mail konfiguriert – Treffer landen nur im Log")
        return True
    if dry:
        for ad in alerts:
            log(f"[DRY-RUN] würde melden: {ad['title']} – {fmt_price(ad)} – {ad['url']}")
        return True

    ok_any = False
    if topic:
        server = settings.get("ntfy_server") or "https://ntfy.sh"
        for ad in alerts:
            msg = f"{fmt_price(ad)} · {'Vinted' if ad['platform'] == 'vinted' else 'Kleinanzeigen'}"
            if ad.get("location") and ad["platform"] == "kleinanzeigen":
                msg += f"\n{ad['location']}"
            if ad.get("via"):
                msg += f" · {ad['via']}"
            ok_any |= send_ntfy(server, topic, f"{name}: {ad['title']}", msg, ad["url"], ad.get("image"))
            time.sleep(0.3)
        if overflow:
            ok_any |= send_ntfy(server, topic, f"{name}: +{overflow} weitere Treffer",
                                "Siehe Treffer-Log in der Web-UI.", "https://ntfy.sh")
    if emails:
        lines = [f"{len(alerts)} neue Treffer für „{name}“:", ""]
        for ad in alerts:
            via = f" [{ad['via']}]" if ad.get("via") else ""
            lines += [f"• {ad['title']} – {fmt_price(ad)}{via}", f"  {ad['url']}", ""]
        if overflow:
            lines.append(f"… und {overflow} weitere (siehe Treffer-Log).")
        ok_any |= send_email(emails, f"[Such-Zentrale] {len(alerts) + overflow} neue Treffer: {name}", "\n".join(lines))
    return ok_any


# ----------------------------------------------------------------------------
# Hauptprogramm
# ----------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="nichts senden, nichts speichern")
    args = ap.parse_args()

    config = load_json(CONFIG_FILE, {})
    settings = {**DEFAULT_SETTINGS, **(config.get("settings") or {})}
    if not settings.get("ntfy_topic"):
        settings["ntfy_topic"] = os.environ.get("NTFY_TOPIC", "")
    if not settings.get("email_to"):
        settings["email_to"] = os.environ.get("NOTIFY_EMAIL", "")
    all_searches = config.get("searches", [])
    searches = [s for s in all_searches if s.get("active", True)]
    if not searches:
        log("Keine aktiven Suchaufträge – nichts zu tun.")
        return 0

    seen = load_json(SEEN_FILE, {})
    history = load_json(HISTORY_FILE, [])

    # PLZ -> Orts-ID vorab auflösen (einmal pro PLZ)
    loc_cache: dict[str, str | None] = {}
    for s in searches:
        plz = (s.get("plz") or "").strip()
        if "kleinanzeigen" in s.get("platforms", []) and plz and plz not in loc_cache \
                and not s.get("kl_urls") and any(v[0] for v in kl_variants(s)):
            try:
                loc_cache[plz] = kl_resolve_location(plz)
            except Exception as e:  # noqa: BLE001
                log(f"PLZ-Auflösung {plz} fehlgeschlagen: {e}")
                loc_cache[plz] = None
            log(f"PLZ {plz} -> Orts-ID {loc_cache[plz]}")

    jobs = [(s, p) for s in searches for p in s.get("platforms", [])]
    results = {s["id"]: {"ads": [], "ok": 0, "fail": 0} for s in searches}
    log(f"{len(searches)} aktive Suchen, {len(jobs)} Abfragen")

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futures = {ex.submit(run_job, s, p, settings, loc_cache): (s, p) for s, p in jobs}
        for fut in as_completed(futures):
            s, p = futures[fut]
            try:
                ads = fut.result()
                results[s["id"]]["ads"].extend(ads)
                results[s["id"]]["ok"] += 1
                log(f"[{s['name']}] {p}: {len(ads)} Anzeigen geladen")
            except Exception as e:  # noqa: BLE001
                results[s["id"]]["fail"] += 1
                log(f"[{s['name']}] {p}: FEHLER {e}")

    cap = int(settings.get("max_alerts_per_run") or 10)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    new_history: list[dict] = []
    detail_budget = MAX_DETAILS_PER_RUN

    for s in searches:
        sid, res = s["id"], results[s["id"]]
        if res["ok"] == 0:
            log(f"[{s['name']}] alle Abfragen fehlgeschlagen – übersprungen")
            continue
        dedup = {ad["id"]: ad for ad in res["ads"]}
        matching, rejected = [], []
        for ad in dedup.values():
            why = reject_reason(ad, s, "list")
            (rejected.append((ad, why)) if why else matching.append(ad))
        for ad, why in rejected[:5]:
            log(f"  ✗ [{s['name']}] {ad['title'][:60]} – {why}")
        seen_list = seen.get(sid)
        first_run = seen_list is None
        seen_set = set(seen_list or [])
        new = [ad for ad in matching if ad["id"] not in seen_set]
        deferred: set[str] = set()
        if s.get("deep_check") and not (first_run and not s.get("report_existing", True)):
            checked = []
            for ad in new:
                if ad["platform"] != "kleinanzeigen":
                    checked.append(ad)
                    continue
                if detail_budget <= 0:
                    deferred.add(ad["id"])  # kommt im nächsten Lauf dran
                    continue
                detail_budget -= 1
                try:
                    desc = load_detail_description(ad["url"])
                    polite_pause()
                except Exception as e:  # noqa: BLE001
                    log(f"  Detailseite nicht lesbar ({ad['id']}): {e} – später nochmal")
                    deferred.add(ad["id"])
                    continue
                if desc is None:
                    continue  # Anzeige schon weg
                if desc:
                    ad["description"] = desc
                why = reject_reason(ad, s, "full")
                if why:
                    log(f"  ✗ (Detail) [{s['name']}] {ad['title'][:60]} – {why}")
                    continue
                checked.append(ad)
            processed_ids = [a["id"] for a in new if a["id"] not in deferred]
            new = checked
        else:
            processed_ids = [a["id"] for a in new]
        log(f"[{s['name']}] {len(dedup)} geladen, {len(matching)} passen, {len(new)} neu"
            + (f", {len(deferred)} warten auf Detailprüfung" if deferred else ""))

        to_alert = [] if (first_run and not s.get("report_existing", True)) else new
        alerts, overflow = to_alert[:cap], max(0, len(to_alert) - cap)

        delivered = True
        if alerts:
            try:
                delivered = notify(s, settings, alerts, overflow, args.dry_run)
            except Exception as e:  # noqa: BLE001
                log(f"[{s['name']}] Benachrichtigung abgebrochen: {e}")
                delivered = False
        if not delivered:
            log(f"[{s['name']}] Benachrichtigung fehlgeschlagen – Treffer bleiben ungesehen (nächster Versuch beim nächsten Lauf)")
            continue

        seen[sid] = (list(seen_list or []) + processed_ids)[-MAX_SEEN_PER_SEARCH:]
        for ad in to_alert:
            new_history.append({
                "ts": now, "search_id": sid, "search_name": s["name"], "platform": ad["platform"],
                "ad_id": ad["id"], "title": ad["title"], "price": ad["price"], "currency": ad.get("currency", "EUR"),
                "url": ad["url"], "image": ad.get("image"), "location": ad.get("location", ""),
                "via": ad.get("via", ""),
            })

    # Gelöschte Suchen aus seen_ads.json entfernen
    valid_ids = {s["id"] for s in all_searches}
    seen = {k: v for k, v in seen.items() if k in valid_ids}
    history = (new_history + history)[:MAX_HISTORY]

    if args.dry_run:
        log("Dry-Run: es wird nichts gespeichert.")
    else:
        save_json(SEEN_FILE, seen)
        save_json(HISTORY_FILE, history)

    if jobs and all(r["ok"] == 0 for r in results.values()):
        log("Alle Abfragen sind fehlgeschlagen.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
