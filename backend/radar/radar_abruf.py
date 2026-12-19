from backend.system.cloud_abrufschutz import geschuetzt_get
import re
import os
import h5py
import httpx

from pathlib import Path
from datetime import datetime, timezone

BASIS = Path(__file__).resolve().parents[2]
ROH = BASIS / "daten/radar/roh"

URL = "https://opendata.dwd.de/weather/radar/radolan/ry/"

MUSTER = r"raa01-ry_10000-(\d{10})-dwd---bin\.hdf5"


def pruefen(datei):

    with h5py.File(datei, "r") as radar:

        raster = radar["dataset1/data1/data"]
        meta = radar["dataset1/data1/what"].attrs

        if raster.shape != (1200, 1100):
            raise ValueError("Unerwartete Rastergroesse")

        if meta["quantity"] != b"RATE":
            raise ValueError("Unerwartetes Radarprodukt")

        for feld in ("gain", "offset", "nodata", "undetect"):
            float(meta[feld])

        raster[:]


def abrufen():

    ROH.mkdir(parents=True, exist_ok=True)

    jetzt = datetime.now(timezone.utc)

    with httpx.Client(
        timeout=45,
        follow_redirects=True
    ) as client:

        antwort = geschuetzt_get(client.get, URL)
        antwort.raise_for_status()

        dateien = {}

        for treffer in re.finditer(MUSTER, antwort.text):

            name = treffer.group(0)

            zeit = datetime.strptime(
                treffer.group(1),
                "%y%m%d%H%M"
            ).replace(tzinfo=timezone.utc)

            alter = (jetzt - zeit).total_seconds() / 60

            if 0 <= alter <= 120:
                dateien[name] = zeit

        if not dateien:
            raise RuntimeError("Keine Radardaten der letzten zwei Stunden")

        print("Verfuegbare Radarzeitpunkte:", len(dateien))

        neu = 0
        vorhanden = 0
        fehler = 0

        for name in sorted(sorted(dateien))[-6:]:

            ziel = ROH / name
            temp = ROH / (name + ".part")

            try:

                if ziel.exists():
                    try:
                        pruefen(ziel)
                        vorhanden += 1
                        continue
                    except (OSError, ValueError, KeyError):
                        pass

                antwort = geschuetzt_get(client.get, URL + name)
                antwort.raise_for_status()

                temp.write_bytes(antwort.content)

                pruefen(temp)

                os.replace(temp, ziel)

                neu += 1

                print("NEU:", name, ziel.stat().st_size, "Bytes")

            except Exception as exc:

                fehler += 1
                print("FEHLER:", name, str(exc))

            finally:

                temp.unlink(missing_ok=True)

        print("\n===== RADARABRUF =====")
        print("Neu:", neu)
        print("Bereits vorhanden:", vorhanden)
        print("Fehler:", fehler)

        neueste_zeit = max(dateien.values())

        print("Neuester Radarstand UTC:",
              neueste_zeit.isoformat())

        print("Datenalter Minuten:",
              round(
                  (datetime.now(timezone.utc) -
                   neueste_zeit).total_seconds() / 60,
                  1
              ))

        if fehler:
            raise RuntimeError("Radarabruf teilweise fehlgeschlagen")

        print("RADARABRUF ERFOLGREICH")


if __name__ == "__main__":
    abrufen()
