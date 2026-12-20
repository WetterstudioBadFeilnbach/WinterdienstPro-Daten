import bz2
import hashlib
import json
import os
import tempfile
from pathlib import Path
from datetime import datetime, timezone, timedelta

import numpy as np
import eccodes

VERSION = "0.1.0"
QUELLE = "Deutscher Wetterdienst - ICON"

MAX_DATEIGROESSE = 128 * 1024 * 1024


def grib_lesen(pfad):
    pfad = Path(pfad)

    if pfad.stat().st_size > MAX_DATEIGROESSE:
        raise ValueError("GRIB-Datei zu gross")

    daten = []

    oeffnen = bz2.open if pfad.suffix == ".bz2" else open

    with oeffnen(pfad, "rb") as datei:
        while True:
            gid = eccodes.codes_grib_new_from_file(datei)

            if gid is None:
                break

            try:
                werte = np.asarray(
                    eccodes.codes_get_values(gid),
                    dtype=np.float32
                )

                fehlwert = eccodes.codes_get(
                    gid, "missingValue"
                )

                werte[werte == fehlwert] = np.nan

                if not np.isfinite(werte).any():
                    raise ValueError("Keine gueltigen Werte")

                lauf = datetime.strptime(
                    str(eccodes.codes_get(gid, "dataDate"))
                    + str(eccodes.codes_get(
                        gid, "dataTime"
                    )).zfill(4),
                    "%Y%m%d%H%M"
                ).replace(tzinfo=timezone.utc)

                gueltig = datetime.strptime(
                    str(eccodes.codes_get(
                        gid, "validityDate"
                    ))
                    + str(eccodes.codes_get(
                        gid, "validityTime"
                    )).zfill(4),
                    "%Y%m%d%H%M"
                ).replace(tzinfo=timezone.utc)

                if gueltig < lauf:
                    raise ValueError("Ungueltige Modellzeit")

                daten.append({
                    "parameter": eccodes.codes_get(
                        gid, "shortName"
                    ),
                    "einheit": eccodes.codes_get(
                        gid, "units"
                    ),
                    "niveau": eccodes.codes_get(
                        gid, "typeOfLevel"
                    ),
                    "level": eccodes.codes_get(
                        gid, "level"
                    ),
                    "step_type": eccodes.codes_get(
                        gid, "stepType"
                    ),
                    "start_step": eccodes.codes_get(
                        gid, "startStep"
                    ),
                    "end_step": eccodes.codes_get(
                        gid, "endStep"
                    ),
                    "step_units": eccodes.codes_get(
                        gid, "stepUnits"
                    ),
                    "modelllauf_utc": lauf.isoformat(),
                    "gueltig_utc": gueltig.isoformat(),
                    "gittertyp": eccodes.codes_get(
                        gid, "gridType"
                    ),
                    "gitterkennung": eccodes.codes_get(
                        gid, "md5GridSection"
                    ),
                    "werte": werte
                })

            finally:
                eccodes.codes_release(gid)

    if not daten:
        raise ValueError("Keine GRIB-Nachrichten")

    return daten


def paket_speichern(ziel, modell, felder):
    ziel = Path(ziel)
    ziel.parent.mkdir(parents=True, exist_ok=True)

    if not felder:
        raise ValueError("Leeres Modellpaket")

    laeufe = {f["modelllauf_utc"] for f in felder}
    gitter = {f["gitterkennung"] for f in felder}

    if len(laeufe) != 1 or len(gitter) != 1:
        raise ValueError("Gemischte Modelllaeufe oder Gitter")

    lauf = datetime.fromisoformat(next(iter(laeufe)))
    jetzt = datetime.now(timezone.utc)

    if lauf > jetzt + timedelta(minutes=10):
        raise ValueError("Modelllauf liegt in der Zukunft")

    if jetzt - lauf > timedelta(hours=12):
        raise ValueError("Modelllauf zu alt")

    metadaten = {
        "version": VERSION,
        "quelle": QUELLE,
        "modell": modell,
        "erstellt_utc": jetzt.isoformat(),
        "modelllauf_utc": lauf.isoformat(),
        "gitterkennung": next(iter(gitter)),
        "felder": []
    }

    arrays = {}
    schluessel = set()

    for i, feld in enumerate(felder):
        name = f"feld_{i:04d}"

        kennung = (
            feld["parameter"],
            feld["niveau"],
            feld["level"],
            feld["gueltig_utc"],
            feld["start_step"],
            feld["end_step"],
            feld["step_type"]
        )

        if kennung in schluessel:
            raise ValueError("Doppeltes Modellfeld")

        schluessel.add(kennung)

        werte = np.asarray(
            feld["werte"], dtype=np.float32
        )

        arrays[name] = werte

        info = {
            k: v for k, v in feld.items()
            if k != "werte"
        }

        info["array"] = name
        info["anzahl"] = int(werte.size)
        info["gueltige_werte"] = int(
            np.isfinite(werte).sum()
        )

        metadaten["felder"].append(info)

    arrays["metadaten"] = np.asarray(
        json.dumps(metadaten, allow_nan=False)
    )

    fd, tmp = tempfile.mkstemp(
        suffix=".npz", dir=ziel.parent
    )
    os.close(fd)

    try:
        np.savez_compressed(tmp, **arrays)

        with np.load(tmp, allow_pickle=False) as test:
            meta = json.loads(
                test["metadaten"].item()
            )

            for info in meta["felder"]:
                werte = test[info["array"]]

                if werte.size != info["anzahl"]:
                    raise ValueError("Paketpruefung fehlgeschlagen")

        os.replace(tmp, ziel)

    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

    return {
        "datei": str(ziel),
        "bytes": ziel.stat().st_size,
        "felder": len(felder),
        "sha256": hashlib.sha256(
            ziel.read_bytes()
        ).hexdigest()
    }


def selbsttest():
    jetzt = datetime.now(timezone.utc).replace(
        minute=0, second=0, microsecond=0
    ).isoformat()

    feld = {
        "parameter": "2t",
        "einheit": "K",
        "niveau": "heightAboveGround",
        "level": 2,
        "step_type": "instant",
        "start_step": 0,
        "end_step": 0,
        "step_units": 1,
        "modelllauf_utc": jetzt,
        "gueltig_utc": jetzt,
        "gittertyp": "test",
        "gitterkennung": "synthetisch",
        "werte": np.array(
            [273.15, 274.15, np.nan],
            dtype=np.float32
        )
    }

    with tempfile.TemporaryDirectory() as ordner:
        ziel = Path(ordner) / "modell.npz"

        print(paket_speichern(
            ziel, "icon_d2", [feld]
        ))

        with np.load(ziel, allow_pickle=False) as paket:
            assert np.allclose(
                paket["feld_0000"],
                feld["werte"],
                equal_nan=True
            )

        print("Kompression und Datenintegritaet: OK")

        try:
            paket_speichern(
                ziel, "icon_d2", [feld, feld]
            )
        except ValueError:
            print("Doppelte Modellfelder: Schutz OK")
        else:
            raise AssertionError("Duplikatschutz fehlt")

        try:
            paket_speichern(
                ziel, "icon_d2", []
            )
        except ValueError:
            print("Leere Datenpakete: Schutz OK")
        else:
            raise AssertionError("Leerpaketschutz fehlt")

        with np.load(ziel, allow_pickle=False) as paket:
            assert "feld_0000" in paket

        print("Bestehendes Paket bleibt erhalten: OK")

    print("SELBSTTEST ERFOLGREICH")


if __name__ == "__main__":
    selbsttest()
