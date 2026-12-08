"""
Such-Zentrale – Web-UI (Streamlit) zum Verwalten der Suchaufträge.

Die UI liest/schreibt config.json direkt im GitHub-Repo (PyGithub) und zeigt history.json an.
Der GitHub-Actions-Scraper liest bei jedem Lauf dieselbe config.json.

Benötigte Streamlit-Secrets (siehe secrets.toml.example):
  APP_PASSWORD, GITHUB_TOKEN, GITHUB_REPO ("user/repo"), optional GITHUB_BRANCH, GITHUB_WORKFLOW
"""
import hmac
import json
import re
import time
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st
from github import Auth, Github, GithubException

import categories

st.set_page_config(page_title="Such-Zentrale", page_icon="🔎", layout="centered")

TZ = ZoneInfo("Europe/Berlin")
CONFIG_PATH = "config.json"
HISTORY_PATH = "history.json"

PLATFORMS = {"vinted": "Vinted", "kleinanzeigen": "Kleinanzeigen"}
SHIPPING = {
    "egal": "Egal (ganz Deutschland)",
    "umkreis": "Nur Umkreis (Abholung)",
    "versand": "Nur Versand",
    "umkreis_oder_versand": "Umkreis ODER Versand",
}
RADII = [5, 10, 20, 30, 50, 100, 150, 200]
VINTED_DOMAINS = [
    "vinted.de", "vinted.fr", "vinted.at", "vinted.nl", "vinted.be", "vinted.es",
    "vinted.it", "vinted.pl", "vinted.cz", "vinted.lt", "vinted.pt", "vinted.lu",
]
DEFAULT_SETTINGS = {
    "ntfy_server": "https://ntfy.sh",
    "ntfy_topic": "",
    "email_to": "",
    "vinted_domains": ["vinted.de"],
    "max_alerts_per_run": 10,
}


# ---------------------------------------------------------------------------
# Passwortschutz
# ---------------------------------------------------------------------------
def require_login() -> None:
    if st.session_state.get("auth"):
        return
    expected = st.secrets.get("APP_PASSWORD")
    if not expected:
        st.error("APP_PASSWORD fehlt in den Streamlit-Secrets.")
        st.stop()
    st.title("🔒 Such-Zentrale")
    with st.form("login"):
        pw = st.text_input("Passwort", type="password")
        ok = st.form_submit_button("Anmelden", type="primary")
    if ok:
        if hmac.compare_digest(pw.encode(), str(expected).encode()):
            st.session_state.auth = True
            st.rerun()
        time.sleep(2)  # Brute-Force bremsen
        st.error("Falsches Passwort.")
    st.stop()


require_login()


# ---------------------------------------------------------------------------
# GitHub-Anbindung
# ---------------------------------------------------------------------------
BRANCH = st.secrets.get("GITHUB_BRANCH", "main")
WORKFLOW_FILE = st.secrets.get("GITHUB_WORKFLOW", "main.yml")


@st.cache_resource
def get_repo():
    gh = Github(auth=Auth.Token(st.secrets["GITHUB_TOKEN"]))
    return gh.get_repo(st.secrets["GITHUB_REPO"])


def read_json(path, default):
    """Gibt (inhalt, sha) zurück; (default, None) falls die Datei nicht existiert."""
    try:
        f = get_repo().get_contents(path, ref=BRANCH)
        return json.loads(f.decoded_content.decode("utf-8")), f.sha
    except GithubException as e:
        if e.status == 404:
            return default, None
        raise


def write_json(path, data, message):
    content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    repo = get_repo()
    for attempt in range(2):
        try:
            _, sha = read_json(path, None)  # immer frische SHA holen
            if sha:
                repo.update_file(path, message, content, sha, branch=BRANCH)
            else:
                repo.create_file(path, message, content, branch=BRANCH)
            return
        except GithubException as e:
            if e.status in (409, 422) and attempt == 0:
                time.sleep(1)
                continue
            raise


def get_config(force=False):
    if force or "cfg" not in st.session_state:
        cfg, _ = read_json(CONFIG_PATH, None)
        cfg = cfg if isinstance(cfg, dict) else {}
        cfg["settings"] = {**DEFAULT_SETTINGS, **(cfg.get("settings") or {})}
        cfg.setdefault("searches", [])
        st.session_state.cfg = cfg
    return st.session_state.cfg


def save_config(cfg, message):
    try:
        write_json(CONFIG_PATH, cfg, message)
    except GithubException as e:
        st.error(f"Speichern fehlgeschlagen: {e.data.get('message', e)}")
        st.stop()
    st.session_state.cfg = cfg


def flash(msg):
    st.session_state["flash"] = msg


# ---------------------------------------------------------------------------
# Hilfsfunktionen
# ---------------------------------------------------------------------------
def blank_search():
    return {
        "id": uuid.uuid4().hex[:8], "name": "", "active": True, "platforms": ["kleinanzeigen"],
        "keywords": [], "must_include": [], "must_exclude": [], "max_price": None,
        "plz": "", "radius_km": 50, "shipping": "egal", "ntfy_topic": "", "email_to": "",
        "report_existing": True, "min_price": None, "kl_urls": [], "kl_category": "", "profile": "", "main_item": "", "accessory_words": [], "std_excludes": True, "deep_check": True,
    }


def split_csv(text):
    return [t.strip() for t in text.split(",") if t.strip()]


def validate(v):
    errs = []
    if not v["name"]:
        errs.append("Bitte einen Namen vergeben.")
    if not v["platforms"]:
        errs.append("Mindestens eine Plattform wählen.")
    if not v["keywords"] and not (v["platforms"] == ["kleinanzeigen"] and v["kl_urls"]):
        errs.append("Mindestens einen Suchbegriff angeben.")
    for u in v["kl_urls"]:
        if not u.startswith("https://www.kleinanzeigen.de/"):
            errs.append(f"Keine Kleinanzeigen-URL: {u[:50]}")
    if v["min_price"] and v["max_price"] and v["min_price"] > v["max_price"]:
        errs.append("Minimalpreis ist größer als der Maximalpreis.")
    if v["plz"] and not re.fullmatch(r"\d{5}", v["plz"]):
        errs.append("PLZ muss 5-stellig sein.")
    if "kleinanzeigen" in v["platforms"] and v["shipping"] in ("umkreis", "umkreis_oder_versand") and not v["plz"]:
        errs.append("Für Umkreis-Suche auf Kleinanzeigen wird eine PLZ benötigt.")
    return errs


def search_form(s, form_key, new=False):
    """Zeichnet das Formular; gibt (aktion, werte, löschen_bestätigt) zurück."""
    with st.form(form_key):
        name = st.text_input("Name", value=s["name"], placeholder="z. B. Xbox One S")
        platforms = st.multiselect(
            "Plattformen", list(PLATFORMS), default=s["platforms"], format_func=PLATFORMS.get
        )
        keywords_txt = st.text_area(
            "Suchbegriffe (einer pro Zeile)", value="\n".join(s["keywords"]), height=90,
            help='Jede Zeile ist eine eigene Suchanfrage. In Anführungszeichen ("fliggsy for the people") muss genau diese Wortfolge im Titel/Text stehen.',
        )
        must_include = st.text_input(
            "Muss enthalten (Positiv-Keywords)", value=", ".join(s["must_include"]),
            placeholder="controller",
            help="Kommagetrennt, alle müssen in Titel/Text vorkommen. Mit | = eines davon (z. B. controller|gamepad).",
        )
        must_exclude = st.text_input(
            "Ausschließen (Negativ-Keywords)", value=", ".join(s["must_exclude"]),
            placeholder="defekt, ovp, bastler", help="Kommagetrennt, kein Wort darf vorkommen.",
        )
        max_price = st.number_input(
            "Maximalpreis in € (0 = egal)", min_value=0, step=5, value=int(s.get("max_price") or 0)
        )
        min_price = st.number_input(
            "Minimalpreis in € (0 = egal)", min_value=0, step=5, value=int(s.get("min_price") or 0),
            help="Filtert Platzhalterpreise wie 1 € und reines Zubehör.",
        )
        cat_ids = [""] + [c["id"] for c in categories.CATEGORIES]
        cat_names = {"": "Alle Kategorien"} | {c["id"]: categories.label(c) for c in categories.CATEGORIES}
        cur = str(s.get("kl_category") or "")
        kl_category = st.selectbox(
            "Kategorie (Kleinanzeigen)", cat_ids, format_func=cat_names.get,
            index=cat_ids.index(cur) if cur in cat_ids else 0,
            help="Standard: alle Kategorien. Eine Kategorie (z. B. Konsolen) filtert Zubehör und Fehltreffer heraus. "
                 "Tipp: Auf dem Handy in das Feld tippen und lostippen zum Suchen.",
        )
        c1, c2 = st.columns(2)
        plz = c1.text_input("PLZ", value=s.get("plz", ""), max_chars=5)
        radius = int(s.get("radius_km") or 50)
        radius = c2.selectbox("Umkreis (km)", RADII, index=RADII.index(radius) if radius in RADII else 4)
        shipping = st.selectbox(
            "Versand-Logik (Kleinanzeigen)", list(SHIPPING), format_func=SHIPPING.get,
            index=list(SHIPPING).index(s.get("shipping", "egal")),
        )
        st.caption("Vinted ist immer Versand – Kategorie/PLZ/Umkreis/Versand-Logik gelten nur für Kleinanzeigen.")
        with st.expander("Erweitert: eigene Kleinanzeigen-URLs"):
            kl_urls_txt = st.text_area(
                "URLs (eine pro Zeile)", value="\n".join(s.get("kl_urls", [])), height=110,
                help="Such-URL(s), die du auf kleinanzeigen.de mit Kategorie, Umkreis, Versand usw. zusammengeklickt "
                     "hast. Gesetzt = Suchbegriffe/PLZ/Umkreis/Versand oben gelten NICHT für Kleinanzeigen "
                     "(Vinted nutzt weiter die Suchbegriffe).",
            )
        with st.expander("Benachrichtigung (leer = globale Einstellung)"):
            topic = st.text_input("ntfy-Topic", value=s.get("ntfy_topic", ""))
            email = st.text_input("E-Mail (mehrere mit Komma)", value=s.get("email_to", ""))
        with st.expander("🎯 Präzisions-Filter (Hauptartikel, Zubehör aussortieren)"):
            main_item = st.text_input(
                "Hauptartikel", value=s.get("main_item", ""), placeholder="z. B. Xbox One S",
                help="Was du eigentlich kaufen willst. Treffer, die den Hauptartikel nicht nennen oder nur Zubehör dafür "
                     "sind (Hülle, Controller, Ladeschale …), werden aussortiert. Mehrere Varianten mit Komma.",
            )
            acc_words = st.text_area(
                "Zubehör-Wörter (leer = Standardliste)", value=", ".join(s.get("accessory_words", [])), height=70,
                placeholder="controller, hülle, case, ladekabel, ladegerät, ladeschale, netzteil, kabel, adapter, akku, headset …",
                help="Ein Titel mit so einem Wort gilt als reines Zubehör – es sei denn, er enthält „mit“, „inkl.“, „+“, "
                     "„Set“ oder eine Speichergröße (z. B. „Xbox One S mit Controller“). Gilt nur, wenn ein Hauptartikel gesetzt ist.",
            )
            std_excludes = st.checkbox(
                "Standard-Ausschlüsse (defekt, kaputt, Bastler, „funktioniert nicht“, leerer Karton)",
                value=s.get("std_excludes", True),
            )
            deep_check = st.checkbox(
                "Beschreibung der Anzeige prüfen (genauer, Kleinanzeigen)", value=s.get("deep_check", False),
                help="Lädt bei neuen Treffern die ganze Anzeige und prüft Text und „Muss enthalten“ dort. "
                     "Max. 10 Anzeigen pro Lauf, der Rest kommt im nächsten Lauf.",
            )
        report_existing = st.checkbox(
            "Beim ersten Lauf bestehende Treffer melden", value=s.get("report_existing", True)
        )

        action, confirm = None, False
        if new:
            if st.form_submit_button("➕ Suche anlegen", type="primary"):
                action = "save"
        else:
            confirm = st.checkbox("Löschen bestätigen")
            b1, b2, b3 = st.columns(3)
            if b1.form_submit_button("💾 Speichern", type="primary"):
                action = "save"
            if b2.form_submit_button("▶ Aktivieren" if not s["active"] else "⏸ Pausieren"):
                action = "toggle"
            if b3.form_submit_button("🗑 Löschen"):
                action = "delete"

    values = {
        **s,
        "name": name.strip(),
        "platforms": platforms,
        "keywords": [k.strip() for k in keywords_txt.splitlines() if k.strip()],
        "must_include": split_csv(must_include),
        "must_exclude": split_csv(must_exclude),
        "max_price": int(max_price) or None,
        "min_price": int(min_price) or None,
        "plz": plz.strip(),
        "radius_km": radius,
        "shipping": shipping,
        "ntfy_topic": topic.strip(),
        "email_to": email.strip(),
        "report_existing": report_existing,
        "kl_urls": [u.strip() for u in kl_urls_txt.splitlines() if u.strip()],
        "kl_category": kl_category,
        "main_item": main_item.strip(),
        "accessory_words": split_csv(acc_words.replace("\n", ",")),
        "std_excludes": std_excludes,
        "deep_check": deep_check,
    }
    return action, values, confirm


# ---------------------------------------------------------------------------
# Seite
# ---------------------------------------------------------------------------
st.title("🔎 Such-Zentrale")
if "flash" in st.session_state:
    st.success(st.session_state.pop("flash"))

try:
    cfg = get_config()
except GithubException as e:
    st.error(f"GitHub-Zugriff fehlgeschlagen ({e.status}). Token, Repo-Name und Branch in den Secrets prüfen.")
    st.stop()

tab_searches, tab_log, tab_settings = st.tabs(["🔎 Suchaufträge", "📜 Treffer-Log", "⚙️ Einstellungen"])

# ---- Tab 1: Suchaufträge ----------------------------------------------------
with tab_searches:
    top1, top2 = st.columns([3, 1])
    top1.caption(f"{sum(1 for s in cfg['searches'] if s['active'])} aktiv · {len(cfg['searches'])} gesamt")
    if top2.button("↻ Neu laden"):
        get_config(force=True)
        st.rerun()

    for i, s in enumerate(cfg["searches"]):
        plats = ", ".join(PLATFORMS.get(p, p) for p in s["platforms"])
        label = f"{'🟢' if s['active'] else '⏸️'} {s['name']}  ·  {plats}"
        with st.expander(label):
            action, vals, confirm = search_form(s, f"form_{s['id']}")
            if action == "delete":
                if not confirm:
                    st.warning("Bitte erst „Löschen bestätigen“ ankreuzen.")
                else:
                    cfg["searches"].pop(i)
                    save_config(cfg, f"UI: Suche '{s['name']}' gelöscht")
                    flash(f"„{s['name']}“ gelöscht.")
                    st.rerun()
            elif action in ("save", "toggle"):
                if action == "toggle":
                    vals["active"] = not s["active"]
                errs = validate(vals)
                if errs:
                    for e in errs:
                        st.error(e)
                else:
                    cfg["searches"][i] = vals
                    save_config(cfg, f"UI: Suche '{vals['name']}' aktualisiert")
                    flash(f"„{vals['name']}“ gespeichert" + ("" if vals["active"] else " (pausiert)") + ".")
                    st.rerun()

    st.divider()
    st.subheader("Neue Suche")
    n = st.session_state.setdefault("new_form_n", 0)
    action, vals, _ = search_form(blank_search(), f"form_new_{n}", new=True)
    if action == "save":
        errs = validate(vals)
        if errs:
            for e in errs:
                st.error(e)
        else:
            cfg["searches"].append(vals)
            save_config(cfg, f"UI: Suche '{vals['name']}' angelegt")
            st.session_state["new_form_n"] = n + 1
            flash(f"„{vals['name']}“ angelegt.")
            st.rerun()

# ---- Tab 2: Treffer-Log -----------------------------------------------------
with tab_log:
    l1, l2 = st.columns(2)
    if l1.button("▶ Scan jetzt starten"):
        try:
            ok = get_repo().get_workflow(WORKFLOW_FILE).create_dispatch(BRANCH)
            st.success("Scan gestartet – Ergebnisse in ca. 1 Minute hier sehen." if ok else "Start abgelehnt.")
        except GithubException as e:
            st.error(f"Konnte Workflow nicht starten ({e.status}). Token braucht „Actions: Read and write“.")
    if l2.button("↻ Log aktualisieren"):
        st.rerun()

    try:
        runs = get_repo().get_workflow(WORKFLOW_FILE).get_runs()
        if runs.totalCount:
            r = runs[0]
            when = r.created_at.astimezone(TZ).strftime("%d.%m. %H:%M")
            st.caption(f"Letzter Lauf: {when} · Status: {r.conclusion or r.status}")
    except Exception:  # noqa: BLE001
        pass

    try:
        history, _ = read_json(HISTORY_PATH, [])
    except GithubException:
        history = []
    names = sorted({h.get("search_name", "") for h in history})
    chosen = st.selectbox("Filter", ["Alle Suchen"] + names)
    shown = [h for h in history if chosen == "Alle Suchen" or h.get("search_name") == chosen][:60]
    if not shown:
        st.info("Noch keine Treffer im Log.")
    for h in shown:
        ts = datetime.fromisoformat(h["ts"]).astimezone(TZ).strftime("%d.%m. %H:%M")
        price = "–" if h.get("price") is None else f"{h['price']:.0f} {'€' if h.get('currency', 'EUR') == 'EUR' else h['currency']}"
        title = h["title"].replace("[", "(").replace("]", ")")
        col_img, col_txt = st.columns([1, 4])
        if h.get("image"):
            col_img.image(h["image"], width=70)
        col_txt.markdown(
            f"**[{title}]({h['url']})**  \n"
            f"{price} · {PLATFORMS.get(h['platform'], h['platform'])} · {h['search_name']} · {ts}"
        )

# ---- Tab 3: Einstellungen ---------------------------------------------------
with tab_settings:
    st.caption("Globale Werte – gelten, wenn bei einer Suche nichts Eigenes eingetragen ist.")
    stg = cfg["settings"]
    with st.form("settings"):
        ntfy_server = st.text_input("ntfy-Server", value=stg["ntfy_server"])
        ntfy_topic = st.text_input("Globales ntfy-Topic", value=stg["ntfy_topic"])
        email_to = st.text_input("Globale E-Mail-Adresse", value=stg["email_to"])
        domains = st.multiselect(
            "Vinted-Länder", VINTED_DOMAINS, default=[d for d in stg["vinted_domains"] if d in VINTED_DOMAINS]
        )
        max_alerts = st.number_input(
            "Max. Einzel-Benachrichtigungen pro Suche und Lauf", min_value=1, max_value=50,
            value=int(stg["max_alerts_per_run"]),
        )
        if st.form_submit_button("💾 Einstellungen speichern", type="primary"):
            cfg["settings"] = {
                "ntfy_server": ntfy_server.strip() or "https://ntfy.sh",
                "ntfy_topic": ntfy_topic.strip(),
                "email_to": email_to.strip(),
                "vinted_domains": domains or ["vinted.de"],
                "max_alerts_per_run": int(max_alerts),
            }
            save_config(cfg, "UI: Einstellungen aktualisiert")
            flash("Einstellungen gespeichert.")
            st.rerun()

    if st.button("Abmelden"):
        st.session_state.clear()
        st.rerun()
