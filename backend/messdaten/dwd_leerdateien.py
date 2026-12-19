import json
import os
import tempfile

from pathlib import Path
from datetime import datetime, timezone

from dwd_parameter import MESSNETZE

CACHE = (
    Path(__file__).resolve().parents[2]
    / "daten" / "messdaten" / "leerdateien"
)


def leerdatei_pfad(bereich, station_id):

    if bereich not in MESSNETZE:
        raise ValueError("Unbekanntes Messnetz")

    sid = str(station_id).zfill(5)

    if len(sid) != 5 or not sid.isascii() or not sid.isdigit():
        raise ValueError("Ungueltige Stations-ID")

    return CACHE / bereich / f"{sid}.json"


def leerdatei_speichern(
    bereich, station_id, etag, last_modified=None
):

    if not isinstance(etag, str) or not etag.strip():
        raise ValueError("Ungueltiger ETag")

    pfad = leerdatei_pfad(bereich, station_id)

    pfad.parent.mkdir(parents=True, exist_ok=True)

    inhalt = {
        "station_id": str(station_id).zfill(5),
        "messnetz": bereich,
        "etag": etag,
        "last_modified": last_modified,
        "status": "keine_messdaten",
        "geprueft_utc": datetime.now(timezone.utc).isoformat()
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


def leerdatei_laden(bereich, station_id):

    pfad = leerdatei_pfad(bereich, station_id)

    try:

        inhalt = json.loads(
            pfad.read_text(encoding="utf-8")
        )

        if not isinstance(inhalt, dict):
            return None

        if inhalt.get("status") != "keine_messdaten":
            return None

        if inhalt.get("messnetz") != bereich:
            return None

        if inhalt.get("station_id") != str(station_id).zfill(5):
            return None

        etag = inhalt.get("etag")

        if not isinstance(etag, str) or not etag.strip():
            return None

        return inhalt

    except (OSError, ValueError):

        return None


def leerdatei_entfernen(bereich, station_id):

    pfad = leerdatei_pfad(bereich, station_id)

    pfad.unlink(missing_ok=True)
