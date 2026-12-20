import json
import re
import tempfile
from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.parse import urljoin

import httpx
import numpy as np

from backend.wetter import dwd_modellabruf as quelle
from backend.wetter.dwd_modellabruf import koordinaten
from backend.wetter.dwd_modellproduktion import (
    Produktionsabruf, FELDER, pruefen, dateiinfo
)
from backend.wetter.dwd_modellzeitreihe import (
    kodieren, speichern, FEHLWERT
)

BASIS = Path(__file__).resolve().parents[2]
ZIEL = BASIS / "daten/modellproduktion"

MODELLE = {
    "icon-eu": "icon_eu",
    "icon": "icon_global"
}

REGION = (45.5, 5.0, 55.5, 16.5)


def stufen_finden(abruf, modell, parameter, lauf):

    url = quelle.BASE + modell + "/p/" + parameter + "/r/"
    laeufe = abruf.links(url)

    if lauf not in laeufe:
        return set()

    links = abruf.links(
        urljoin(laeufe[lauf], "s/")
    )

    return {
        name for name in links
        if re.fullmatch(
            r"PT\d+H00M\.grib2", name
        )
    }


def modelllauf_finden(abruf, modell):

    url = quelle.BASE + modell + "/p/T_2M/r/"

    laeufe = sorted(
        (
            n for n in abruf.links(url)
            if re.match(r"\d{4}-\d{2}-\d{2}T", n)
        ),
        reverse=True
    )

    jetzt = datetime.now(timezone.utc)

    for lauf in laeufe[:4]:

        zeit = datetime.fromisoformat(
            lauf
        ).replace(tzinfo=timezone.utc)

        if not timedelta(0) <= jetzt - zeit <= timedelta(hours=12):
            continue

        gemeinsam = None

        for parameter in FELDER:

            stufen = stufen_finden(
                abruf, modell, parameter, lauf
            )

            gemeinsam = (
                stufen if gemeinsam is None
                else gemeinsam & stufen
            )

            if not gemeinsam:
                break

        if not gemeinsam:
            continue

        stunden = sorted(
            (
                int(re.search(r"PT(\d+)H", s).group(1)),
                s
            )
            for s in gemeinsam
        )

        stunden = [
            (h, s) for h, s in stunden
            if h > 0
            and zeit + timedelta(hours=h)
                >= jetzt.replace(
                    minute=0, second=0, microsecond=0
                )
        ]

        if len(stunden) >= 24:
            return lauf, zeit, stunden

    raise ValueError(
        "Kein geeigneter vollstaendiger Modelllauf: "
        + modell
    )


def produzieren(modell, client):

    quelle.DATEILIMIT = 64 * 1024 * 1024
    quelle.GESAMTLIMIT = 3072 * 1024 * 1024

    abruf = Produktionsabruf(client)

    lauf, laufzeit, stufen = modelllauf_finden(
        abruf, modell
    )

    name = MODELLE[modell]

    print("\n===== MODELL:", name, "=====")
    print("Modelllauf:", lauf)
    print("Gemeinsame Prognosestufen:", len(stufen))
    print("Prognosestunden:", [h for h, _ in stufen[:48]])

    zielbasis = ZIEL / name
    zielbasis.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(
        dir=zielbasis
    ) as tmp:

        ordner = Path(tmp)
        grib = ordner / "abruf.grib2"

        statisch = {}

        for parameter in ("CLAT", "CLON", "HSURF"):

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

        sued, west, nord, ost = REGION

        maske = (
            np.isfinite(lat)
            & np.isfinite(lon)
            & (lat >= sued)
            & (lat <= nord)
            & (lon >= west)
            & (lon <= ost)
        )

        punkte = int(maske.sum())

        if punkte < 100:
            raise ValueError("Regionalgitter zu klein")

        print("Gesamtpunkte:", lat.size)
        print("Regionale Punkte:", punkte)

        koordinatenpaket = {
            "lat": lat[maske].astype(np.float32),
            "lon": lon[maske].astype(np.float32),
            "hoehe": statisch["HSURF"]["werte"][maske]
        }

        gitterdatei = ordner / "gitter.npz"

        speichern(
            gitterdatei,
            koordinatenpaket,
            {
                "gitterkennung": gitter,
                "punkte": punkte
            }
        )

        distanz = (
            (lat[maske] - 47.773)**2
            + (
                (lon[maske] - 12.010)
                * np.cos(np.radians(47.773))
            )**2
        )

        index = int(np.argmin(distanz))

        print(
            "Bad Feilnbach Modellhoehe:",
            float(koordinatenpaket["hoehe"][index])
        )

        manifest = {
            "version": "0.1.0",
            "quelle": "Deutscher Wetterdienst - ICON",
            "modell": name,
            "testpaket": True,
            "modelllauf_utc": laufzeit.isoformat(),
            "gitterkennung": gitter,
            "punkte": punkte,
            "region": list(REGION),
            "fehlwert": FEHLWERT,
            "gitter": dateiinfo(gitterdatei),
            "stunden": []
        }

        for stunde, stufe in stufen[:48]:

            zeit = laufzeit + timedelta(hours=stunde)

            arrays = {}
            infos = []

            for parameter, (skala, offset) in FELDER.items():

                print(
                    name, stunde, parameter,
                    flush=True
                )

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
                        "Leeres Regionalfeld: "
                        + parameter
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

                if parameter == "T_2M":
                    print(
                        "Bad Feilnbach:",
                        zeit.isoformat(),
                        round(float(werte[index]) - 273.15, 2),
                        "Grad C"
                    )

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
            eintrag.update({
                "stunde": stunde,
                "gueltig_utc": zeit.isoformat()
            })

            manifest["stunden"].append(eintrag)

        manifest["erstellt_utc"] = datetime.now(
            timezone.utc
        ).isoformat()

        manifest["download_bytes"] = abruf.bytes

        manifest["paket_bytes"] = (
            manifest["gitter"]["bytes"]
            + sum(
                s["bytes"] for s in manifest["stunden"]
            )
        )

        grib.unlink(missing_ok=True)

        (ordner / "manifest.json").write_text(
            json.dumps(
                manifest, indent=2, allow_nan=False
            ),
            encoding="utf-8"
        )

        kennung = laufzeit.strftime("%Y%m%dT%H%MZ")
        ziel = zielbasis / (kennung + "_test")

        if ziel.exists():
            raise ValueError("Testpaket existiert bereits")

        ordner.rename(ziel)

        print("\n===== ERGEBNIS:", name, "=====")
        print("Prognosestunden:", len(manifest["stunden"]))
        print("Modellfelder:", len(FELDER))
        print("Regionale Punkte:", punkte)
        print("Download Bytes:", abruf.bytes)
        print("Paket Bytes:", manifest["paket_bytes"])
        print(
            "Paket MiB:",
            round(manifest["paket_bytes"] / 1048576, 2)
        )
        print("Zielordner:", ziel)
        print("MODELLIMPORT ERFOLGREICH")

        return manifest


def hauptprogramm():

    fehler = []
    ergebnisse = {}

    with httpx.Client(
        timeout=90,
        follow_redirects=True
    ) as client:

        for modell in MODELLE:

            try:
                ergebnisse[modell] = produzieren(
                    modell, client
                )

            except Exception as exc:

                fehler.append(modell)

                print(
                    "MODELLFEHLER:",
                    modell,
                    type(exc).__name__,
                    str(exc),
                    flush=True
                )

                if isinstance(exc, httpx.HTTPStatusError):
                    if exc.response.status_code in (429, 503):
                        print(
                            "DWD Abrufpause erforderlich:",
                            exc.response.headers.get(
                                "Retry-After", "nicht angegeben"
                            )
                        )
                        break

    print("\n===== MULTIMODELL GESAMTERGEBNIS =====")

    for modell in MODELLE:
        print(
            modell,
            "OK" if modell in ergebnisse
            else "NICHT ERFOLGREICH"
        )

    if len(ergebnisse) != len(MODELLE):
        raise SystemExit(1)

    print("MULTIMODELLIMPORT ERFOLGREICH")


if __name__ == "__main__":
    hauptprogramm()
