import json
import os
import tempfile

from pathlib import Path
from datetime import datetime, timezone

from dwd_parameter import MESSNETZE
from dwd_verzeichnis import lade_verzeichnis

PFAD = (
    Path(__file__).resolve().parents[2]
    / "daten" / "messdaten"
    / "dwd_verzeichnis.json"
)


def verzeichnis_speichern(daten):

    PFAD.parent.mkdir(parents=True, exist_ok=True)

    fd, temp = tempfile.mkstemp(
        dir=PFAD.parent,
        suffix=".tmp"
    )

    try:

        with os.fdopen(fd, "w", encoding="utf-8") as datei:

            json.dump(
                daten,
                datei,
                ensure_ascii=False,
                indent=2,
                allow_nan=False
            )

        os.replace(temp, PFAD)

    finally:

        if os.path.exists(temp):
            os.unlink(temp)


def verzeichnis_laden():

    if not PFAD.exists():
        return None

    return json.loads(
        PFAD.read_text(encoding="utf-8")
    )


def verzeichnis_erfassen():

    messnetze = {}

    for bereich in MESSNETZE:

        dateien = lade_verzeichnis(bereich)

        messnetze[bereich] = dateien

        print(
            bereich,
            "| Dateien:", len(dateien),
            "| OK"
        )

    gesamt = sum(
        len(dateien)
        for dateien in messnetze.values()
    )

    daten = {
        "abruf_utc": datetime.now(timezone.utc).isoformat(),
        "anzahl_messnetze": len(messnetze),
        "anzahl_dateien": gesamt,
        "messnetze": messnetze
    }

    return daten


if __name__ == "__main__":

    print("===== DWD VERZEICHNIS CACHE =====")

    daten = verzeichnis_erfassen()

    verzeichnis_speichern(daten)

    cache = verzeichnis_laden()

    assert cache == daten

    print("-----------------------------------")
    print("Messnetze:", cache["anzahl_messnetze"])
    print("Dateien:", cache["anzahl_dateien"])
    print("Gespeichert:", PFAD)
    print("Dateigroesse:", round(PFAD.stat().st_size / 1024, 1), "KB")
    print("VERZEICHNIS CACHE TEST ERFOLGREICH")
