import json
import tempfile
import os
from pathlib import Path
from datetime import datetime, timezone, timedelta

import numpy as np
import httpx

from backend.wetter import dwd_modellabruf as abrufmodul
from backend.wetter.dwd_modellabruf import (
    Modellabruf, koordinaten
)

VERSION = "0.1.0"
FEHLWERT = -32768

STATISCH = ("CLAT", "CLON", "HSURF")

PARAMETER = {
    "T_2M": (0.1, 273.15),
    "TD_2M": (0.1, 273.15),
    "RELHUM_2M": (0.1, 0),
    "T_G": (0.1, 273.15),
    "U_10M": (0.1, 0),
    "V_10M": (0.1, 0),
    "VMAX_10M": (0.1, 0),
    "CLCT": (0.1, 0),
    "PS": (10.0, 0),
    "TOT_PREC": (0.01, 0),
    "H_SNOW": (0.001, 0),
    "ASWDIR_S": (1.0, 0),
    "ASWDIFD_S": (1.0, 0),
    "WW": (1.0, 0)
}


def kodieren(werte, skala, offset):
    werte = np.asarray(werte, dtype=np.float64)
    maske = np.isfinite(werte)

    ergebnis = np.full(
        werte.shape, FEHLWERT, dtype=np.int16
    )

    zahlen = np.rint(
        (werte[maske] - offset) / skala
    )

    if np.any(zahlen < -32767) or np.any(zahlen > 32767):
        raise ValueError("Wertebereich ueberschritten")

    ergebnis[maske] = zahlen.astype(np.int16)

    return ergebnis


def dekodieren(werte, skala, offset):
    daten = werte.astype(np.float32)
    daten = daten * skala + offset
    daten[werte == FEHLWERT] = np.nan
    return daten


def speichern(ziel, arrays, meta):
    ziel = Path(ziel)
    ziel.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp = tempfile.mkstemp(
        suffix=".npz", dir=ziel.parent
    )
    os.close(fd)

    try:
        np.savez_compressed(
            tmp,
            metadaten=np.asarray(
                json.dumps(meta, allow_nan=False)
            ),
            **arrays
        )

        with np.load(tmp, allow_pickle=False) as test:
            for name, werte in arrays.items():
                if not np.array_equal(
                    test[name], werte, equal_nan=True
                ):
                    raise ValueError(
                        "Paketintegritaet: " + name
                    )

        os.replace(tmp, ziel)

    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

    return ziel.stat().st_size


def selbsttest():
    original = np.array([
        273.15, 274.26, 269.12, np.nan
    ])

    kodiert = kodieren(original, 0.1, 273.15)
    zurueck = dekodieren(kodiert, 0.1, 273.15)

    assert np.nanmax(
        np.abs(original - zurueck)
    ) <= 0.051

    assert np.isnan(zurueck[-1])

    print("Quantisierung: OK")
    print("Fehlwertschutz: OK")


def erstellen(ziel, stunden=6):
    if not 1 <= stunden <= 6:
        raise ValueError("Testlimit: 6 Stunden")

    abrufmodul.GESAMTLIMIT = 96 * 1024 * 1024

    with httpx.Client(
        timeout=45,
        follow_redirects=True
    ) as client, tempfile.TemporaryDirectory() as tmp:

        abruf = Modellabruf(client)
        modell = "icon-d2"
        lauf = abruf.lauf(modell)

        laufzeit = datetime.fromisoformat(
            lauf
        ).replace(tzinfo=timezone.utc)

        jetzt = datetime.now(timezone.utc)

        if not timedelta(0) <= jetzt - laufzeit <= timedelta(hours=12):
            raise ValueError("Modelllauf ungueltig")

        print("Modelllauf:", lauf, flush=True)

        datei = Path(tmp) / "modell.grib2"
        statisch = {}

        for parameter in STATISCH:
            statisch[parameter] = abruf.feld(
                modell, parameter, lauf,
                "PT000H00M.grib2", datei
            )

        lat = koordinaten(statisch["CLAT"])
        lon = koordinaten(statisch["CLON"])
        lon = (lon + 180) % 360 - 180

        gitter = statisch["CLAT"]["gitterkennung"]

        for feld in statisch.values():
            if feld["gitterkennung"] != gitter:
                raise ValueError("Statisches Gitter abweichend")

            if feld["werte"].shape != lat.shape:
                raise ValueError("Statische Gittergroesse")

        maske = (
            np.isfinite(lat)
            & np.isfinite(lon)
            & (lat >= 45.5)
            & (lat <= 55.5)
            & (lon >= 5.0)
            & (lon <= 16.5)
        )

        if not maske.any():
            raise ValueError("Region leer")

        arrays = {
            "lat": lat[maske].astype(np.float32),
            "lon": lon[maske].astype(np.float32),
            "hoehe": statisch["HSURF"]["werte"][maske]
        }

        meta = {
            "version": VERSION,
            "quelle": "Deutscher Wetterdienst - ICON",
            "modell": "icon_d2",
            "modelllauf_utc": laufzeit.isoformat(),
            "erstellt_utc": jetzt.isoformat(),
            "gitterkennung": gitter,
            "punkte": int(maske.sum()),
            "fehlwert": FEHLWERT,
            "felder": []
        }

        for stunde in range(1, stunden + 1):
            stufe = f"PT{stunde:03d}H00M.grib2"

            print(
                "Prognosestunde:", stunde,
                flush=True
            )

            for parameter, (skala, offset) in PARAMETER.items():

                feld = abruf.feld(
                    modell, parameter,
                    lauf, stufe, datei
                )

                if feld["gitterkennung"] != gitter:
                    raise ValueError("Gitter abweichend")

                if feld["werte"].shape != lat.shape:
                    raise ValueError("Gittergroesse abweichend")

                if datetime.fromisoformat(
                    feld["modelllauf_utc"]
                ) != laufzeit:
                    raise ValueError("Modelllauf abweichend")

                erwartet = laufzeit + timedelta(hours=stunde)

                if datetime.fromisoformat(
                    feld["gueltig_utc"]
                ) != erwartet:
                    raise ValueError("Prognosezeit abweichend")

                name = f"{parameter}_{stunde:03d}"
                original = feld["werte"][maske]

                arrays[name] = kodieren(
                    original, skala, offset
                )

                zurueck = dekodieren(
                    arrays[name], skala, offset
                )

                gueltig = np.isfinite(original)

                if not gueltig.any():
                    raise ValueError("Leeres Regionalfeld")

                fehler = float(np.max(
                    np.abs(
                        original[gueltig]
                        - zurueck[gueltig]
                    )
                ))

                if fehler > skala / 2 + 0.02:
                    raise ValueError("Kompressionsfehler")

                info = {
                    k: v for k, v in feld.items()
                    if k != "werte"
                }

                info.update({
                    "array": name,
                    "dwd_parameter": parameter,
                    "skala": skala,
                    "offset": offset,
                    "max_fehler": fehler
                })

                meta["felder"].append(info)

                print(
                    name,
                    "max. Fehler:", round(fehler, 5),
                    flush=True
                )

        groesse = speichern(ziel, arrays, meta)

        print("Regionale Punkte:", meta["punkte"])
        print("Prognosestunden:", stunden)
        print("Modellfelder:", len(meta["felder"]))
        print("Download Bytes:", abruf.bytes)
        print("Paket Bytes:", groesse)
        print("Paket MiB:", round(groesse / 1048576, 2))

        distanz = (
            (arrays["lat"] - 47.773)**2
            + (
                (arrays["lon"] - 12.010)
                * np.cos(np.radians(47.773))
            )**2
        )

        index = int(np.argmin(distanz))

        print("\n===== BAD FEILNBACH =====")
        print("Modellhoehe:", float(arrays["hoehe"][index]))

        for stunde in range(1, stunden + 1):
            name = f"T_2M_{stunde:03d}"
            temperatur = dekodieren(
                arrays[name], 0.1, 273.15
            )[index] - 273.15

            print(
                (laufzeit + timedelta(
                    hours=stunde
                )).isoformat(),
                round(float(temperatur), 1),
                "Grad C"
            )

        print("ZEITREIHENIMPORT ERFOLGREICH")


if __name__ == "__main__":
    selbsttest()

    with tempfile.TemporaryDirectory() as tmp:
        erstellen(
            Path(tmp) / "icon_d2_zeitreihe.npz",
            stunden=6
        )
