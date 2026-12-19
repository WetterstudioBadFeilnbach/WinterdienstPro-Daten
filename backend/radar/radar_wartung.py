import re
import json

from pathlib import Path
from datetime import datetime, timezone

BASIS = Path(__file__).resolve().parents[2]

ROH = BASIS / "daten/radar/roh"
ZIEL = BASIS / "daten/radar/verarbeitet"

AUFBEWAHRUNG = 360
MAX_ALTER = 15


def zeit_lesen(datei):

    name = datei.name

    treffer = re.fullmatch(
        r"raa01-ry_10000-(\d{10})-dwd---bin\.hdf5",
        name
    )

    if treffer:
        return datetime.strptime(
            treffer.group(1), "%y%m%d%H%M"
        ).replace(tzinfo=timezone.utc)

    treffer = re.fullmatch(
        r"(radar|abdeckung)_(\d{8}_\d{4})\.(png|json)",
        name
    )

    if treffer:
        return datetime.strptime(
            treffer.group(2), "%Y%m%d_%H%M"
        ).replace(tzinfo=timezone.utc)

    return None


def wartung(test=True):

    jetzt = datetime.now(timezone.utc)

    gueltig = []

    for datei in ZIEL.glob("radar_*.json"):

        try:
            daten = json.loads(
                datei.read_text(encoding="utf-8")
            )

            zeit = datetime.fromisoformat(
                daten["messzeit_utc"]
            )

            kennung = zeit.astimezone(
                timezone.utc
            ).strftime("%Y%m%d_%H%M")

            if daten["bild"] != f"radar_{kennung}.png":
                continue

            if daten["abdeckung"] != f"abdeckung_{kennung}.png":
                continue

            if not (ZIEL / daten["bild"]).is_file():
                continue

            if not (ZIEL / daten["abdeckung"]).is_file():
                continue

            gueltig.append(zeit)

        except (OSError, ValueError, KeyError, TypeError):
            continue

    if not gueltig:
        raise RuntimeError("Keine vollstaendigen Radaraufnahmen")

    neueste = max(gueltig)

    alter = (
        jetzt - neueste
    ).total_seconds() / 60

    print("Vollstaendige Radaraufnahmen:", len(gueltig))
    print("Neuester Radarstand:", neueste.isoformat())
    print("Datenalter Minuten:", round(alter, 1))

    if not 0 <= alter <= MAX_ALTER:
        raise RuntimeError(
            "Radar nicht aktuell - Bereinigung ausgesetzt"
        )

    anzahl = 0
    bytes_gesamt = 0

    for ordner in (ROH, ZIEL):

        for datei in ordner.iterdir():

            if not datei.is_file():
                continue

            zeit = zeit_lesen(datei)

            if zeit is None:
                continue

            dateialter = (
                jetzt - zeit
            ).total_seconds() / 60

            if dateialter <= AUFBEWAHRUNG:
                continue

            bytes_gesamt += datei.stat().st_size
            anzahl += 1

            if not test:
                datei.unlink()

    print("Modus:", "TEST" if test else "PRODUKTION")
    print("Alte Dateien:", anzahl)
    print("Speicher in MB:", round(bytes_gesamt / 1048576, 2))
    print("RADARWARTUNG ERFOLGREICH")


if __name__ == "__main__":
    wartung(test=True)
