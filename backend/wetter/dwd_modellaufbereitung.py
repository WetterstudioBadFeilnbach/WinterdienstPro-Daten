import json
import tempfile
import shutil
import os
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urljoin

import httpx
import numpy as np
import eccodes

from backend.wetter import dwd_modellabruf as quelle
from backend.wetter.dwd_modellabruf import koordinaten
from backend.wetter.dwd_modellproduktion import (
    Produktionsabruf, pruefen, dateiinfo
)
from backend.wetter.dwd_modellparameter import (
    MODELLE, paket_finden
)
from backend.wetter.dwd_modellzeitreihe import (
    kodieren, speichern, FEHLWERT
)

BASIS = Path(__file__).resolve().parents[2]
ZIEL = BASIS / "daten/modellaufbereitung"

BODEN = {
    "T_SO_0CM": ("0.0", 0.0),
    "T_SO_6CM": ("0.06", 0.06)
}

SUMMEN = (
    "TOT_PREC",
    "SNOW_GSP",
    "SNOW_CON"
)

STRAHLUNG = (
    "ASWDIR_S",
    "ASWDIFD_S"
)


def dekodieren(array, info):

    werte = (
        array.astype(np.float32)
        * info["skala"]
        + info["offset"]
    )

    werte[array == FEHLWERT] = np.nan

    return werte


def stundenwert(aktuell, info, vorher=None):

    start = info["start_step"]
    ende = info["end_step"]
    art = info["step_type"]

    if info["step_units"] != 1:
        raise ValueError("Zeiteinheit nicht Stunden")

    if ende - start == 1:
        return aktuell.copy()

    if vorher is None:
        return np.full_like(aktuell, np.nan)

    alt, altinfo = vorher

    if (
        altinfo["start_step"] != start
        or altinfo["end_step"] != ende - 1
        or altinfo["step_type"] != art
        or altinfo["modelllauf_utc"]
            != info["modelllauf_utc"]
    ):
        return np.full_like(aktuell, np.nan)

    if art == "accum":

        wert = aktuell - alt

        wert[wert < -0.02] = np.nan

        return np.maximum(wert, 0)

    if art == "avg":

        wert = (
            aktuell * (ende - start)
            - alt * (ende - 1 - start)
        )

        toleranz = float(ende - start)

        wert[wert < -toleranz] = np.nan

        return np.maximum(wert, 0)

    raise ValueError("Unbekannter Intervalltyp")


def bodentiefe_pruefen(pfad, erwartet):

    with open(pfad, "rb") as datei:

        gid = eccodes.codes_grib_new_from_file(datei)

        if gid is None:
            raise ValueError("GRIB fehlt")

        try:

            typ = eccodes.codes_get(
                gid, "typeOfFirstFixedSurface"
            )

            faktor = eccodes.codes_get_long(
                gid, "scaleFactorOfFirstFixedSurface"
            )

            rohwert = eccodes.codes_get_long(
                gid, "scaledValueOfFirstFixedSurface"
            )

            tiefe = rohwert * 10.0 ** (-faktor)

            print(
                "Bodentiefe GRIB:",
                typ, tiefe, "m",
                flush=True
            )

            if abs(tiefe - erwartet) > 0.000001:
                raise ValueError(
                    "Bodentiefe stimmt nicht ueberein"
                )

            niveau = eccodes.codes_get(
                gid, "typeOfLevel"
            )

            if niveau != "depthBelowLand":
                raise ValueError(
                    "Falscher Bodenschichttyp"
                )

        finally:
            eccodes.codes_release(gid)


def boden_abrufen(
    abruf, modell, lauf, stufe,
    pfad, manifest, maske, zeit
):

    arrays = {}
    infos = []

    for name, (ebene, tiefe) in BODEN.items():

        url = (
            quelle.BASE + modell
            + "/p/T_SO/lvt1/106/lv1/"
            + ebene + "/r/"
        )

        laeufe = abruf.links(url)

        if lauf not in laeufe:
            raise ValueError(
                "Boden-Modelllauf fehlt"
            )

        stufen = abruf.links(
            urljoin(laeufe[lauf], "s/")
        )

        if stufe not in stufen:
            raise ValueError(
                "Boden-Prognosestufe fehlt"
            )

        felder = abruf.datei(
            stufen[stufe], pfad
        )

        if len(felder) != 1:
            raise ValueError(
                "Unerwartete Bodenfeldanzahl"
            )

        feld = felder[0]

        bodentiefe_pruefen(pfad, tiefe)

        pruefen(
            feld,
            manifest["gitterkennung"],
            maske.shape,
            datetime.fromisoformat(
                manifest["modelllauf_utc"]
            ),
            zeit
        )

        if feld["einheit"] != "K":
            raise ValueError(
                "Bodentemperatur nicht Kelvin"
            )

        werte = feld["werte"][maske]

        if not np.isfinite(werte).any():
            raise ValueError("Bodenfeld leer")

        arrays[name] = kodieren(
            werte, 0.1, 273.15
        )

        infos.append({
            "array": name,
            "dwd_parameter": "T_SO",
            "bodentiefe_m": tiefe,
            "einheit": "K",
            "skala": 0.1,
            "offset": 273.15
        })

    return arrays, infos


def regionalmaske(
    abruf, modell, lauf, pfad,
    manifest, ordner
):

    latfeld = abruf.feld(
        modell, "CLAT", lauf,
        "PT000H00M.grib2", pfad
    )

    lonfeld = abruf.feld(
        modell, "CLON", lauf,
        "PT000H00M.grib2", pfad
    )

    for feld in (latfeld, lonfeld):

        if feld["gitterkennung"] != manifest["gitterkennung"]:
            raise ValueError("Gitter abweichend")

    lat = koordinaten(latfeld)
    lon = koordinaten(lonfeld)

    lon = (lon + 180) % 360 - 180

    sued, west, nord, ost = manifest["region"]

    maske = (
        np.isfinite(lat)
        & np.isfinite(lon)
        & (lat >= sued)
        & (lat <= nord)
        & (lon >= west)
        & (lon <= ost)
    )

    if int(maske.sum()) != manifest["punkte"]:
        raise ValueError("Punktzahl abweichend")

    with np.load(
        ordner / "gitter.npz",
        allow_pickle=False
    ) as gitter:

        if not np.array_equal(
            lat[maske].astype(np.float32),
            gitter["lat"]
        ):
            raise ValueError("Breitengitter abweichend")

        if not np.array_equal(
            lon[maske].astype(np.float32),
            gitter["lon"]
        ):
            raise ValueError("Laengengitter abweichend")

    return maske


def aufbereiten(abruf, modell, name):

    ordner, manifest = paket_finden(name)

    lauf = manifest["modelllauf_utc"][:16]

    print("\n===== MODELL:", name, "=====")
    print("Modelllauf:", lauf)

    zielbasis = ZIEL / name
    zielbasis.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(
        dir=zielbasis
    ) as tmp:

        arbeit = Path(tmp)
        pfad = arbeit / "abruf.grib2"

        maske = regionalmaske(
            abruf, modell, lauf, pfad,
            manifest, ordner
        )

        shutil.copy2(
            ordner / "gitter.npz",
            arbeit / "gitter.npz"
        )

        neu = dict(manifest)

        neu["stunden"] = []
        neu["version"] = "0.2.0"
        neu["stundenintervalle"] = True
        neu["testpaket"] = True

        vorher = {}

        for eintrag in manifest["stunden"]:

            stunde = eintrag["stunde"]

            zeit = datetime.fromisoformat(
                eintrag["gueltig_utc"]
            )

            stufe = f"PT{stunde:03d}H00M.grib2"

            quelldatei = ordner / eintrag["datei"]

            if dateiinfo(quelldatei)["sha256"] != eintrag["sha256"]:
                raise ValueError("Quelldatei beschaedigt")

            with np.load(
                quelldatei,
                allow_pickle=False
            ) as paket:

                meta = json.loads(
                    paket["metadaten"].item()
                )

                arrays = {
                    k: paket[k].copy()
                    for k in paket.files
                    if k != "metadaten"
                }

            infos = list(meta["felder"])

            for info in meta["felder"]:

                parameter = info["dwd_parameter"]

                if parameter not in SUMMEN + STRAHLUNG:
                    continue

                aktuell = dekodieren(
                    arrays[info["array"]],
                    info
                )

                wert = stundenwert(
                    aktuell, info,
                    vorher.get(parameter)
                )

                vorher[parameter] = (
                    aktuell, info
                )

                name_neu = parameter + "_1H"

                arrays[name_neu] = kodieren(
                    wert, info["skala"], 0
                )

                infos.append({
                    "array": name_neu,
                    "dwd_parameter": parameter,
                    "einheit": info["einheit"],
                    "intervall_stunden": 1,
                    "skala": info["skala"],
                    "offset": 0
                })

            bodenarrays, bodeninfos = boden_abrufen(
                abruf, modell, lauf, stufe,
                pfad, manifest, maske, zeit
            )

            arrays.update(bodenarrays)
            infos.extend(bodeninfos)

            meta["felder"] = infos

            ausgabe = arbeit / eintrag["datei"]

            speichern(
                ausgabe, arrays, meta
            )

            info_neu = dateiinfo(ausgabe)

            info_neu.update({
                "stunde": stunde,
                "gueltig_utc": zeit.isoformat()
            })

            neu["stunden"].append(info_neu)

            print(
                name, "Stunde", stunde,
                "Felder:", len(arrays),
                "Niederschlag gueltig:",
                int(
                    (
                        arrays["TOT_PREC_1H"]
                        != FEHLWERT
                    ).sum()
                ),
                flush=True
            )

        pfad.unlink(missing_ok=True)

        neu["erstellt_utc"] = datetime.now(
            timezone.utc
        ).isoformat()

        neu["paket_bytes"] = (
            neu["gitter"]["bytes"]
            + sum(
                s["bytes"] for s in neu["stunden"]
            )
        )

        (arbeit / "manifest.json").write_text(
            json.dumps(
                neu, indent=2, allow_nan=False
            ),
            encoding="utf-8"
        )

        kennung = datetime.fromisoformat(
            manifest["modelllauf_utc"]
        ).strftime("%Y%m%dT%H%MZ")

        ziel = zielbasis / kennung

        if ziel.exists():
            raise ValueError(
                "Aufbereitetes Paket existiert bereits"
            )

        os.replace(arbeit, ziel)

        print("Zielordner:", ziel)
        print("Stunden:", len(neu["stunden"]))
        print(
            "Paket MiB:",
            round(neu["paket_bytes"] / 1048576, 2)
        )

        print("MODELLAUFBEREITUNG ERFOLGREICH")


def selbsttest():

    info = {
        "start_step": 0,
        "end_step": 2,
        "step_type": "accum",
        "step_units": 1,
        "modelllauf_utc": "test"
    }

    altinfo = dict(info, end_step=1)

    wert = stundenwert(
        np.array([3.0, 0.0]),
        info,
        (
            np.array([1.0, 0.0]),
            altinfo
        )
    )

    assert np.allclose(wert, [2.0, 0.0])

    info["step_type"] = "avg"
    altinfo["step_type"] = "avg"

    wert = stundenwert(
        np.array([150.0]),
        info,
        (
            np.array([100.0]),
            altinfo
        )
    )

    assert np.allclose(wert, [200.0])

    assert np.isnan(
        stundenwert(
            np.array([150.0]), info
        )
    ).all()

    print("INTERVALL-SELBSTTEST OK")


def hauptprogramm():

    selbsttest()

    quelle.DATEILIMIT = 64 * 1024 * 1024
    quelle.GESAMTLIMIT = 1536 * 1024 * 1024

    erfolgreich = []

    with httpx.Client(
        timeout=90,
        follow_redirects=True
    ) as client:

        abruf = Produktionsabruf(client)

        for modell, name in MODELLE.items():

            try:

                aufbereiten(
                    abruf, modell, name
                )

                erfolgreich.append(name)

            except Exception as exc:

                print(
                    "MODELLFEHLER:",
                    name,
                    type(exc).__name__,
                    str(exc),
                    flush=True
                )

                if isinstance(exc, httpx.HTTPStatusError):
                    if exc.response.status_code in (429, 503):
                        print(
                            "ABRUFPAUSE:",
                            exc.response.headers.get(
                                "Retry-After",
                                "unbekannt"
                            )
                        )
                        break

        print("\n===== GESAMTERGEBNIS =====")

        for name in MODELLE.values():

            print(
                name,
                "OK" if name in erfolgreich
                else "NICHT ERFOLGREICH"
            )

        print("Download Bytes:", abruf.bytes)

        if len(erfolgreich) != 3:
            raise SystemExit(1)

        print("MODELLAUFBEREITUNG ABGESCHLOSSEN")


if __name__ == "__main__":
    hauptprogramm()
