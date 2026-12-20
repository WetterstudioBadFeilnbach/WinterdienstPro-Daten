import json
import hashlib
import os
import tempfile
import zipfile

from pathlib import Path
from datetime import datetime, timezone

BASIS = Path(__file__).resolve().parents[2]

QUELLE = BASIS / "daten/modellspeicher"
ZIEL = BASIS / "daten/modellcloud"

MODELLE = (
    "icon_d2",
    "icon_eu",
    "icon_global"
)

MAX_PAKET_BYTES = 256 * 1024 * 1024
MAX_KACHEL_BYTES = 16 * 1024 * 1024


def lesen(pfad):

    return json.loads(
        pfad.read_text(encoding="utf-8")
    )


def sha256(pfad):

    h = hashlib.sha256()

    with pfad.open("rb") as datei:

        for block in iter(
            lambda: datei.read(1048576), b""
        ):
            h.update(block)

    return h.hexdigest()


def dateiinfo(pfad):

    return {
        "datei": pfad.name,
        "bytes": pfad.stat().st_size,
        "sha256": sha256(pfad)
    }


def schreiben(pfad, daten):

    tmp = pfad.with_suffix(".tmp")

    tmp.write_text(
        json.dumps(
            daten,
            indent=2,
            allow_nan=False
        ),
        encoding="utf-8"
    )

    os.replace(tmp, pfad)


def modell_exportieren(modell, ziel):

    basis = QUELLE / modell

    aktuell = lesen(
        basis / "aktuell.json"
    )

    ordner = basis / aktuell["ordner"]

    indexpfad = ordner / "index.json"
    index = lesen(indexpfad)

    if index["modell"] != modell:
        raise ValueError(
            "Modellkennung abweichend"
        )

    if (
        index["modelllauf_utc"]
        != aktuell["modelllauf_utc"]
    ):
        raise ValueError(
            "Modelllauf abweichend"
        )

    if not index["zeiten"]:
        raise ValueError(
            "Prognosezeiten fehlen"
        )

    zeiten = [
        datetime.fromisoformat(z)
        for z in index["zeiten"]
    ]

    if zeiten != sorted(set(zeiten)):
        raise ValueError(
            "Prognosezeiten ungueltig"
        )

    paketname = (
        modell + "_"
        + aktuell["ordner"]
        + ".zip"
    )

    paket = ziel / paketname

    dateien = [indexpfad]
    gesamt = indexpfad.stat().st_size

    for name, info in index["kacheln"].items():

        dateiname = info["datei"]

        if Path(dateiname).name != dateiname:
            raise ValueError(
                "Ungueltiger Kachelpfad"
            )

        pfad = ordner / dateiname

        if not pfad.is_file():
            raise ValueError(
                "Kachel fehlt: " + name
            )

        groesse = pfad.stat().st_size

        if groesse != info["bytes"]:
            raise ValueError(
                "Kachelgroesse abweichend"
            )

        if groesse > MAX_KACHEL_BYTES:
            raise ValueError(
                "Kachel zu gross"
            )

        if sha256(pfad) != info["sha256"]:
            raise ValueError(
                "Kachel beschaedigt"
            )

        dateien.append(pfad)
        gesamt += groesse

    if gesamt > MAX_PAKET_BYTES:
        raise ValueError(
            "Modellpaket zu gross"
        )

    with zipfile.ZipFile(
        paket,
        mode="w",
        compression=zipfile.ZIP_STORED
    ) as archiv:

        for pfad in dateien:

            archiv.write(
                pfad,
                arcname=pfad.name
            )

    with zipfile.ZipFile(
        paket, mode="r"
    ) as archiv:

        fehler = archiv.testzip()

        if fehler is not None:
            raise ValueError(
                "ZIP-Pruefung fehlgeschlagen"
            )

        if set(archiv.namelist()) != {
            p.name for p in dateien
        }:
            raise ValueError(
                "ZIP-Inhalt abweichend"
            )

    info = dateiinfo(paket)

    info.update({
        "modell": modell,
        "modelllauf_utc":
            index["modelllauf_utc"],
        "prognosebeginn_utc":
            index["zeiten"][0],
        "prognoseende_utc":
            index["zeiten"][-1],
        "prognosestunden":
            len(index["zeiten"]),
        "punkte": index["punkte"],
        "kacheln":
            len(index["kacheln"]),
        "testpaket":
            index.get("testpaket", True)
    })

    print("\nModell:", modell)
    print("Datei:", paket.name)
    print("Stunden:", info["prognosestunden"])
    print("Kacheln:", info["kacheln"])
    print(
        "Paket MiB:",
        round(info["bytes"] / 1048576, 2)
    )
    print("SHA256:", info["sha256"])
    print("Integritaet: OK")

    return info


def exportieren():

    ZIEL.mkdir(
        parents=True, exist_ok=True
    )

    with tempfile.TemporaryDirectory(
        dir=ZIEL
    ) as tmp:

        arbeit = Path(tmp)

        manifest = {
            "version": "0.1.0",
            "quelle":
                "Deutscher Wetterdienst - ICON",
            "erstellt_utc":
                datetime.now(
                    timezone.utc
                ).isoformat(),
            "testpaket": True,
            "einsatzfreigabe": False,
            "modelle": {}
        }

        for modell in MODELLE:

            manifest["modelle"][modell] = (
                modell_exportieren(
                    modell, arbeit
                )
            )

        gesamt = sum(
            m["bytes"]
            for m in manifest["modelle"].values()
        )

        manifest["gesamt_bytes"] = gesamt

        if gesamt > MAX_PAKET_BYTES:
            raise ValueError(
                "Gesamtes Cloudpaket zu gross"
            )

        schreiben(
            arbeit / "manifest.json",
            manifest
        )

        kennung = datetime.now(
            timezone.utc
        ).strftime("%Y%m%dT%H%M%SZ")

        ziel = ZIEL / kennung

        if ziel.exists():
            raise ValueError(
                "Exportordner existiert bereits"
            )

        os.replace(arbeit, ziel)

        schreiben(
            ZIEL / "aktuell.json",
            {
                "ordner": kennung,
                "manifest": "manifest.json"
            }
        )

        print("\n===== EXPORTERGEBNIS =====")
        print("Exportordner:", ziel)
        print("Modelle:", len(MODELLE))
        print(
            "Gesamt MiB:",
            round(gesamt / 1048576, 2)
        )
        print("CLOUDEXPORT ERFOLGREICH")
        print("KEIN OEFFENTLICHER UPLOAD")


if __name__ == "__main__":
    exportieren()
