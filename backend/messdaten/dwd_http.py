from urllib.request import Request, urlopen
from urllib.error import HTTPError
from time import monotonic, time
from pathlib import Path
import os
import json
import tempfile

PAUSENDATEI = (
    Path(__file__).resolve().parents[2]
    / "daten/messdaten/dwd_abrufpause.json"
)

def pause_speichern(sekunden):
    PAUSENDATEI.parent.mkdir(parents=True, exist_ok=True)

    fd, temp = tempfile.mkstemp(
        dir=PAUSENDATEI.parent,
        suffix=".tmp"
    )

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(
                {"pause_bis": time() + sekunden},
                f
            )

        os.replace(temp, PAUSENDATEI)

    finally:
        if os.path.exists(temp):
            os.unlink(temp)

def gespeicherte_pause():
    if not PAUSENDATEI.exists():
        return 0

    daten = json.loads(
        PAUSENDATEI.read_text(encoding="utf-8")
    )

    return max(0, float(daten["pause_bis"]) - time())

from threading import Lock
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

_pause_bis = 0.0
_pause_lock = Lock()


if __package__:
    from .dwd_parameter import MESSNETZE
else:
    from dwd_parameter import MESSNETZE

BASIS = (
    "https://opendata.dwd.de/climate_environment/"
    "CDC/observations_germany/climate/10_minutes/"
)


def abrufbegrenzung_verarbeiten(fehler):

    global _pause_bis

    if fehler.code not in (403, 429, 503):
        return

    retry = fehler.headers.get("Retry-After", "")
    pause = 900

    if retry.isdigit():
        pause = max(60, int(retry))
    elif retry:
        try:
            zeit = parsedate_to_datetime(retry)
            pause = max(
                60,
                int((zeit - datetime.now(timezone.utc)).total_seconds())
            )
        except (ValueError, TypeError, OverflowError):
            pass

    if fehler.code == 403:
        pause = max(pause, 86400)

    with _pause_lock:
        _pause_bis = max(
            _pause_bis,
            monotonic() + pause
        )

        pause_speichern(
            max(pause, gespeicherte_pause())
        )

    print(
        f"DWD HTTP {fehler.code}: Abrufpause {pause} Sekunden",
        flush=True
    )


def abrufpause_pruefen():

    with _pause_lock:
        rest = max(
            _pause_bis - monotonic(),
            gespeicherte_pause()
        )

    if rest > 0:
        raise RuntimeError(
            f"DWD Abrufpause aktiv: {rest:.0f} Sekunden"
        )


def lade_zip(bereich, station_id, etag=None):

    abrufpause_pruefen()

    sid = str(station_id).zfill(5)

    if len(sid) != 5 or not sid.isascii() or not sid.isdigit():
        raise ValueError("Ungueltige Stations-ID")

    praefix = MESSNETZE[bereich]["dateipraefix"]

    url = (
        BASIS + bereich + "/now/"
        + f"{praefix}_{sid}_now.zip"
    )

    header = {
        "User-Agent": "WinterdienstPro-WetterstudioAI/0.1.4"
    }

    if etag:
        header["If-None-Match"] = etag

    anfrage = Request(url, headers=header)

    try:

        with urlopen(anfrage, timeout=30) as antwort:

            daten = antwort.read()

            return {
                "status": antwort.status,
                "etag": antwort.headers.get("ETag"),
                "last_modified": antwort.headers.get("Last-Modified"),
                "daten": daten,
                "bytes": len(daten)
            }

    except HTTPError as fehler:

        abrufbegrenzung_verarbeiten(fehler)

        if fehler.code == 304:

            return {
                "status": 304,
                "etag": fehler.headers.get("ETag", etag),
                "last_modified": fehler.headers.get("Last-Modified"),
                "daten": None,
                "bytes": 0
            }

        raise


if __name__ == "__main__":

    print("===== AUTOMATISCHER ETAG TEST =====")

    erster = lade_zip("air_temperature", "02319")

    print("Erster Abruf:", erster["status"])
    print("Download:", erster["bytes"], "Bytes")
    print("ETag:", erster["etag"])

    assert erster["status"] == 200
    assert erster["etag"]
    assert erster["bytes"] > 0

    zweiter = lade_zip(
        "air_temperature",
        "02319",
        erster["etag"]
    )

    print("-----------------------------------")
    print("Zweiter Abruf:", zweiter["status"])
    print("Download:", zweiter["bytes"], "Bytes")

    if zweiter["status"] == 304:
        assert zweiter["bytes"] == 0
        print("DATEI UNVERAENDERT")
        print("ETAG TEST ERFOLGREICH")

    elif zweiter["status"] == 200:
        print("Datei erneut bereitgestellt")
        print("ETAG TEST BITTE WIEDERHOLEN")
