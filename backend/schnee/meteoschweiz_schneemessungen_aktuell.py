from backend.system.cloud_abrufschutz import daten_laden
from backend.schnee.schnee_messwertspeicher import zusammenfuehren
import csv
import io
import json
import math
import time
from pathlib import Path
from datetime import datetime, timezone

BASIS = "https://data.geo.admin.ch/ch.meteoschweiz.ogd-smn"

def laden(url):
    roh = daten_laden(url, timeout=60)

    try:
        text = roh.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = roh.decode("cp1252")

    return list(csv.DictReader(
        io.StringIO(text), delimiter=";"
    ))

def zahl(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (ValueError, TypeError):
        return None

def main():
    inventar = laden(
        BASIS + "/ogd-smn_meta_datainventory.csv"
    )

    meta = laden(
        BASIS + "/ogd-smn_meta_stations.csv"
    )

    stationen = {
        s["station_abbr"]: s for s in meta
    }

    ids = sorted({
        s["station_abbr"]
        for s in inventar
        if s["parameter_shortname"] == "htoauts0"
        and not s["data_till"].strip()
    })

    punkte = []
    fehler = []
    ohne_schnee = 0

    print("Aktive Stationen:", len(ids))

    for sid in ids:
        try:
            k = sid.lower()

            daten = laden(
                BASIS + "/" + k
                + "/ogd-smn_" + k + "_t_now.csv"
            )

            if not daten:
                ohne_schnee += 1
                continue

            m = max(
                daten,
                key=lambda r: datetime.strptime(
                    r["reference_timestamp"],
                    "%d.%m.%Y %H:%M"
                )
            )

            hs = zahl(m.get("htoauts0"))

            if hs is None or hs < 0:
                ohne_schnee += 1
                continue

            s = stationen[sid]

            lat = zahl(s["station_coordinates_wgs84_lat"])
            lon = zahl(s["station_coordinates_wgs84_lon"])
            hoehe = zahl(s["station_height_masl"])

            if lat is None or lon is None or hoehe is None:
                raise ValueError("Stationsmetadaten fehlen")

            punkte.append({
                "station_id": sid,
                "name": s["station_name"],
                "kanton": s["station_canton"],
                "land": "CH",
                "lat": lat,
                "lon": lon,
                "hoehe_m": hoehe,
                "schnee_cm": hs,
                "temperatur_c": zahl(m.get("tre200s0")),
                "niederschlag_10min_mm": zahl(
                    m.get("rre150z0")
                ),
                "messzeit_original": m["reference_timestamp"],
                "messzeit_utc": None,
                "alter_minuten": None,
                "aktuell": None,
                "datentyp": "Messung",
                "dateninhaber": s.get("station_dataowner")
            })

            print(sid, "|", s["station_name"],
                  "|", hs, "cm | OK")

        except Exception as e:
            fehler.append({
                "station_id": sid,
                "fehler": str(e)
            })
            print("FEHLER", sid, ":", e)

        finally:
            time.sleep(1)

    abruf = datetime.now(timezone.utc)

    aktuell_anzahl = 0
    verzoegert_anzahl = 0
    veraltet_anzahl = 0
    ungueltig_anzahl = 0

    for p in punkte:
        try:
            messzeit = datetime.strptime(
                p["messzeit_original"],
                "%d.%m.%Y %H:%M"
            ).replace(tzinfo=timezone.utc)

            alter = (
                abruf - messzeit
            ).total_seconds() / 60

            p["messzeit_utc"] = messzeit.isoformat()
            p["alter_minuten"] = round(alter, 2)

            if alter < 0:
                p["aktuell"] = False
                p["status"] = "ungueltig"
                ungueltig_anzahl += 1

            elif alter <= 30:
                p["aktuell"] = True
                p["status"] = "aktuell"
                aktuell_anzahl += 1

            elif alter <= 60:
                p["aktuell"] = False
                p["status"] = "verzoegert"
                verzoegert_anzahl += 1

            else:
                p["aktuell"] = False
                p["status"] = "veraltet"
                veraltet_anzahl += 1

        except (ValueError, TypeError, KeyError):
            p["messzeit_utc"] = None
            p["alter_minuten"] = None
            p["aktuell"] = False
            p["status"] = "ungueltig"
            ungueltig_anzahl += 1

    ausgabe = {
        "zeitzone": "UTC",
        "aktuelle_stationen": aktuell_anzahl,
        "verzoegerte_stationen": verzoegert_anzahl,
        "veraltete_stationen": veraltet_anzahl,
        "ungueltige_messzeiten": ungueltig_anzahl,
        "quelle": "MeteoSchweiz - SwissMetNet",
        "abruf_utc": abruf.isoformat(),
        "aktive_stationen": len(ids),
        "gueltige_schneemessungen": len(punkte),
        "ohne_schneemessung": ohne_schnee,
        "fehlerhafte_abrufe": len(fehler),
        "fehler": fehler,
        "hinweis": "Messzeiten UTC. Aktualitaet zum Abrufzeitpunkt.",
        "stationen": punkte
    }

    if not punkte:
        raise RuntimeError("Keine gueltigen Messungen")

    ziel = Path(
        "daten/inversionskompass/"
        "meteoschweiz_schneemessungen_aktuell.json"
    )

    ausgabe = zusammenfuehren(ausgabe, ziel, "CH")

    ziel.parent.mkdir(parents=True, exist_ok=True)
    temp = ziel.with_suffix(".tmp")

    temp.write_text(
        json.dumps(
            ausgabe,
            ensure_ascii=False,
            indent=2,
            allow_nan=False
        ),
        encoding="utf-8"
    )

    temp.replace(ziel)

    print("\n=== ZUSAMMENFASSUNG ===")
    print("Neu abgerufene gueltige Messungen:", ausgabe["messwertspeicher"]["statistik"]["neue_gueltige_messungen"])
    print("Gespeicherte Messstationen:", len(ausgabe["stationen"]))
    print("Ohne neue Schneemessung:", ohne_schnee)
    print("Fehlerhafte Abrufe:", len(fehler))
    print("Gespeichert:", ziel)
    print("Aktuell:", ausgabe["aktuelle_stationen"])
    print("Verzoegert:", ausgabe["verzoegerte_stationen"])
    print("Veraltet:", ausgabe["veraltete_stationen"])
    print("Ungueltige Messzeiten:", ungueltig_anzahl)
    print("FERTIG!")

if __name__ == "__main__":
    main()
