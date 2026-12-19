from backend.schnee.schnee_messwertspeicher import zusammenfuehren
import os
from backend.system.cloud_abrufschutz import daten_laden
import csv
import io
import re
import math
import time
import json
from pathlib import Path
from datetime import datetime, timezone
from collections import Counter

BASIS = "https://opendata.dwd.de/weather/weather_reports/"

ZIEL = Path(
    "daten/inversionskompass/"
    "dwd_schneemessungen_aktuell.json"
)

def laden(url):
    roh = daten_laden(url, timeout=25)

    try:
        return roh.decode("utf-8-sig")
    except UnicodeDecodeError:
        return roh.decode("cp1252", errors="replace")

def zahl(v):
    try:
        x = float(str(v).strip().replace(",", "."))
        return x if math.isfinite(x) else None
    except (ValueError, TypeError):
        return None

def main():

    meta = laden(BASIS + "stationlist_synoptic_germany.csv")
    html = laden(BASIS + "poi/")

    dateien = set(re.findall(
        r'href="([A-Za-z0-9_]+)-BEOB\.csv"',
        html
    ))

    stationen = {}

    for s in csv.DictReader(io.StringIO(meta), delimiter=";"):
        sid = s["Kennung"].strip()

        if not sid:
            continue

        k = sid if sid in dateien else sid.ljust(5, "_")

        if k not in dateien:
            continue

        if k not in stationen:
            stationen[k] = s
        elif (s["snowHeight"].strip()
              and not stationen[k]["snowHeight"].strip()):
            stationen[k] = s

    punkte = []
    fehler = []
    ohne = 0

    print("=== DWD SCHNEEMESSUNGEN ===")
    print("Zugeordnete Stationen:", len(stationen))

    fortschritt = ZIEL.parent / "dwd_schnee_fortschritt.json"
    ZIEL.parent.mkdir(parents=True, exist_ok=True)

    geprueft = {}

    if fortschritt.is_file():
        geprueft = json.loads(
            fortschritt.read_text(encoding="utf-8")
        )

    if not isinstance(geprueft, dict):
        raise RuntimeError("Ungueltiger Schneefortschritt")

    auftraege = sorted(
        stationen.items(),
        key=lambda x: (
            geprueft.get(x[0], ""),
            x[0]
        )
    )

    limit = 80
    auftraege = auftraege[:limit]

    print("Begrenzte Stationsgruppe:", len(auftraege))

    for nr, (k, s) in enumerate(auftraege, 1):

        try:
            text = laden(BASIS + "poi/" + k + "-BEOB.csv")

            geprueft[k] = datetime.now(timezone.utc).isoformat()

            rows = list(csv.reader(
                io.StringIO(text), delimiter=";"
            ))

            if len(rows) < 4:
                raise ValueError("Keine Datenzeilen")

            if "UTC" not in rows[2][1].upper():
                raise ValueError("UTC-Zeitangabe fehlt")

            header = [v.strip() for v in rows[0]]
            idx = header.index("total_snow_depth")

            if rows[1][idx].strip().lower() != "cm":
                raise ValueError("Unerwartete Schneeeinheit")

            tempname = "dry_bulb_temperature_at_2_meter_above_ground"

            tidx = (
                header.index(tempname)
                if tempname in header else None
            )

            messungen = []
            jetzt = datetime.now(timezone.utc)

            for row in rows[3:]:

                if len(row) <= idx:
                    continue

                hs = zahl(row[idx])

                if hs is None or hs < 0:
                    continue

                zeit = datetime.strptime(
                    row[0].strip() + " " + row[1].strip(),
                    "%d.%m.%y %H:%M"
                ).replace(tzinfo=timezone.utc)

                if zeit > jetzt:
                    continue

                temperatur = None

                if tidx is not None and tidx < len(row):
                    temperatur = zahl(row[tidx])

                messungen.append((zeit, hs, temperatur))

            if not messungen:
                ohne += 1
                continue

            zeit, hs, temperatur = max(
                messungen, key=lambda x: x[0]
            )

            lat = zahl(s["Geog_Breite"])
            lon = zahl(s["Geog_Laenge"])
            hoehe = zahl(s["Stationshoehe"])

            if None in (lat, lon, hoehe):
                raise ValueError("Stationsmetadaten fehlen")

            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError("Koordinaten ungueltig")

            punkte.append({
                "station_id": s["Kennung"].strip(),
                "name": s["Stationsname"],
                "land": "DE",
                "lat": lat,
                "lon": lon,
                "hoehe_m": hoehe,
                "schnee_cm": hs,
                "temperatur_c": temperatur,
                "niederschlag_10min_mm": None,
                "messzeit_utc": zeit.isoformat(),
                "alter_minuten": None,
                "aktuell": None,
                "status": None,
                "datentyp": "Messung",
                "dateninhaber": "Deutscher Wetterdienst",
                "sensorangabe": bool(s["snowHeight"].strip())
            })

        except Exception as e:
            fehler.append({
                "station_id": k,
                "fehler": str(e)
            })

        finally:

            if nr % 25 == 0:
                print(
                    "Fortschritt:", nr, "/", len(stationen),
                    "| Messungen:", len(punkte),
                    "| Fehler:", len(fehler),
                    flush=True
                )

            time.sleep(0.5)

    abruf = datetime.now(timezone.utc)
    statuswerte = Counter()

    for p in punkte:

        zeit = datetime.fromisoformat(p["messzeit_utc"])
        alter = (abruf - zeit).total_seconds() / 60

        p["alter_minuten"] = round(alter, 2)

        if alter < 0:
            status = "ungueltig"
        elif alter <= 90:
            status = "aktuell"
        elif alter <= 180:
            status = "verzoegert"
        else:
            status = "veraltet"

        p["status"] = status
        p["aktuell"] = status == "aktuell"

        statuswerte[status] += 1

    ausgabe = {
        "quelle": "Deutscher Wetterdienst - POI",
        "zeitzone": "UTC",
        "abruf_utc": abruf.isoformat(),
        "aktive_stationen": len(stationen),
        "gueltige_schneemessungen": len(punkte),
        "aktuelle_schneemessungen": statuswerte["aktuell"],
        "verzoegerte_stationen": statuswerte["verzoegert"],
        "veraltete_stationen": statuswerte["veraltet"],
        "ungueltige_messzeiten": statuswerte["ungueltig"],
        "mit_schnee": sum(p["schnee_cm"] > 0 for p in punkte),
        "schneefrei": sum(p["schnee_cm"] == 0 for p in punkte),
        "ohne_schneemessung": ohne,
        "fehlerhafte_abrufe": len(fehler),
        "fehler": fehler,
        "stationen": punkte
    }

    print("\n=== DEUTSCHLAND ZUSAMMENFASSUNG ===")
    print("Gepruefte Stationen:", len(stationen))
    print("Gueltige Messungen:", len(punkte))
    print("Mit Schnee:", ausgabe["mit_schnee"])
    print("Schneefrei:", ausgabe["schneefrei"])
    print("Ohne Schneemessung:", ohne)
    print("Aktuell:", statuswerte["aktuell"])
    print("Verzoegert:", statuswerte["verzoegert"])
    print("Veraltet:", statuswerte["veraltet"])
    print("Ungueltig:", statuswerte["ungueltig"])
    print("Fehlerhafte Abrufe:", len(fehler))

    if not punkte:
        raise RuntimeError("Keine gueltigen Schneemessungen")

    if not statuswerte["aktuell"]:
        print(
            "WARNUNG: Keine aktuellen DWD-Schneemessungen. "
            "Vorhandene Messungen bleiben als verzoegert "
            "oder veraltet gekennzeichnet.",
            flush=True
        )

    if len(fehler) > len(auftraege) * 0.1:
        raise RuntimeError("Zu viele Abruffehler")

    ZIEL.parent.mkdir(parents=True, exist_ok=True)

    ausgabe = zusammenfuehren(ausgabe, ZIEL, "DE")

    temp_fortschritt = fortschritt.with_suffix(".tmp")

    temp_fortschritt.write_text(
        json.dumps(geprueft, allow_nan=False),
        encoding="utf-8"
    )

    temp_fortschritt.replace(fortschritt)

    temp = ZIEL.with_suffix(".json.tmp")

    temp.write_text(
        json.dumps(
            ausgabe,
            ensure_ascii=False,
            indent=2,
            allow_nan=False
        ),
        encoding="utf-8"
    )

    temp.replace(ZIEL)

    print("Gespeichert:", ZIEL)
    print("FERTIG!")

if __name__ == "__main__":
    main()
