import csv
import io
import json
import math
import re
import time
import os

if os.name == "nt":
    import msvcrt
else:
    import fcntl

    class _Dateisperre:
        LK_NBLCK = 1
        LK_UNLCK = 2

        @staticmethod
        def locking(fd, mode, length):
            if mode == _Dateisperre.LK_NBLCK:
                fcntl.lockf(
                    fd,
                    fcntl.LOCK_EX | fcntl.LOCK_NB,
                    length
                )
            elif mode == _Dateisperre.LK_UNLCK:
                fcntl.lockf(
                    fd,
                    fcntl.LOCK_UN,
                    length
                )
            else:
                raise ValueError("Unbekannter Sperrmodus")

    msvcrt = _Dateisperre()

import traceback
import httpx

from pathlib import Path
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from collections import Counter

VERSION = "0.1.0"
BASIS = Path(__file__).resolve().parents[2]
ORDNER = BASIS / "daten/messdaten/sichtweite"
DATEI = ORDNER / "sichtweiten_aktuell.json"

DWD = "https://opendata.dwd.de/weather/weather_reports/"
CDC = (
    "https://opendata.dwd.de/climate_environment/"
    "CDC/observations_germany/climate/hourly/visibility/recent/"
)


from backend.messdaten.dwd_http import (
    abrufpause_pruefen,
    pause_speichern,
    gespeicherte_pause
)

ABRUFPAUSE = False
ANFRAGEN = 0


def geschuetzt_get(abruf, *args, **kwargs):
    global ABRUFPAUSE, ANFRAGEN

    if ABRUFPAUSE:
        raise RuntimeError("DWD Abrufpause aktiv")

    if ANFRAGEN >= 100:
        raise RuntimeError("Abrufkontingent erreicht")

    abrufpause_pruefen()

    ANFRAGEN += 1
    time.sleep(1)

    antwort = abruf(*args, **kwargs)

    if antwort.status_code in (403, 429, 503):
        ABRUFPAUSE = True

        from email.utils import parsedate_to_datetime

        retry = antwort.headers.get("Retry-After", "")
        pause = 3600

        if retry.isdigit():
            pause = max(60, int(retry))
        elif retry:
            try:
                pause = max(
                    60,
                    int(parsedate_to_datetime(retry).timestamp() - time.time())
                )
            except (ValueError, TypeError, OverflowError):
                pass

        if antwort.status_code == 403:
            pause = max(pause, 86400)

        pause_speichern(max(pause, gespeicherte_pause()))

        print(
            "DWD ABRUFSTOPP:",
            antwort.status_code,
            "Retry-After:",
            antwort.headers.get("Retry-After")
        )
        antwort.raise_for_status()

    return antwort


def status_berechnen(zeit, jetzt):

    alter = (jetzt - zeit).total_seconds() / 60

    if alter < 0:
        status = "zeitfehler"
    elif alter <= 90:
        status = "aktuell"
    elif alter <= 180:
        status = "verzoegert"
    else:
        status = "veraltet"

    return status, round(alter, 1)


def stationen_laden():

    with httpx.Client(timeout=45, follow_redirects=True) as client:

        r = geschuetzt_get(client.get,
            CDC + "VV_Stundenwerte_Beschreibung_Stationen.txt"
        )
        r.raise_for_status()

        ids = set()

        for zeile in r.content.decode("latin-1").splitlines():

            teile = zeile.split()

            if (
                teile and teile[0].isdigit()
                and re.search(
                    r"\s+Bayern(?:\s+Frei)?\s*$", zeile
                )
            ):
                ids.add(int(teile[0]))

        r = geschuetzt_get(client.get, CDC)
        r.raise_for_status()

        ids &= {
            int(x) for x in re.findall(
                r"stundenwerte_VV_(\d+)_akt\.zip", r.text
            )
        }

        if not ids:
            raise RuntimeError("Keine Archivstationen gefunden")

        r = geschuetzt_get(client.get, DWD + "stationlist_synoptic_germany.csv")
        r.raise_for_status()

        leser = csv.DictReader(
            io.StringIO(r.content.decode("utf-8-sig")),
            delimiter=";"
        )

        stationen = {}

        for s in leser:

            sid = s.get("#ID", "").strip()
            kennung = s.get("Kennung", "").strip()

            if not sid.isdigit() or int(sid) not in ids:
                continue

            if not re.fullmatch(r"[A-Za-z0-9_]+", kennung):
                continue

            station = {
                "dwd_id": int(sid),
                "kennung": kennung,
                "name": s["Stationsname"].strip(),
                "lat": float(s["Geog_Breite"]),
                "lon": float(s["Geog_Laenge"]),
                "hoehe_m": float(s["Stationshoehe"])
            }

            if not (
                -90 <= station["lat"] <= 90
                and -180 <= station["lon"] <= 180
                and math.isfinite(station["hoehe_m"])
            ):
                raise ValueError("Ungueltige Stationskoordinaten")

            if kennung in stationen:
                if stationen[kennung] != station:
                    raise ValueError(
                        "Widerspruechliche Station: " + kennung
                    )

            stationen[kennung] = station

        if not stationen:
            raise RuntimeError("Keine Stationszuordnungen")

        return list(stationen.values()), len(ids)


def messwerte_lesen(text, kennung, jetzt):

    zeilen = list(csv.reader(
        io.StringIO(text), delimiter=";"
    ))

    if len(zeilen) < 4:
        raise ValueError("Unvollstaendige POI-Datei")

    if zeilen[1][0].strip() != kennung:
        raise ValueError("Stationskennung stimmt nicht")

    spalte = zeilen[0].index("horizontal_visibility")

    if zeilen[1][spalte].strip() != "km":
        raise ValueError("Unbekannte Sichtweiteneinheit")

    werte = {}

    for z in zeilen[3:]:

        if len(z) <= spalte:
            continue

        try:

            t = datetime.strptime(
                z[0] + " " + z[1],
                "%d.%m.%y %H:%M"
            ).replace(tzinfo=timezone.utc)

            v = float(z[spalte].replace(",", ".")) * 1000

        except ValueError:
            continue

        if not math.isfinite(v) or v < 0 or t > jetzt:
            continue

        if t in werte and werte[t] != v:
            raise ValueError("Widerspruechlicher Messwert")

        werte[t] = v

    if not werte:
        raise ValueError("Keine gueltigen Sichtweiten")

    return [
        {
            "zeit": t.isoformat(),
            "sichtweite_m": round(v, 1)
        }
        for t, v in sorted(werte.items())
    ]


def station_abrufen(station):

    d = dict(station)

    d.update({
        "quelle": "DWD POI",
        "datentyp": "messung",
        "sichtweite_m": None,
        "zeit": None,
        "alter_min": None,
        "status": "nicht_verfuegbar",
        "historie": [],
        "fehler": None,
        "strassenabschnitt_repraesentativ": False,
        "einsatzfreigabe": False
    })

    try:

        r = geschuetzt_get(httpx.get,
            DWD + "poi/" + d["kennung"] + "-BEOB.csv",
            timeout=30,
            follow_redirects=True
        )

        r.raise_for_status()

        jetzt = datetime.now(timezone.utc)

        historie = messwerte_lesen(
            r.content.decode("utf-8-sig"),
            d["kennung"],
            jetzt
        )

        letzter = historie[-1]

        status, alter = status_berechnen(
            datetime.fromisoformat(letzter["zeit"]),
            jetzt
        )

        d.update(letzter)

        d.update({
            "status": status,
            "alter_min": alter,
            "historie": historie
        })

    except Exception as e:
        d["fehler"] = str(e)[:250]

    return d


def aktualisieren():

    stationen, archivanzahl = stationen_laden()

    with ThreadPoolExecutor(max_workers=1) as pool:
        daten = list(pool.map(station_abrufen, stationen))

    statistik = Counter(d["status"] for d in daten)

    ergebnis = {
        "version": VERSION,
        "quelle": "Deutscher Wetterdienst - POI",
        "datentyp": "stationsmessungen",
        "region": "Bayern",
        "abruf_utc": datetime.now(timezone.utc).isoformat(),
        "archivstationen": archivanzahl,
        "stationsanzahl": len(daten),
        "statistik": dict(statistik),
        "stationen": daten,
        "einsatzfreigabe": False,
        "amtliche_warnung": False,
        "hinweis": (
            "Punktuelle Stationsmessungen. "
            "Keine flaechenhafte Sichtweitenmessung."
        )
    }

    temp = DATEI.with_suffix(".json.part")

    temp.write_text(
        json.dumps(
            ergebnis, ensure_ascii=False,
            indent=2, allow_nan=False
        ),
        encoding="utf-8"
    )

    temp.replace(DATEI)

    print("Stationen:", len(daten))
    print("Statistik:", dict(statistik))

    if not statistik["aktuell"]:
        raise RuntimeError("Keine aktuellen Sichtweiten")

    return ergebnis


def dauerbetrieb():

    ORDNER.mkdir(parents=True, exist_ok=True)

    with (ORDNER / "sichtweite.lock").open("a+b") as sperre:

        sperre.seek(0, 2)

        if sperre.tell() == 0:
            sperre.write(b"0")
            sperre.flush()

        sperre.seek(0)

        try:
            msvcrt.locking(
                sperre.fileno(), msvcrt.LK_NBLCK, 1
            )
        except OSError:
            print("Import laeuft bereits")
            return

        try:
            aktualisieren()
        finally:
            sperre.seek(0)
            msvcrt.locking(
                sperre.fileno(), msvcrt.LK_UNLCK, 1
            )


if __name__ == "__main__":

    import sys
    from contextlib import redirect_stdout, redirect_stderr

    logs = BASIS / "logs/messdaten"
    logs.mkdir(parents=True, exist_ok=True)

    logdatei = logs / (
        "sichtweite_" + datetime.now().strftime("%Y-%m-%d")
        + ".log"
    )

    with logdatei.open(
        "a", encoding="utf-8", buffering=1
    ) as log:

        with redirect_stdout(log), redirect_stderr(log):

            print("START:", datetime.now().astimezone().isoformat())
            start = time.monotonic()

            try:
                dauerbetrieb()
                print("SICHTWEITENIMPORT ERFOLGREICH")

            except Exception:
                traceback.print_exc()
                sys.exit(1)

            finally:
                print("DAUER:", round(time.monotonic() - start, 1))
                print("ENDE:", datetime.now().astimezone().isoformat())
