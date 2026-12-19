import json
import math
from pathlib import Path
from datetime import datetime, timezone
from collections import Counter

BASIS = Path("daten/inversionskompass")

ZIEL = BASIS / "schneemessungen_alpenraum_aktuell.json"

QUELLEN = {
    "DE": ("dwd_schneemessungen_aktuell.json", 90, 180),
    "AT": ("geosphere_schneemessungen_aktuell.json", 30, 60),
    "CH": ("meteoschweiz_schneemessungen_aktuell.json", 30, 60)
}

def main():

    jetzt = datetime.now(timezone.utc)

    stationen = {}
    statistik = {}
    fehler = []
    quelleninfo = {}
    doppelt = 0

    print("=== SCHNEEMESSUNGEN ALPENRAUM ===")

    for land, (datei, grenze1, grenze2) in QUELLEN.items():

        pfad = BASIS / datei

        daten = json.loads(
            pfad.read_text(encoding="utf-8-sig")
        )

        if not daten.get("stationen"):
            raise RuntimeError(
                "Keine Stationsdaten fuer " + land
            )

        quelleninfo[land] = {
            "quelle": daten.get("quelle"),
            "abruf_utc": daten.get("abruf_utc"),
            "aktuell_bis_minuten": grenze1,
            "verzoegert_bis_minuten": grenze2
        }

        for s in daten["stationen"]:

            try:

                sid = str(s.get("station_id") or "").strip()

                if not sid:
                    raise ValueError("Stationskennung fehlt")

                if s.get("land") != land:
                    raise ValueError("Laenderkennung falsch")

                uid = land + "_" + sid

                lat = float(s["lat"])
                lon = float(s["lon"])
                hoehe = float(s["hoehe_m"])
                schnee = float(s["schnee_cm"])

                if not all(math.isfinite(x) for x in
                           (lat, lon, hoehe, schnee)):
                    raise ValueError("Ungueltige Zahlenwerte")

                if not (45 <= lat <= 56 and 5 <= lon <= 18):
                    raise ValueError("Koordinaten ausserhalb Gebiet")

                if schnee < 0:
                    raise ValueError("Negative Schneehoehe")

                zeit = datetime.fromisoformat(
                    s["messzeit_utc"].replace("Z", "+00:00")
                )

                if zeit.utcoffset() is None:
                    raise ValueError("Zeitzone fehlt")

                zeit = zeit.astimezone(timezone.utc)

                alter = (jetzt - zeit).total_seconds() / 60

                if alter < 0:
                    raise ValueError("Messzeit in der Zukunft")
                elif alter <= grenze1:
                    status = "aktuell"
                elif alter <= grenze2:
                    status = "verzoegert"
                else:
                    status = "veraltet"

                punkt = {
                    "uid": uid,
                    "station_id": sid,
                    "name": s["name"],
                    "land": land,
                    "region": s.get("bundesland") or s.get("kanton"),
                    "lat": lat,
                    "lon": lon,
                    "hoehe_m": hoehe,
                    "schnee_cm": schnee,
                    "temperatur_c": s.get("temperatur_c"),
                    "niederschlag_10min_mm": s.get("niederschlag_10min_mm"),
                    "messzeit_utc": zeit.isoformat(),
                    "alter_minuten": round(alter, 2),
                    "aktuell": status == "aktuell",
                    "status": status,
                    "datentyp": "Messung",
                    "quelle": daten.get("quelle"),
                    "dateninhaber": s.get("dateninhaber") or daten.get("quelle")
                }

                if uid in stationen:

                    doppelt += 1

                    bisher = datetime.fromisoformat(
                        stationen[uid]["messzeit_utc"]
                    )

                    if bisher >= zeit:
                        continue

                stationen[uid] = punkt

            except (ValueError, KeyError, TypeError, AttributeError) as e:

                fehler.append({
                    "land": land,
                    "station_id": s.get("station_id"),
                    "fehler": str(e)
                })

        punkte_land = [
            p for p in stationen.values()
            if p["land"] == land
        ]

        if not punkte_land:
            raise RuntimeError("Keine gueltigen Werte fuer " + land)

        status_land = Counter(
            p["status"] for p in punkte_land
        )

        statistik[land] = {
            "gesamt": len(punkte_land),
            "aktuell": status_land["aktuell"],
            "verzoegert": status_land["verzoegert"],
            "veraltet": status_land["veraltet"],
            "mit_schnee": sum(
                p["schnee_cm"] > 0 for p in punkte_land
            ),
            "schneefrei": sum(
                p["schnee_cm"] == 0 for p in punkte_land
            )
        }

        print("\n---", land, "---")

        for key, wert in statistik[land].items():
            print(key, ":", wert)

    punkte = sorted(
        stationen.values(),
        key=lambda p: p["uid"]
    )

    status = Counter(p["status"] for p in punkte)

    ausgabe = {
        "projekt": "WetterstudioAI Inversionskompass",
        "gebiet": "Deutschland Oesterreich Schweiz",
        "erstellt_utc": jetzt.isoformat(),
        "zeitzone": "UTC",
        "quellen": quelleninfo,
        "stationen_gesamt": len(punkte),
        "aktuell": status["aktuell"],
        "verzoegert": status["verzoegert"],
        "veraltet": status["veraltet"],
        "mit_schnee": sum(
            p["schnee_cm"] > 0 for p in punkte
        ),
        "schneefrei": sum(
            p["schnee_cm"] == 0 for p in punkte
        ),
        "doppelte_stationen": doppelt,
        "fehleranzahl": len(fehler),
        "statistik_laender": statistik,
        "fehler": fehler,
        "stationen": punkte
    }

    print("\n=== GESAMT AUSWERTUNG ===")
    print("Stationen gesamt:", len(punkte))
    print("Aktuell:", status["aktuell"])
    print("Verzoegert:", status["verzoegert"])
    print("Veraltet:", status["veraltet"])
    print("Mit Schnee:", ausgabe["mit_schnee"])
    print("Schneefrei:", ausgabe["schneefrei"])
    print("Doppelte Stationen:", doppelt)
    print("Fehler:", len(fehler))

    if not status["aktuell"]:
        raise RuntimeError("Keine aktuellen Messungen vorhanden")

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

    print("\nGespeichert:", ZIEL)
    print("ZUSAMMENFUEHRUNG ERFOLGREICH!")

if __name__ == "__main__":
    main()
