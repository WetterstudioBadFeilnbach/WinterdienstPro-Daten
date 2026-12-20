import json
import hashlib
import tempfile
import os
from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.parse import urljoin

import numpy as np
import httpx

from backend.wetter import dwd_modellabruf as quelle
from backend.wetter.dwd_modellabruf import (
    Modellabruf, koordinaten
)
from backend.wetter.dwd_modellzeitreihe import (
    kodieren, speichern, PARAMETER, FEHLWERT
)

VERSION = "0.1.0"
BASIS = Path(__file__).resolve().parents[2]
ZIEL = BASIS / "daten/modellproduktion"
STATISCH = ("CLAT", "CLON", "HSURF")

FELDER = dict(PARAMETER)
FELDER.update({
    "SNOW_GSP": (0.01, 0),
    "SNOW_CON": (0.01, 0)
})


class Produktionsabruf(Modellabruf):

    def __init__(self, client):
        super().__init__(client)
        self.verzeichnisse = {}

    def links(self, url):
        if url not in self.verzeichnisse:
            self.verzeichnisse[url] = super().links(url)
        return self.verzeichnisse[url]


def schreiben(ziel, daten):
    tmp = ziel.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(
            daten,
            indent=2,
            allow_nan=False
        ),
        encoding="utf-8"
    )
    os.replace(tmp, ziel)


def pruefen(feld, gitter, form, laufzeit, zeit):
    if feld["gitterkennung"] != gitter:
        raise ValueError("Gitterkennung abweichend")

    if feld["werte"].shape != form:
        raise ValueError("Gittergroesse abweichend")

    if datetime.fromisoformat(
        feld["modelllauf_utc"]
    ) != laufzeit:
        raise ValueError("Modelllauf abweichend")

    if datetime.fromisoformat(
        feld["gueltig_utc"]
    ) != zeit:
        raise ValueError("Gueltigkeitszeit abweichend")


def dateiinfo(pfad):
    return {
        "datei": pfad.name,
        "bytes": pfad.stat().st_size,
        "sha256": hashlib.sha256(
            pfad.read_bytes()
        ).hexdigest()
    }


def produzieren(stunden=48):

    if not 1 <= stunden <= 48:
        raise ValueError("Maximal 48 Prognosestunden")

    quelle.GESAMTLIMIT = 768 * 1024 * 1024

    ZIEL.mkdir(parents=True, exist_ok=True)

    with httpx.Client(
        timeout=60,
        follow_redirects=True
    ) as client, tempfile.TemporaryDirectory(
        dir=ZIEL
    ) as tmp:

        abruf = Produktionsabruf(client)
        modell = "icon-d2"
        lauf = abruf.lauf(modell)

        laufzeit = datetime.fromisoformat(
            lauf
        ).replace(tzinfo=timezone.utc)

        jetzt = datetime.now(timezone.utc)

        if not timedelta(0) <= jetzt - laufzeit <= timedelta(hours=12):
            raise ValueError("Modelllauf zu alt oder zukuenftig")

        print("MODELLLAUF:", lauf, flush=True)

        ordner = Path(tmp)
        grib = ordner / "abruf.grib2"
        statisch = {}

        for parameter in STATISCH:
            statisch[parameter] = abruf.feld(
                modell, parameter, lauf,
                "PT000H00M.grib2", grib
            )

        lat = koordinaten(statisch["CLAT"])
        lon = koordinaten(statisch["CLON"])
        lon = (lon + 180) % 360 - 180

        gitter = statisch["CLAT"]["gitterkennung"]

        for feld in statisch.values():
            pruefen(
                feld, gitter, lat.shape,
                laufzeit, laufzeit
            )

        maske = (
            np.isfinite(lat)
            & np.isfinite(lon)
            & (lat >= 45.5)
            & (lat <= 55.5)
            & (lon >= 5.0)
            & (lon <= 16.5)
        )

        punkte = int(maske.sum())

        if punkte < 1000:
            raise ValueError("Regionalgitter unvollstaendig")

        meta = {
            "version": VERSION,
            "quelle": "Deutscher Wetterdienst - ICON",
            "modell": "icon_d2",
            "modelllauf_utc": laufzeit.isoformat(),
            "gitterkennung": gitter,
            "punkte": punkte,
            "fehlwert": FEHLWERT,
            "region": [45.5, 5.0, 55.5, 16.5],
            "stunden": []
        }

        gitterdatei = ordner / "gitter.npz"

        speichern(
            gitterdatei,
            {
                "lat": lat[maske].astype(np.float32),
                "lon": lon[maske].astype(np.float32),
                "hoehe": statisch["HSURF"]["werte"][maske]
            },
            {
                "gitterkennung": gitter,
                "punkte": punkte
            }
        )

        meta["gitter"] = dateiinfo(gitterdatei)

        print("REGIONALE PUNKTE:", punkte)

        for stunde in range(1, stunden + 1):

            stufe = f"PT{stunde:03d}H00M.grib2"
            zeit = laufzeit + timedelta(hours=stunde)

            arrays = {}
            infos = []

            for parameter, (skala, offset) in FELDER.items():

                feld = abruf.feld(
                    modell, parameter,
                    lauf, stufe, grib
                )

                pruefen(
                    feld, gitter, lat.shape,
                    laufzeit, zeit
                )

                werte = feld["werte"][maske]

                if not np.isfinite(werte).any():
                    raise ValueError(
                        "Leeres Feld: " + parameter
                    )

                arrays[parameter] = kodieren(
                    werte, skala, offset
                )

                info = {
                    k: v for k, v in feld.items()
                    if k != "werte"
                }

                info.update({
                    "array": parameter,
                    "dwd_parameter": parameter,
                    "skala": skala,
                    "offset": offset
                })

                infos.append(info)

            pfad = ordner / f"stunde_{stunde:03d}.npz"

            speichern(
                pfad,
                arrays,
                {
                    "modelllauf_utc": laufzeit.isoformat(),
                    "gueltig_utc": zeit.isoformat(),
                    "gitterkennung": gitter,
                    "fehlwert": FEHLWERT,
                    "felder": infos
                }
            )

            eintrag = dateiinfo(pfad)
            eintrag["stunde"] = stunde
            eintrag["gueltig_utc"] = zeit.isoformat()

            meta["stunden"].append(eintrag)

            print(
                f"STUNDE {stunde:02d}/{stunden:02d}",
                f"{pfad.stat().st_size / 1048576:.2f} MiB",
                flush=True
            )

        meta["erstellt_utc"] = datetime.now(
            timezone.utc
        ).isoformat()

        meta["download_bytes"] = abruf.bytes

        meta["paket_bytes"] = (
            meta["gitter"]["bytes"]
            + sum(
                s["bytes"] for s in meta["stunden"]
            )
        )

        if len(meta["stunden"]) != stunden:
            raise ValueError("Zeitreihe unvollstaendig")

        kennung = laufzeit.strftime("%Y%m%dT%H%MZ")
        ziel = ZIEL / kennung

        if ziel.exists():
            raise ValueError(
                "Modelllauf bereits gespeichert"
            )

        grib.unlink(missing_ok=True)

        schreiben(
            ordner / "manifest.json", meta
        )

        os.replace(ordner, ziel)

        schreiben(
            ZIEL / "aktuell.json",
            {
                "modell": "icon_d2",
                "modelllauf_utc": laufzeit.isoformat(),
                "ordner": kennung,
                "manifest": "manifest.json"
            }
        )

        print("\n===== PRODUKTIONSERGEBNIS =====")
        print("Modellfelder:", len(FELDER))
        print("Prognosestunden:", stunden)
        print("Regionale Punkte:", punkte)
        print("Download Bytes:", abruf.bytes)
        print("Paket Bytes:", meta["paket_bytes"])
        print(
            "Paket MiB:",
            round(meta["paket_bytes"] / 1048576, 2)
        )
        print("Zielordner:", ziel)
        print("MODELLPRODUKTION ERFOLGREICH")


if __name__ == "__main__":
    produzieren(48)
