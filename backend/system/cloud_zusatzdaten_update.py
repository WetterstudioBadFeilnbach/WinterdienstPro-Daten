import os
import argparse
import importlib
import json
import sys
import shutil
from pathlib import Path

BASIS = Path(__file__).resolve().parents[2]

DATEN = BASIS / "daten"
PAUSEN = DATEN / "cloud/abrufpausen.json"
DWD_PAUSE = DATEN / "messdaten/dwd_abrufpause.json"

MODULE = {
    'swis': ('backend.strassen.swis_dauerbetrieb', 'aktualisieren'),
    'radar': ('backend.radar.radar_dauerbetrieb', 'dauerbetrieb'),
    'schnee_de': ('backend.schnee.dwd_schneemessungen_aktuell', 'main'),
    'schnee_at': ('backend.schnee.geosphere_schneemessungen_aktuell', 'main'),
    'schnee_ch': ('backend.schnee.meteoschweiz_schneemessungen_aktuell', 'main'),
    'schnee_merge': ('backend.schnee.schneemessungen_alpenraum_aktuell', 'main'),
}


def pause_wiederherstellen(quelle, ziel):
    if not quelle.is_file():
        return

    daten = json.loads(quelle.read_text(encoding="utf-8-sig"))

    if not isinstance(daten, dict):
        raise RuntimeError("Ungueltige Abrufpause")

    ziel.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(quelle, ziel)


def pausen_sichern(ziel):
    ziel.mkdir(parents=True, exist_ok=True)

    for quelle, name in [
        (PAUSEN, "abrufpausen.json"),
        (DWD_PAUSE, "dwd_abrufpause.json")
    ]:
        if quelle.is_file():
            shutil.copyfile(quelle, ziel / name)


def modul_starten(name):
    modulname, funktion = MODULE[name]

    modulordner = BASIS.joinpath(*modulname.split(".")[:-1])
    sys.path.insert(0, str(modulordner))

    try:
        modul = importlib.import_module(modulname)
        abruf = getattr(modul, funktion)
        abruf()
    finally:
        sys.path.remove(str(modulordner))


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--module",
        nargs="+",
        choices=list(MODULE)
    )

    parser.add_argument(
        "--ziel",
        type=Path,
        default=BASIS / "cloud-test/zusatzdaten"
    )

    parser.add_argument(
        "--pausen",
        type=Path,
        default=BASIS / "cloud-test/pausen"
    )

    parser.add_argument(
        "--nur-pruefen",
        action="store_true"
    )

    args = parser.parse_args()

    if args.nur_pruefen:
        print("Verfuegbare Cloudmodule:")

        for name, (modul, funktion) in MODULE.items():
            pfad = BASIS.joinpath(*modul.split(".")).with_suffix(".py")

            if not pfad.is_file():
                raise RuntimeError("Modul fehlt: " + name)

            compile(
                pfad.read_text(encoding="utf-8-sig"),
                str(pfad),
                "exec"
            )

            print(name, "OK")

        print("Schneemodule vorbereitet")
        print("Keine Wetterdienstanfragen")
        return

    if not args.module:
        parser.error("--module fehlt")

    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Abrufe nur im GitHub-Cloudbetrieb")

    from backend.system.cloud_zusatzdaten_export import exportieren

    pause_wiederherstellen(
        args.pausen / "abrufpausen.json",
        PAUSEN
    )

    pause_wiederherstellen(
        args.pausen / "dwd_abrufpause.json",
        DWD_PAUSE
    )

    fehler = []

    for name in args.module:
        try:
            print("CLOUDMODUL START:", name, flush=True)

            modul_starten(name)

            paket = {
                "swis": "swis",
                "radar": "radar",
                "schnee_merge": "schnee"
            }.get(name)

            if paket:
                print(exportieren(paket, args.ziel))

            print("CLOUDMODUL OK:", name, flush=True)

        except Exception as exc:
            fehler.append(name)
            print("CLOUDMODUL FEHLER:", name, str(exc), flush=True)

        finally:
            pausen_sichern(args.pausen)

    if fehler:
        raise RuntimeError(
            "Fehlerhafte Module: " + ", ".join(fehler)
        )


if __name__ == "__main__":
    main()
