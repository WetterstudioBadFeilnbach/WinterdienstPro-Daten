import json
import os
import tempfile

from pathlib import Path
from datetime import datetime, timezone

from dwd_parameter import MESSNETZE

CACHE = (
    Path(__file__).resolve().parents[2]
    / "daten" / "messdaten" / "cache"
)


def cache_pfad(bereich, station_id):

    if bereich not in MESSNETZE:
        raise ValueError("Unbekanntes Messnetz")

    sid = str(station_id).zfill(5)

    if len(sid) != 5 or not sid.isascii() or not sid.isdigit():
        raise ValueError("Ungueltige Stations-ID")

    return CACHE / bereich / f"{sid}.json"


def messwerte_zusammenfuehren(alt, neu):

    from copy import deepcopy

    ergebnis = deepcopy(neu)

    if alt is None:
        return ergebnis

    for name, bisher in alt["messwerte"].items():

        if bisher is None:
            continue

        if bisher.get("plausibel") is not True:
            continue

        aktuell = ergebnis["messwerte"].get(name)

        behalten = (
            aktuell is None
            or aktuell.get("plausibel") is not True
        )

        if not behalten:

            alte_zeit = datetime.fromisoformat(
                bisher["messzeit_utc"]
            )

            neue_zeit = datetime.fromisoformat(
                aktuell["messzeit_utc"]
            )

            behalten = alte_zeit > neue_zeit

        if behalten:

            ergebnis["messwerte"][name] = deepcopy(bisher)

    return ergebnis


def cache_speichern(bereich, station_id, daten, etag=None):

    pfad = cache_pfad(bereich, station_id)
    pfad.parent.mkdir(parents=True, exist_ok=True)

    inhalt = {
        "gespeichert_utc": datetime.now(timezone.utc).isoformat(),
        "etag": etag,
        "daten": daten
    }

    fd, temp = tempfile.mkstemp(
        dir=pfad.parent,
        suffix=".tmp"
    )

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as datei:
            json.dump(
                inhalt,
                datei,
                ensure_ascii=False,
                indent=2,
                allow_nan=False
            )

        os.replace(temp, pfad)

    finally:
        if os.path.exists(temp):
            os.unlink(temp)

    return pfad


def cache_laden(bereich, station_id):

    pfad = cache_pfad(bereich, station_id)

    if not pfad.exists():
        return None

    inhalt = json.loads(
        pfad.read_text(encoding="utf-8")
    )

    jetzt = datetime.now(timezone.utc)

    for messung in inhalt["daten"]["messwerte"].values():

        if messung is None:
            continue

        zeit = datetime.fromisoformat(
            messung["messzeit_utc"]
        )

        alter = (jetzt - zeit).total_seconds() / 60

        messung["alter_minuten"] = round(alter, 1)

        messung["status"] = (
            "Zeit pruefen" if alter < 0
            else "aktuell" if alter <= 60
            else "verzoegert" if alter <= 180
            else "veraltet"
        )

    return inhalt


if __name__ == "__main__":

    from dwd_10min import lade_messnetz

    print("===== DWD CACHE TEST =====")

    daten = lade_messnetz("air_temperature", "02319")

    pfad = cache_speichern(
        "air_temperature", "02319", daten
    )

    print("Gespeichert:", pfad)

    cache = cache_laden("air_temperature", "02319")

    assert cache is not None

    anzahl = 0

    for name, messung in cache["daten"]["messwerte"].items():

        if messung is None:
            print(name, "| Keine Messung")
            continue

        print(
            name,
            "|", messung["wert"],
            messung["einheit"],
            "| Alter:", messung["alter_minuten"], "Min.",
            "|", messung["status"]
        )

        anzahl += 1

    assert anzahl > 0

    print("Messwerte geladen:", anzahl)
    print("CACHE TEST ERFOLGREICH")
