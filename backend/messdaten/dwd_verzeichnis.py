import re

from urllib.request import Request, urlopen

from dwd_parameter import MESSNETZE
from urllib.error import HTTPError
from dwd_http import (
    BASIS,
    abrufpause_pruefen,
    abrufbegrenzung_verarbeiten
)


def lade_verzeichnis(bereich):

    netz = MESSNETZE[bereich]

    url = BASIS + bereich + "/now/"

    anfrage = Request(
        url,
        headers={
            "User-Agent": "WinterdienstPro-WetterstudioAI/0.1.4"
        }
    )

    abrufpause_pruefen()

    try:
        with urlopen(anfrage, timeout=30) as antwort:
            text = antwort.read().decode("utf-8")

    except HTTPError as fehler:
        abrufbegrenzung_verarbeiten(fehler)
        raise

    praefix = re.escape(netz["dateipraefix"])

    muster = (
        rf'<a href="({praefix}_(\d{{5}})_now\.zip)">'
        r'[^<]+</a>\s+'
        r'(\d{2}-[A-Za-z]{3}-\d{4})\s+'
        r'(\d{2}:\d{2}:\d{2})\s+'
        r'(\d+)'
    )

    dateien = {}

    for datei, sid, datum, uhrzeit, groesse in re.findall(
        muster, text
    ):

        if sid in dateien:
            raise RuntimeError("Doppelte Stations-ID: " + sid)

        dateien[sid] = {
            "station_id": sid,
            "messnetz": bereich,
            "dateiname": datei,
            "geaendert": datum + " " + uhrzeit,
            "dateigroesse_bytes": int(groesse)
        }

    if not dateien:
        raise RuntimeError("Keine Messdateien gefunden")

    return dateien


if __name__ == "__main__":

    print("===== DWD VERZEICHNISMODUL TEST =====")

    gesamt = 0

    for bereich in MESSNETZE:

        dateien = lade_verzeichnis(bereich)

        gesamt += len(dateien)

        print(
            bereich,
            "| Dateien:", len(dateien),
            "| OK"
        )

    print("-----------------------------------")
    print("Messnetze:", len(MESSNETZE))
    print("Messdateien:", gesamt)
    print("VERZEICHNISMODUL TEST ERFOLGREICH")
