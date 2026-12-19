import gzip
import io
import json
import math
import os
import time
import tempfile

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

import ijson

from dwd_synop_sammlung import (
    BASIS,
    abrufen,
    dateien_auswaehlen,
    BegrenzterLeser,
)

QUELLE = "Deutscher Wetterdienst - SYNOP"

HOEHE = (
    "heightOfSensorAboveLocalGroundOrDeckOfMarinePlatform"
)

KENNUNGEN = (
    "wigosIdentifierSeries",
    "wigosIssuerOfIdentifier",
    "wigosIssueNumber",
    "wigosLocalIdentifierCharacter",
)

ZEITFELDER = (
    "year", "month", "day", "hour", "minute"
)


def zahl(wert):
    return (
        isinstance(wert, (int, float))
        and not isinstance(wert, bool)
        and math.isfinite(wert)
    )


def messung(feature, jetzt):

    if not isinstance(feature, dict):
        return None

    geo = feature.get("geometry") or {}

    if geo.get("type") != "Point":
        return None

    koordinaten = geo.get("coordinates", [])

    if len(koordinaten) < 2:
        return None

    lon, lat = koordinaten[:2]

    if not zahl(lat) or not zahl(lon):
        return None

    if not (47 <= lat <= 56 and 5 <= lon <= 16):
        return None

    props = feature.get("properties") or {}

    felder = [
        props[k] for k in sorted(props)
        if isinstance(props[k], dict)
    ]

    kopf = {}

    for feld in felder:
        name = feld.get("shortname")

        if name not in kopf:
            kopf[name] = feld.get("value")

    if any(kopf.get(k) is None for k in KENNUNGEN):
        return None

    kennung = "-".join(
        str(kopf[k]).strip() for k in KENNUNGEN
    )

    try:
        messzeit = datetime(
            *(int(kopf[k]) for k in ZEITFELDER),
            tzinfo=timezone.utc
        )
    except (ValueError, TypeError, KeyError):
        return None

    alter = (jetzt - messzeit).total_seconds()

    if not 0 <= alter <= 5400:
        return None

    werte = {}
    konflikte = set()
    hoehe = None
    tiefe = None
    zeitkontext = False

    def speichern(name, wert):
        if name in werte and werte[name] != wert:
            konflikte.add(name)
        else:
            werte[name] = wert

    for feld in felder:

        name = feld.get("shortname")
        wert = feld.get("value")
        einheit = feld.get("unit")

        if name == HOEHE:
            hoehe = wert
            tiefe = None
            continue

        if name == "depthBelowLandSurface":
            tiefe = wert
            continue

        if name in (
            "timePeriod",
            "timePeriodOrDisplacement",
            "timeSignificance"
        ):
            zeitkontext = True

        if not zahl(wert):
            continue

        if zeitkontext:
            continue

        if einheit == "K" and 193.15 <= wert <= 333.15:

            celsius = round(wert - 273.15, 2)

            if name == "airTemperature":

                if hoehe == 2:
                    speichern("temperatur_2m_c", celsius)

                elif hoehe == 0.05:
                    speichern("temperatur_5cm_c", celsius)

            elif name == "dewpointTemperature" and hoehe == 2:
                speichern("taupunkt_2m_c", celsius)

            elif name == "soilTemperature" and tiefe == 0.05:
                speichern("bodentemperatur_5cm_c", celsius)

        elif (
            name == "relativeHumidity"
            and einheit == "%"
            and hoehe == 2
            and 0 <= wert <= 100
        ):
            speichern("luftfeuchtigkeit_2m_prozent", wert)

    for name in konflikte:
        werte.pop(name, None)

    if not werte:
        return None

    return {
        "wigos": kennung,
        "name": str(
            kopf.get("stationOrSiteName") or ""
        ).strip(),
        "lat": lat,
        "lon": lon,
        "messzeit_utc": messzeit.isoformat(),
        "messwerte": werte,
        "quelle": QUELLE,
    }


def sammeln():

    jetzt = datetime.now(timezone.utc)

    html = abrufen(BASIS).decode("utf-8")
    dateien = dateien_auswaehlen(html)

    if not dateien:
        raise RuntimeError("Keine aktuellen Sammeldateien")

    bestand = {}
    konflikte = set()
    anzahl = 0

    for name in dateien:

        time.sleep(2)

        roh = abrufen(urljoin(BASIS, name))

        with gzip.GzipFile(
            fileobj=io.BytesIO(roh)
        ) as archiv:

            leser = BegrenzterLeser(
                archiv, 256 * 1024 * 1024
            )

            dateianzahl = 0

            for feature in ijson.items(
                leser, "features.item", use_float=True
            ):

                dateianzahl += 1
                anzahl += 1

                if dateianzahl > 50000:
                    raise RuntimeError("Zu viele Meldungen")

                daten = messung(feature, jetzt)

                if daten is None:
                    continue

                for parameter, wert in daten["messwerte"].items():

                    key = (daten["wigos"], parameter)

                    neu = {
                        k: v for k, v in daten.items()
                        if k != "messwerte"
                    }

                    neu["parameter"] = parameter
                    neu["wert"] = wert

                    alt = bestand.get(key)

                    if (
                        alt is None
                        or neu["messzeit_utc"] > alt["messzeit_utc"]
                    ):
                        bestand[key] = neu
                        konflikte.discard(key)

                    elif (
                        neu["messzeit_utc"] == alt["messzeit_utc"]
                        and neu["wert"] != alt["wert"]
                    ):
                        konflikte.add(key)

        print("DATEI:", name, "MELDUNGEN:", dateianzahl)

    for key in konflikte:
        bestand.pop(key, None)

    if not bestand:
        raise RuntimeError("Keine gueltigen Messwerte")

    statistik = Counter(
        x["parameter"] for x in bestand.values()
    )

    stationen = {
        x["wigos"] for x in bestand.values()
    }

    paket = {
        "quelle": QUELLE,
        "erstellt_utc": jetzt.isoformat(),
        "stationen_anzahl": len(stationen),
        "messwerte_anzahl": len(bestand),
        "messwerte": list(bestand.values()),
    }

    ziel = (
        Path(__file__).resolve().parents[2]
        / "daten" / "messdaten"
        / "synop_testbestand.json.gz"
    )

    ziel.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp = tempfile.mkstemp(dir=ziel.parent)
    os.close(fd)

    try:
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            json.dump(
                paket, f,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":")
            )

        os.replace(tmp, ziel)

    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

    print("\n===== SAMMELDATEN ERGEBNIS =====")
    print("Meldungen:", anzahl)
    print("Eindeutige Stationen:", len(stationen))
    print("Gueltige Messwerte:", len(bestand))
    print("Ausgeschlossene Konflikte:", len(konflikte))
    print("Parameter:", dict(statistik))
    print("Dateigroesse:", ziel.stat().st_size)
    print("Testbestand:", ziel)


def test():

    jetzt = datetime(
        2026, 12, 19, 22, 0,
        tzinfo=timezone.utc
    )

    felder = []

    def feld(name, wert, unit=None):
        felder.append({
            "shortname": name,
            "value": wert,
            "unit": unit,
        })

    for k, v in zip(
        KENNUNGEN, (0, 276, 3, "6157")
    ):
        feld(k, v)

    for k, v in zip(
        ZEITFELDER, (2026, 12, 19, 21, 30)
    ):
        feld(k, v)

    feld(HOEHE, 2, "m")
    feld("airTemperature", 279.15, "K")

    feld(HOEHE, 0.05, "m")
    feld("airTemperature", 277.15, "K")

    feld(HOEHE, 2, "m")
    feld("relativeHumidity", 98, "%")
    feld("dewpointTemperature", 278.15, "K")

    feature = {
        "geometry": {
            "type": "Point",
            "coordinates": [8.08, 53.64]
        },
        "properties": {
            f"data_{i:03d}": f
            for i, f in enumerate(felder)
        }
    }

    daten = messung(feature, jetzt)

    assert daten["wigos"] == "0-276-3-6157"
    assert daten["messwerte"]["temperatur_2m_c"] == 6
    assert daten["messwerte"]["temperatur_5cm_c"] == 4
    assert daten["messwerte"]["taupunkt_2m_c"] == 5
    assert daten["messwerte"]["luftfeuchtigkeit_2m_prozent"] == 98

    from datetime import timedelta

    assert messung(
        feature, jetzt + timedelta(hours=3)
    ) is None

    assert messung(
        feature, jetzt - timedelta(hours=1)
    ) is None

    print("STATIONSKENNUNG: OK")
    print("SENSORHOEHEN: OK")
    print("KELVIN UMRECHNUNG: OK")
    print("MESSZEITPRUEFUNG: OK")


if __name__ == "__main__":
    import sys

    test()

    if "--abrufen" in sys.argv:
        sammeln()
