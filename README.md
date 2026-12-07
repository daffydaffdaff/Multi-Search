# Such-Zentrale – Multi-Scraper mit Web-UI

## Architektur

```
 Handy/PC ──► Streamlit-UI (app.py, Streamlit Cloud)
                  │  liest/schreibt per GitHub-API
                  ▼
            GitHub-Repo ◄── config.json   (Suchaufträge, von der UI gepflegt)
                  ▲          seen_ads.json (bereits gemeldete IDs pro Suche)
                  │          history.json  (letzte Treffer, für das UI-Log)
 cron-job.org ──► GitHub Actions (main.yml) ──► scraper.py
                                                  ├─ Vinted (API)
                                                  ├─ Kleinanzeigen (HTML)
                                                  └─ ntfy + E-Mail
```

## Ordnerstruktur

```
.
├── app.py                    # Streamlit-UI
├── scraper.py                # Scraper (läuft in GitHub Actions)
├── config.json               # Suchaufträge + globale Einstellungen
├── seen_ads.json             # Duplikat-Speicher (vom Scraper gepflegt)
├── history.json              # Treffer-Log (vom Scraper gepflegt)
├── requirements.txt          # für die UI (Streamlit Cloud)
├── requirements-scraper.txt  # für den Scraper (GitHub Actions)
├── secrets.toml.example      # Vorlage für die Streamlit-Secrets
└── .github/workflows/main.yml
```

## In 5 Minuten online (Streamlit Community Cloud)

1. **Repo**: Alle Dateien in dein GitHub-Repo legen (Ersatz für den alten Scraper; `main.yml` ersetzen).
2. **GitHub-Token** erstellen: GitHub → Settings → Developer settings → Fine-grained tokens → *Generate new token*.
   Nur dein Repo auswählen, Rechte: **Contents: Read and write**, **Actions: Read and write**, Metadata: Read.
3. **Repo-Secrets** für den Scraper (Repo → Settings → Secrets and variables → Actions):
   `SMTP_USER`, `SMTP_PASSWORD` (bei Gmail ein App-Passwort), optional `SMTP_HOST`, `SMTP_PORT`, `MAIL_FROM`.
   Optional als globale Fallbacks: `NTFY_TOPIC`, `NOTIFY_EMAIL`.
4. Auf **share.streamlit.io** mit GitHub einloggen → *Create app* → Repo wählen, Branch `main`, Main file `app.py`.
5. Unter **Advanced settings → Secrets** den Inhalt von `secrets.toml.example` einfügen und deine echten Werte eintragen
   (`APP_PASSWORD`, `GITHUB_TOKEN`, `GITHUB_REPO`). → *Deploy*.
6. In der UI unter **Einstellungen** dein ntfy-Topic und deine E-Mail eintragen. Fertig.

cron-job.org bleibt wie bisher (POST auf `.../actions/workflows/main.yml/dispatches`, Body `{"ref":"main"}`).

## Hinweise

- **Versand-Logik** (gilt nur für Kleinanzeigen; Vinted ist immer Versand):
  *Nur Umkreis* = PLZ + km · *Nur Versand* = ganz Deutschland, nur Anzeigen mit Versand ·
  *Umkreis ODER Versand* = beides vereint · *Egal* = ganz Deutschland ohne Filter.
- **Positiv-Keywords**: alle müssen vorkommen; `a|b` bedeutet „a oder b“. **Negativ-Keywords**: keines darf vorkommen.
- **Erster Lauf** einer neuen Suche: bestehende Treffer werden gemeldet (maximal `max_alerts_per_run` einzeln, der Rest gebündelt). Abschaltbar pro Suche.
- **Öffentliches Repo?** Dann sind `config.json` (inkl. ntfy-Topic/E-Mail) und `history.json` für alle lesbar. Besser Topic/E-Mail leer lassen und als Secrets `NTFY_TOPIC` / `NOTIFY_EMAIL` setzen – oder ein privates Repo nutzen (dort sind die kostenlosen Actions-Minuten begrenzt, daher nicht zu oft triggern).
- **Selektoren**: Kleinanzeigen/Vinted ändern gelegentlich ihr Layout bzw. blocken Rechenzentrums-IPs. Der Scraper meldet Fehler im Actions-Log; bei Bedarf `parse_kleinanzeigen()` anpassen.
- Testlauf ohne Versand/Speichern: `python scraper.py --dry-run`.
