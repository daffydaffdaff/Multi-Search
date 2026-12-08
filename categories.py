"""Kleinanzeigen-Kategorien (von kleinanzeigen.de, Stand Dez. 2026).

Zeilenformat: Gruppe|Name|URL-Slug|ID   (Name == Gruppe  ->  Hauptkategorie)
Wird von app.py (Auswahlliste) und scraper.py (URL-Bau) gemeinsam genutzt.
"""

_RAW = """
Immobilien|Immobilien|immobilien|195
Immobilien|Neubauprojekte|neubauprojekte|403
Immobilien|Mietwohnungen|wohnung-mieten|203
Immobilien|Häuser zur Miete|haus-mieten|205
Immobilien|Eigentumswohnungen|wohnung-kaufen|196
Immobilien|Häuser zum Kauf|haus-kaufen|208
Immobilien|Grundstücke & Gärten|grundstuecke-garten|207
Immobilien|Gewerbeimmobilien|gewerbeimmobilien|277
Immobilien|Garagen & Stellplätze|garage-lagerraum|197
Immobilien|Auf Zeit & WG|auf-zeit-wg|199
Immobilien|Container|container|402
Immobilien|Ferien- & Auslandsimmobilien|ferienwohnung-ferienhaus|275
Immobilien|Umzug & Transport|umzug-transport|238
Immobilien|Weitere Immobilien|sonstiges|198
Haus & Garten|Haus & Garten|haus-garten|80
Haus & Garten|Küche & Esszimmer|kueche-esszimmer|86
Haus & Garten|Wohnzimmer|wohnzimmer|88
Haus & Garten|Heimwerken|heimwerken|84
Haus & Garten|Gartenzubehör & Pflanzen|garten-pflanzen|89
Haus & Garten|Schlafzimmer|schlafzimmer|81
Haus & Garten|Dekoration|dekoration|246
Haus & Garten|Lampen & Licht|lampen-licht|82
Haus & Garten|Dienstleistungen Haus & Garten|dienstleistungen-haus-garten|239
Haus & Garten|Badezimmer|badezimmer|91
Haus & Garten|Büro|bueromoebel|93
Haus & Garten|Heimtextilien|heimtextilien|90
Haus & Garten|Weiteres Haus & Garten|sonstiges|87
Auto, Rad & Boot|Auto, Rad & Boot|auto-rad-boot|210
Auto, Rad & Boot|Autos|autos|216
Auto, Rad & Boot|Fahrräder & Zubehör|fahrraeder|217
Auto, Rad & Boot|Autoteile & Reifen|autoteile-reifen|223
Auto, Rad & Boot|Boote & Bootszubehör|boote-bootszubehoer|211
Auto, Rad & Boot|Motorräder & Motorroller|motorraeder-roller|305
Auto, Rad & Boot|Motorradteile & Zubehör|motorraeder-roller-teile|306
Auto, Rad & Boot|Nutzfahrzeuge & Anhänger|anhaenger-nutzfahrzeuge|276
Auto, Rad & Boot|Reparaturen & Dienstleistungen|reparaturen-dienstleistungen|280
Auto, Rad & Boot|Wohnwagen & -mobile|wohnwagen-mobile|220
Auto, Rad & Boot|Weiteres Auto, Rad & Boot|sonstiges|241
Mode & Beauty|Mode & Beauty|mode-beauty|153
Mode & Beauty|Damenbekleidung|kleidung-damen|154
Mode & Beauty|Damenschuhe|schuhe-damen|159
Mode & Beauty|Herrenbekleidung|kleidung-herren|160
Mode & Beauty|Herrenschuhe|schuhe-herren|158
Mode & Beauty|Beauty & Gesundheit|beauty-gesundheit|224
Mode & Beauty|Taschen & Accessoires|accessoires-schmuck|156
Mode & Beauty|Uhren & Schmuck|uhren-schmuck|157
Mode & Beauty|Weiteres Mode & Beauty|sonstiges|155
Elektronik|Elektronik|multimedia-elektronik|161
Elektronik|Kommunikation & Funk|kommunikation-funk|408
Elektronik|Smartphone Zubehör|smartphone-zubehoer|409
Elektronik|Telefone & Fax|telefone-fax|407
Elektronik|Wearables|wearables|405
Elektronik|Wearables Zubehör|wearables-zubehor|406
Elektronik|Smartphones|handy-telekom|173
Elektronik|Haushaltsgeräte|haushaltsgeraete|176
Elektronik|Audio & Hifi|audio-hifi|172
Elektronik|Dienstleistungen Elektronik|dienstleistungen-edv|226
Elektronik|Foto|foto|245
Elektronik|Konsolen|konsolen|279
Elektronik|Laptops & Notebooks|notebooks|278
Elektronik|PCs|pcs|228
Elektronik|PC-Zubehör & Software|pc-zubehoer-software|225
Elektronik|Tablets & Reader|tablets-reader|285
Elektronik|TV & Video|tv-video|175
Elektronik|Videospiele|pc-videospiele|227
Elektronik|Weitere Elektronik|sonstiges|168
Familie, Kind & Baby|Familie, Kind & Baby|familie-kind-baby|17
Familie, Kind & Baby|Kinderwagen-Zubehör|kinderwagen-zubehoer|503
Familie, Kind & Baby|Schulbedarf|schulbedarf|526
Familie, Kind & Baby|Spielzeug|spielzeug|23
Familie, Kind & Baby|Baby- & Kinderkleidung|baby-kinderkleidung|22
Familie, Kind & Baby|Kindermöbel|kinderzimmermoebel|20
Familie, Kind & Baby|Baby-Ausstattung & Pflege|babyausstattung|258
Familie, Kind & Baby|Baby- & Kinderschuhe|baby-kinderschuhe|19
Familie, Kind & Baby|Kinderwagen & Buggys|kinderwagen-buggys|25
Familie, Kind & Baby|Babyschalen & Kindersitze|babyschalen-kindersitze|21
Familie, Kind & Baby|Weiteres Familie, Kind & Baby|sonstiges|18
Haustiere|Haustiere|haustiere|130
Haustiere|Hunde|hunde|134
Haustiere|Zubehör|zubehoer|313
Haustiere|Pferde|pferde|139
Haustiere|Katzen|katzen|136
Haustiere|Vögel|vogel|243
Haustiere|Nutztiere|nutztiere|135
Haustiere|Fische|fische|138
Haustiere|Kleintiere|kleintiere|132
Freizeit, Hobby & Nachbarschaft|Freizeit, Hobby & Nachbarschaft|freizeit-nachbarschaft|185
Freizeit, Hobby & Nachbarschaft|Sport & Camping|sport-camping|230
Freizeit, Hobby & Nachbarschaft|Modellbau|modellbau|249
Freizeit, Hobby & Nachbarschaft|Sammeln|sammeln|234
Freizeit, Hobby & Nachbarschaft|Kunst & Antiquitäten|kunst|240
Freizeit, Hobby & Nachbarschaft|Handarbeit, Basteln & Kunsthandwerk|handarbeit-basteln-kunsthandwerk|282
Freizeit, Hobby & Nachbarschaft|Essen & Trinken|essen-trinken|248
Freizeit, Hobby & Nachbarschaft|Trödel|troedel-kistenweise|250
Freizeit, Hobby & Nachbarschaft|Weiteres Freizeit, Hobby & Nachbarschaft|sonstiges|242
Musik, Filme & Bücher|Musik, Filme & Bücher|musik-film-buecher|73
Musik, Filme & Bücher|Musikinstrumente|musikinstrumente|74
Musik, Filme & Bücher|Bücher & Zeitschriften|buecher-zeitschriften|76
Musik, Filme & Bücher|Musik & CDs|musik-cds|78
Musik, Filme & Bücher|Film & DVD|film-dvd|79
Musik, Filme & Bücher|Fachbücher, Schule & Studium|fachbuecher-schule-studium|77
Musik, Filme & Bücher|Comics|comics|284
Musik, Filme & Bücher|Büro & Schreibwaren|buero-schreibwaren|281
Musik, Filme & Bücher|Weitere Musik, Filme & Bücher|sonstiges|75
Eintrittskarten & Tickets|Eintrittskarten & Tickets|eintrittskarten-tickets|231
Eintrittskarten & Tickets|Konzerte|konzerte|255
Eintrittskarten & Tickets|Sport|sport|257
Eintrittskarten & Tickets|Gutscheine|gutscheine|287
Verschenken & Tauschen|Verschenken & Tauschen|zu-verschenken-tauschen|272
Verschenken & Tauschen|Verschenken|zu-verschenken|192
Verschenken & Tauschen|Tauschen|tauschen|273
"""

CATEGORIES = []
for _line in _RAW.strip().splitlines():
    _group, _name, _slug, _id = _line.split("|")
    CATEGORIES.append({"group": _group, "name": _name, "slug": _slug, "id": _id})

BY_ID = {c["id"]: c for c in CATEGORIES}

# Kategorien, bei denen der URL-Versandfilter (+<attr>.versand_s:ja) bekannt ist.
# Für alle anderen wird der Versand am Anzeigen-Label erkannt.
SHIP_ATTR = {"279": "konsolen"}


def by_id(cid):
    return BY_ID.get(str(cid or ""))


def label(cat) -> str:
    return cat["name"] if cat["group"] == cat["name"] else f"{cat['group']} › {cat['name']}"
