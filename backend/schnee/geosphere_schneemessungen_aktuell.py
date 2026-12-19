from backend.system.cloud_abrufschutz import daten_laden
from backend.schnee.schnee_messwertspeicher import zusammenfuehren
import json
import math
import time
from pathlib import Path
from datetime import datetime, timezone

BASIS = "https://dataset.api.hub.geosphere.at/v1/station/current/tawes-v1-10min"

def laden(url):
    return json.loads(
        daten_laden(url, timeout=90).decode("utf-8")
    )

def main():
    meta = laden(BASIS + "/metadata")

    stationen = {
        str(s["id"]): s
        for s in meta["stations"]
        if s.get("is_active")
    }

    ids = list(stationen)
    ergebnis = {}
    jetzt = datetime.now(timezone.utc)

    for i in range(0, len(ids), 20):
        gruppe = ids[i:i+20]

        daten = laden(
            BASIS + "?parameters=SCHNEE,TL,RR"
            + "&station_ids=" + ",".join(gruppe)
        )

        zeiten = daten["timestamps"]

        for f in daten["features"]:
            p = f["properties"]
            sid = str(p["station"])
            s = stationen[sid]

            def wert(name):
                d = p["parameters"].get(
                    name, {}
                ).get("data", [])
                if not d:
                    return None
                v = d[-1]
                if isinstance(v, (int, float)) and math.isfinite(v):
                    return v
                return None

            hs = wert("SCHNEE")

            if hs is None or hs < 0:
                continue

            messzeit = zeiten[-1]
            dt = datetime.fromisoformat(messzeit)
            alter = (jetzt - dt).total_seconds() / 60

            lon, lat = f["geometry"]["coordinates"]

            ergebnis[sid] = {
                "station_id": sid,
                "name": s["name"],
                "bundesland": s["state"],
                "land": "AT",
                "lat": lat,
                "lon": lon,
                "hoehe_m": s["altitude"],
                "schnee_cm": hs,
                "temperatur_c": wert("TL"),
                "niederschlag_10min_mm": wert("RR"),
                "messzeit_utc": messzeit,
                "alter_minuten": round(alter, 1),
                "aktuell": 0 <= alter <= 60,
                "datentyp": "Messung"
            }

        print("Gruppe", i // 20 + 1, "OK")
        time.sleep(2)

    punkte = list(ergebnis.values())

    ausgabe = {
        "quelle": "GeoSphere Austria - TAWES",
        "abruf_utc": jetzt.isoformat(),
        "aktive_stationen": len(ids),
        "gueltige_schneemessungen": len(punkte),
        "aktuelle_schneemessungen": sum(
            p["aktuell"] for p in punkte
        ),
        "stationen": punkte
    }

    ziel = Path(
        "daten/inversionskompass/"
        "geosphere_schneemessungen_aktuell.json"
    )

    ausgabe = zusammenfuehren(ausgabe, ziel, "AT")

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

    print("Neu abgerufene gueltige Messungen:", ausgabe["messwertspeicher"]["statistik"]["neue_gueltige_messungen"])
    print("Gespeicherte Messstationen:", len(ausgabe["stationen"]))
    print("Aktuelle Messungen:",
          ausgabe["aktuelle_schneemessungen"])
    print("Verzoegert:", ausgabe["verzoegerte_stationen"])
    print("Veraltet:", ausgabe["veraltete_stationen"])
    print("Gespeichert:", ziel)
    print("FERTIG!")

if __name__ == "__main__":
    main()
