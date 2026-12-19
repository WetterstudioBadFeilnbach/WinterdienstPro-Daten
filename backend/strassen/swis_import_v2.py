import json
import math
import os

from pathlib import Path
from datetime import datetime, timezone
from collections import Counter

BASIS = Path(__file__).resolve().parents[2]
ORDNER = BASIS / "daten" / "strassen" / "swis"


def zahl(wert):

    if not isinstance(wert, (int, float)):
        return None

    if not math.isfinite(wert):
        return None

    if wert <= -1e90 or wert == 2147483647:
        return None

    return wert


def temperatur(wert):

    wert = zahl(wert)

    if wert is None or not 200 <= wert <= 350:
        return None

    return round(wert - 273.15, 2)


def text(wert):

    return wert.strip() if isinstance(wert, str) else ""


def importieren(datei=None, ziel=None):

    if datei is None:
        datei = max(
            ORDNER.glob("swis_korrigiert_*.json"),
            key=lambda p: p.stat().st_mtime
        )
    else:
        datei = Path(datei)

    daten = json.loads(datei.read_text(encoding="utf-8"))

    jetzt = datetime.now(timezone.utc)
    stationen = []
    statistik = Counter()

    def station_speichern(roh, sensor, sensoren, bericht):

        if not roh:
            return

        if sensor:
            sensoren.extend(sensor.values())

        kennung = text(roh.get("shortStationName"))
        name = text(roh.get("stationOrSiteName"))

        lat = zahl(roh.get("latitude"))
        lon = zahl(roh.get("longitude"))

        if not kennung or lat is None or lon is None:
            statistik["unvollstaendig"] += 1
            return

        if not -90 <= lat <= 90 or not -180 <= lon <= 180:
            statistik["koordinatenfehler"] += 1
            return

        try:

            messzeit = datetime(
                *[
                    int(roh[k]) for k in (
                        "year", "month", "day",
                        "hour", "minute"
                    )
                ],
                tzinfo=timezone.utc
            )

        except (ValueError, TypeError, KeyError):

            statistik["zeitfehler"] += 1
            return

        alter = (jetzt - messzeit).total_seconds() / 60

        if alter < 0:
            status = "zeitfehler"
        elif alter <= 30:
            status = "aktuell"
        elif alter <= 60:
            status = "verspaetet"
        else:
            status = "veraltet"

        messwerte = []

        for nummer, s in enumerate(sensoren, 1):

            wasser = zahl(s.get("waterFilmThickness"))

            messwerte.append({
                "sensor": nummer,
                "bufr_index": s.get("bufr_index"),
                "sensorzuordnung_validiert": False,
                "position_code": s.get("positionOfRoadSensors"),
                "fahrbahn_c": temperatur(
                    s.get("roadSurfaceTemperature")
                ),
                "untergrund_c": None,
                "untergrundwerte_c": [
                    temperatur(v)
                    for v in s.get("untergrundwerte", [])
                ],
                "fahrbahnzustand_code": s.get(
                    "roadSurfaceCondition"
                ),
                "wasserfilm_mm": (
                    round(wasser * 1000, 3)
                    if wasser is not None and wasser >= 0
                    else None
                ),
                "qualitaet_geprueft": False
            })

        stationen.append({
            "station_id": kennung,
            "name": name or kennung,
            "lat": lat,
            "lon": lon,
            "hoehe_m": zahl(
                roh.get(
                    "heightOfStationGroundAboveMeanSeaLevel"
                )
            ),
            "lufttemperatur_c": temperatur(
                roh.get("airTemperature")
            ),
            "taupunkt_c": temperatur(
                roh.get("dewpointTemperature")
            ),
            "messzeit_utc": messzeit.isoformat(),
            "alter_minuten": round(alter, 1),
            "status": status,
            "qualitaetscode": roh.get(
                "qualityInformationAwsData"
            ),
            "sensoren": messwerte,
            "quelle": "DWD SWIS",
            "quell_url": bericht["quelle"],
            "datentyp": "Messung",
            "qualitaet_geprueft": False
        })

        statistik[status] += 1

    sensorfelder = {
        "positionOfRoadSensors",
        "roadSurfaceTemperature",
        "roadSubSurfaceTemperature",
        "roadSurfaceCondition",
        "waterFilmThickness"
    }

    for bericht in daten["berichte"]:

        for nachricht in bericht["nachrichten"]:

            roh = {}
            sensor = {}
            aktueller_index = None
            sensoren = []
            gefunden = 0

            for feld in nachricht["felder"]:

                name = feld["parameter"].split("#")[-1]
                werte = feld["werte"]

                if name == "shortStationName":

                    station_speichern(
                        roh, sensor, sensoren, bericht
                    )

                    roh = {}
                    sensor = {}
                    aktueller_index = None
                    sensoren = []
                    gefunden += 1

                if not gefunden:
                    continue

                if name == "subsetNumber":
                    continue

                if len(werte) != 1:
                    if name in sensorfelder:
                        raise ValueError(
                            "Unerwartete Sensorstruktur"
                        )
                    continue

                wert = werte[0]

                if name in sensorfelder:

                    if name == "roadSubSurfaceTemperature":

                        if aktueller_index is None:
                            raise ValueError(
                                "Untergrund ohne Sensorgruppe"
                            )

                        sensor[aktueller_index].setdefault(
                            "untergrundwerte", []
                        ).append(wert)

                    else:

                        teile = feld["parameter"].split("#")

                        if len(teile) != 3 or not teile[1].isdigit():
                            raise ValueError("Ungueltiger BUFR-Index")

                        index = int(teile[1])

                        gruppe = sensor.setdefault(
                            index, {"bufr_index": index}
                        )

                        if name in gruppe:
                            raise ValueError("Doppeltes Sensorfeld")

                        gruppe[name] = wert

                        if name == "positionOfRoadSensors":
                            aktueller_index = index

                else:

                    if name not in roh:
                        roh[name] = wert

            station_speichern(
                roh, sensor, sensoren, bericht
            )

            if gefunden != nachricht["datensaetze"]:
                raise ValueError(
                    "Stationszuordnung unvollstaendig"
                )

    if not stationen:
        raise RuntimeError("Keine Stationen importiert")

    sensoren = [
        s for station in stationen
        for s in station["sensoren"]
    ]

    gueltig = [
        s for s in sensoren
        if s["fahrbahn_c"] is not None
    ]

    ergebnis = {
        "quelle": "DWD SWIS",
        "datentyp": "Messdaten",
        "testbetrieb": True,
        "qualitaet_geprueft": False,
        "erstellt_utc": jetzt.isoformat(),
        "anzahl": len(stationen),
        "statistik": dict(statistik),
        "stationen": stationen
    }

    if ziel is None:
        ziel = ORDNER / (
            "swis_stationen_test_"
            + jetzt.strftime("%Y%m%d_%H%M%S_%f")
            + ".json"
        )
    else:
        ziel = Path(ziel)

    temp = ziel.with_suffix(".tmp")

    temp.write_text(
        json.dumps(
            ergebnis,
            ensure_ascii=False,
            allow_nan=False
        ),
        encoding="utf-8"
    )

    os.replace(temp, ziel)

    print("===== SWIS IMPORTBERICHT =====")
    print("Importierte Stationsdatensaetze:", len(stationen))
    print("Stationskennungen:", len({
        s["station_id"] for s in stationen
    }))
    print("Sensoren insgesamt:", len(sensoren))
    print("Sensoren mit Fahrbahntemperatur:", len(gueltig))

    for status, anzahl in sorted(statistik.items()):
        print(status, ":", anzahl)

    print("Gespeichert:", ziel.name)
    print("===== IMPORT ABGESCHLOSSEN =====")


if __name__ == "__main__":
    importieren()
