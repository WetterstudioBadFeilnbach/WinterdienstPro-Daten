import argparse
import base64
import gzip
import json
import os
import tempfile

from pathlib import Path
from datetime import datetime, timezone

from backend.system import cloud_zusatzdaten as importer

BASIS = Path(__file__).resolve().parents[2]

QUELLEN = {
    "sichtweite":
        BASIS / "daten/messdaten/sichtweite/sichtweiten_aktuell.json",
    "swis":
        BASIS / "daten/strassen/swis/swis_stationen_test_automatik.json",
    "schnee":
        BASIS / "daten/inversionskompass/schneemessungen_alpenraum_aktuell.json"
}




def json_laden(pfad):
    return json.loads(pfad.read_text(encoding="utf-8-sig"))


def radar_sammeln():
    ordner = BASIS / "daten/radar/verarbeitet"
    jetzt = datetime.now(timezone.utc)
    dateien = {}

    for pfad in sorted(
        ordner.glob("radar_*.json"), reverse=True
    ):
        try:
            daten = json_laden(pfad)

            zeit = datetime.fromisoformat(
                daten["messzeit_utc"]
            )

            alter = (jetzt - zeit).total_seconds() / 60

            if not 0 <= alter <= 120:
                continue

            kennung = zeit.astimezone(
                timezone.utc
            ).strftime("%Y%m%d_%H%M")

            if pfad.name != f"radar_{kennung}.json":
                continue

            if daten["bild"] != f"radar_{kennung}.png":
                continue

            if daten["abdeckung"] != f"abdeckung_{kennung}.png":
                continue

            bilder = {}

            for feld in ("bild", "abdeckung"):
                name = daten[feld]
                bild = ordner / name

                if bild.stat().st_size > 5 * 1024 * 1024:
                    raise ValueError("Radarbild zu gross")

                bilder[name] = base64.b64encode(
                    bild.read_bytes()
                ).decode("ascii")

            dateien.update(bilder)
            dateien[pfad.name] = daten

            if len(dateien) >= 72:
                break

        except (OSError, ValueError, KeyError, TypeError):
            continue

    if not dateien:
        raise ValueError("Keine vollstaendigen Radaraufnahmen")

    return dateien


def exportieren(modul, ziel):
    if modul == "radar":
        dateien = radar_sammeln()
    else:
        pfad = QUELLEN[modul]


        daten = json_laden(pfad)

        dateien = {
            pfad.name: daten
        }

    paket = {
        "modul": modul,
        "erstellt_utc": datetime.now(timezone.utc).isoformat(),
        "dateien": dateien
    }

    roh = gzip.compress(
        json.dumps(
            paket,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":")
        ).encode("utf-8")
    )

    importer.paket_pruefen(roh, modul)

    ziel.mkdir(parents=True, exist_ok=True)
    datei = ziel / (modul + ".json.gz")

    fd, tmp = tempfile.mkstemp(dir=ziel)

    try:
        with os.fdopen(fd, "wb") as f:
            f.write(roh)
        os.replace(tmp, datei)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

    return {
        "modul": modul,
        "dateien": len(dateien),
        "bytes": len(roh),
        "paket": datei.name
    }


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--ziel", required=True)

    parser.add_argument(
        "--module",
        nargs="+",
        choices=["sichtweite", "swis", "radar", "schnee"],
        required=True
    )

    args = parser.parse_args()
    ziel = Path(args.ziel).resolve()
    fehler = 0

    for modul in args.module:
        try:
            print("EXPORT OK:", exportieren(modul, ziel))
        except Exception as exc:
            fehler += 1
            print("EXPORT NICHT VERFUEGBAR:", modul, str(exc))

    print("Fehlgeschlagene Module:", fehler)

    return 1 if fehler else 0


if __name__ == "__main__":
    raise SystemExit(main())
