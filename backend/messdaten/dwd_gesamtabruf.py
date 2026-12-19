import argparse
import time

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from dwd_aktualisierung import aktualisiere_station
from dwd_verzeichnis_cache import verzeichnis_erfassen
from dwd_cache import cache_laden
from dwd_leerdateien import leerdatei_laden


def bereits_erfasst(bereich, sid):

    try:
        return bool(
            cache_laden(bereich, sid)
            or leerdatei_laden(bereich, sid)
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def abrufen(auftrag):

    bereich, sid = auftrag

    try:

        ergebnis = aktualisiere_station(bereich, sid)

        return (
            bereich,
            sid,
            ergebnis["status"],
            ergebnis.get("download_bytes") or 0,
            ergebnis.get("abruffehler", "")
        )

    except Exception as fehler:

        return bereich, sid, "fehler", 0, str(fehler)

    finally:

        time.sleep(0.5)


def hauptprogramm():

    parser = argparse.ArgumentParser()

    parser.add_argument("--limit", type=int, default=0)

    args = parser.parse_args()

    if args.limit < 0:
        parser.error("Limit darf nicht negativ sein")

    start = time.monotonic()

    verzeichnis = verzeichnis_erfassen()

    auftraege = [
        (bereich, sid)
        for bereich, dateien in verzeichnis["messnetze"].items()
        for sid in sorted(dateien)
        if not bereits_erfasst(bereich, sid)
    ]

    print("Offene Quelldateien:", len(auftraege))

    if args.limit:
        auftraege = auftraege[:args.limit]

    print("Geplanter Abruf:", len(auftraege))
    print("Parallele Abrufe: 3")

    statistik = Counter()
    download = 0

    logs = (
        Path(__file__).resolve().parents[2]
        / "logs" / "messdaten"
    )

    logs.mkdir(parents=True, exist_ok=True)

    logpfad = logs / (
        "dwd_gesamtabruf_"
        + datetime.now().strftime("%Y%m%d_%H%M%S")
        + ".log"
    )

    with logpfad.open("x", encoding="utf-8") as log:

        with ThreadPoolExecutor(max_workers=3) as pool:

            for nummer, ergebnis in enumerate(
                pool.map(abrufen, auftraege), 1
            ):

                bereich, sid, status, groesse, fehler = ergebnis

                statistik[status] += 1
                download += groesse

                zeile = (
                    f"{nummer}/{len(auftraege)} | "
                    f"{bereich} | {sid} | "
                    f"{status} | {fehler}"
                )

                log.write(zeile + "\n")
                log.flush()

                if (
                    nummer % 10 == 0
                    or nummer == len(auftraege)
                    or status in {"fehler", "cache_notbetrieb"}
                ):
                    print(zeile, flush=True)

    print("-----------------------------------")
    print("===== DWD ABRUFSTATISTIK =====")

    for status, anzahl in statistik.items():
        print(status + ":", anzahl)

    print("Download:", round(download / 1024 / 1024, 2), "MB")
    print("Dauer:", round(time.monotonic() - start, 1), "Sekunden")
    print("Protokoll:", logpfad)
    print("ABRUFLAUF BEENDET")


if __name__ == "__main__":
    hauptprogramm()
