import argparse
import gzip
import json
import os
import subprocess
import sys
import tempfile

from pathlib import Path
from datetime import datetime, timezone
from collections import Counter

from backend.system.cloud_daten import paket_pruefen

BASIS = Path(__file__).resolve().parents[2]
DATEN = BASIS / "daten/messdaten"

NETZE = (
    "air_temperature",
    "precipitation",
    "wind",
    "extreme_wind",
    "extreme_temperature",
    "solar"
)


def atomar_speichern(pfad, inhalt):

    pfad.parent.mkdir(parents=True, exist_ok=True)

    fd, temp = tempfile.mkstemp(dir=pfad.parent)

    try:
        with os.fdopen(fd, "wb") as f:
            f.write(inhalt)

        os.replace(temp, pfad)

    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def json_bytes(daten):

    return json.dumps(
        daten,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":")
    ).encode("utf-8")


def exportieren(ziel):

    jetzt = datetime.now(timezone.utc)

    dateien = {
        "dwd_stationen.json": json.loads(
            (DATEN / "dwd_stationen.json").read_text(
                encoding="utf-8-sig"
            )
        )
    }

    statistik = Counter()
    messalter = Counter()

    for netz in NETZE:

        for p in sorted(
            (DATEN / "cache" / netz).glob("*.json")
        ):

            if len(p.stem) != 5 or not p.stem.isascii() or not p.stem.isdigit():
                continue

            daten = json.loads(
                p.read_text(encoding="utf-8-sig")
            )

            dateien[f"cache/{netz}/{p.name}"] = daten
            statistik[netz] += 1

            for m in daten["daten"]["messwerte"].values():

                if not m or m.get("plausibel") is not True:
                    continue

                zeit = datetime.fromisoformat(
                    m["messzeit_utc"]
                )

                alter = (jetzt - zeit).total_seconds() / 60

                status = (
                    "zeitfehler" if alter < 0
                    else "aktuell" if alter <= 60
                    else "verzoegert" if alter <= 180
                    else "veraltet"
                )

                messalter[status] += 1

    paket = {
        "quelle": "Deutscher Wetterdienst - CDC",
        "lizenz": "CC BY 4.0",
        "erstellt_utc": jetzt.isoformat(),
        "dateien": dateien
    }

    roh = gzip.compress(json_bytes(paket), compresslevel=6)

    paket_pruefen(roh)

    status = {
        "quelle": paket["quelle"],
        "lizenz": paket["lizenz"],
        "paket_erstellt_utc": jetzt.isoformat(),
        "stationsdateien": sum(statistik.values()),
        "messnetze": dict(statistik),
        "messalter": dict(messalter),
        "paket_bytes": len(roh)
    }

    atomar_speichern(ziel / "messdaten.json.gz", roh)
    atomar_speichern(ziel / "status.json", json_bytes(status))

    print(json.dumps(status, indent=2))
    print("DATENPAKET ERFOLGREICH ERSTELLT")


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--ziel", required=True)
    parser.add_argument("--nur-export", action="store_true")
    parser.add_argument("--limit", type=int, default=100)

    args = parser.parse_args()
    ziel = Path(args.ziel).resolve()

    if not 1 <= args.limit <= 300:
        parser.error("Abruflimit muss zwischen 1 und 300 liegen")

    if not args.nur_export:

        if os.environ.get("GITHUB_ACTIONS") != "true":
            raise RuntimeError(
                "Online-Aktualisierung nur in GitHub Actions"
            )

        paket = paket_pruefen(
            (ziel / "messdaten.json.gz").read_bytes()
        )

        for name, daten in paket["dateien"].items():
            atomar_speichern(
                DATEN / name,
                json_bytes(daten)
            )

        pausendatei = ziel / "abrufpause.json"
        pause_lokal = DATEN / "dwd_abrufpause.json"

        if pausendatei.is_file():
            pause = json.loads(
                pausendatei.read_text(encoding="utf-8")
            )

            import time
            import math

            bis = float(pause["pause_bis"])

            if not math.isfinite(bis):
                raise RuntimeError("Ungueltige Abrufpause")

            atomar_speichern(
                pause_lokal,
                json_bytes(pause)
            )

            if bis > time.time():
                print(
                    "DWD Abrufpause aktiv - kein Datenabruf"
                )
                return

        fortschritt = ziel / "fortschritt.json"

        if fortschritt.is_file():
            stand = json.loads(
                fortschritt.read_text(encoding="utf-8")
            )

            if not isinstance(stand.get("dateien"), dict):
                raise RuntimeError("Ungueltiger Fortschritt")

            atomar_speichern(
                DATEN / "dwd_update_status.json",
                json_bytes(stand)
            )

        try:
            subprocess.run(
                [
                    sys.executable,
                    str(BASIS / "backend/messdaten/dwd_update.py"),
                    "--limit",
                    str(args.limit)
                ],
                cwd=BASIS,
                check=True,
                timeout=600
            )

        finally:
            if pause_lokal.is_file():
                atomar_speichern(
                    pausendatei,
                    pause_lokal.read_bytes()
                )

        fortschritt_neu = json.loads(
            (DATEN / "dwd_update_status.json").read_text(
                encoding="utf-8"
            )
        )

        atomar_speichern(
            ziel / "fortschritt.json",
            json_bytes(fortschritt_neu)
        )

    exportieren(ziel)


if __name__ == "__main__":
    main()
