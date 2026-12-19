import os
import csv
import io
import math
import zipfile
import subprocess
from dwd_qualitaet import pruefe_messwert

from datetime import datetime, timezone

from dwd_parameter import (
    MESSNETZE,
    QUALITAET,
    DWD_FEHLWERT,
    DWD_QUELLE,
    DWD_LIZENZ
)

BASIS = (
    "https://opendata.dwd.de/climate_environment/"
    "CDC/observations_germany/climate/10_minutes/"
)


def lade_messnetz(bereich, station_id, zip_daten=None):

    station_id = str(station_id).zfill(5)

    netz = MESSNETZE[bereich]
    praefix = netz["dateipraefix"]

    url = (
        BASIS + bereich + "/now/"
        + f"{praefix}_{station_id}_now.zip"
    )

    if zip_daten is None:
        daten = subprocess.check_output([
            ("curl.exe" if os.name == "nt" else "curl"), "--fail", "--silent",
            "--show-error", "--max-time", "30",
            "--retry", "1", url
        ], timeout=90)
    else:
        daten = zip_daten

    with zipfile.ZipFile(io.BytesIO(daten)) as archiv:

        produkte = [
            n for n in archiv.namelist()
            if n.startswith("produkt_") and n.endswith(".txt")
        ]

        if len(produkte) != 1:
            raise RuntimeError("Produktdatei nicht eindeutig")

        text = archiv.read(produkte[0]).decode("latin-1")

    reader = csv.DictReader(
        io.StringIO(text),
        delimiter=";"
    )

    spalten = {
        name.strip()
        for name in (reader.fieldnames or [])
    }

    pflicht = {
        "STATIONS_ID",
        "MESS_DATUM",
        "QN"
    }

    if not pflicht.issubset(spalten):
        raise RuntimeError("DWD Pflichtspalten fehlen")

    if not set(netz["parameter"]).intersection(spalten):
        raise RuntimeError("Keine bekannten Messparameter")

    gueltige_zeilen = 0

    messwerte = {
        name: None
        for name, einheit in netz["parameter"].values()
    }

    jetzt = datetime.now(timezone.utc)

    for roh in reader:

        zeile = {
            k.strip(): (v or "").strip()
            for k, v in roh.items()
            if k is not None
        }

        if zeile.get("STATIONS_ID", "").zfill(5) != station_id:
            continue

        try:
            zeit = datetime.strptime(
                zeile["MESS_DATUM"],
                "%Y%m%d%H%M"
            ).replace(tzinfo=timezone.utc)

        except (ValueError, KeyError):
            continue

        if zeit > jetzt:
            continue

        gueltige_zeilen += 1

        try:
            qn = int(zeile.get("QN", ""))
        except ValueError:
            qn = None

        for code, (name, einheit) in netz["parameter"].items():

            try:
                wert = float(zeile.get(code, ""))
            except ValueError:
                continue

            if not math.isfinite(wert):
                continue

            if wert == DWD_FEHLWERT:
                continue

            bisher = messwerte[name]

            if bisher is not None:
                if zeit <= datetime.fromisoformat(
                    bisher["messzeit_utc"]
                ):
                    continue

            alter = (jetzt - zeit).total_seconds() / 60

            status = (
                "aktuell" if alter <= 60
                else "verzoegert" if alter <= 180
                else "veraltet"
            )

            plausibel, pruefgrund = pruefe_messwert(name, wert, qn)

            messwerte[name] = {
                "wert": wert,
                "plausibel": plausibel,
                "pruefgrund": pruefgrund,
                "einheit": einheit,
                "dwd_parameter": code,
                "messzeit_utc": zeit.isoformat(),
                "alter_minuten": round(alter, 1),
                "status": status,
                "qn": qn,
                "qualitaet": QUALITAET.get(
                    qn, "Unbekannt"
                ),
                "qualitaetspruefung_abgeschlossen": False
            }

    if gueltige_zeilen == 0:
        raise RuntimeError(
            "Keine gueltigen Stationszeilen vorhanden"
        )

    return {
        "station_id": station_id,
        "messnetz": bereich,
        "quelle": DWD_QUELLE,
        "lizenz": DWD_LIZENZ,
        "messwerte": messwerte
    }


if __name__ == "__main__":

    print("===== DWD 10-MINUTEN TEST =====")

    daten = lade_messnetz(
        "air_temperature", "02319"
    )

    print("STATION: Holzkirchen")

    for name, messung in daten["messwerte"].items():

        if messung is None:
            print(name, "| Keine Messung")
            continue

        print(
            name,
            "|", messung["wert"],
            messung["einheit"],
            "| Alter:", messung["alter_minuten"], "Min.",
            "| QN:", messung["qn"],
            "|", messung["status"]
        )

    print("===== TEST ABGESCHLOSSEN =====")
