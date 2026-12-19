import json
import os
import time
import tempfile
import argparse

from pathlib import Path
from datetime import datetime, timezone
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from dwd_verzeichnis_cache import verzeichnis_erfassen
from dwd_gesamtabruf import bereits_erfasst, abrufen
from dwd_leerdateien import leerdatei_laden
from dwd_cache import cache_laden

BASIS = Path(__file__).resolve().parents[2]

PFAD = BASIS / "daten/messdaten/dwd_update_status.json"

ERFOLG = {
    "aktualisiert",
    "unveraendert",
    "keine_messdaten"
}


def jetzt():

    return datetime.now(timezone.utc).isoformat()


def status_laden():

    if not PFAD.exists():
        return {}

    return json.loads(PFAD.read_text(encoding="utf-8"))


def status_speichern(daten):

    PFAD.parent.mkdir(parents=True, exist_ok=True)

    fd, temp = tempfile.mkstemp(
        dir=PFAD.parent,
        suffix=".tmp"
    )

    try:

        with os.fdopen(fd, "w", encoding="utf-8") as datei:

            json.dump(
                daten,
                datei,
                ensure_ascii=False,
                indent=2,
                allow_nan=False
            )

        os.replace(temp, PFAD)

    finally:

        if os.path.exists(temp):
            os.unlink(temp)


def signatur(datei):

    return [
        datei["geaendert"],
        datei["dateigroesse_bytes"]
    ]


def auftraege_erstellen(verzeichnis, stand):

    auftraege = []

    for bereich, dateien in verzeichnis["messnetze"].items():

        for sid, datei in sorted(dateien.items()):

            schluessel = bereich + "/" + sid

            if (
                stand.get(schluessel) != signatur(datei)
                or not bereits_erfasst(bereich, sid)
            ):

                auftraege.append((bereich, sid))

    return auftraege



def cloud_auftraege(auftraege, geprueft, prioritaet, limit):

    from collections import defaultdict, deque

    gruppen = defaultdict(list)

    for auftrag in auftraege:
        gruppen[auftrag[0]].append(auftrag)

    for netz, liste in gruppen.items():
        liste.sort(
            key=lambda a: (
                geprueft.get(a[0] + "/" + a[1], ""),
                prioritaet(a)
            )
        )
        gruppen[netz] = deque(liste)

    gewichte = {
        "air_temperature": 30,
        "extreme_temperature": 25,
        "precipitation": 25,
        "wind": 10,
        "extreme_wind": 8,
        "solar": 2
    }

    ergebnis = []

    for netz, gewicht in gewichte.items():
        gruppe = gruppen.get(netz, deque())
        kontingent = limit * gewicht // 100

        for _ in range(min(kontingent, len(gruppe))):
            ergebnis.append(gruppe.popleft())

    rest = [
        a for gruppe in gruppen.values()
        for a in gruppe
    ]

    rest.sort(
        key=lambda a: (
            geprueft.get(a[0] + "/" + a[1], ""),
            prioritaet(a)
        )
    )

    ergebnis.extend(rest[:max(0, limit - len(ergebnis))])

    print("Cloud-Abrufverteilung:", dict(
        Counter(a[0] for a in ergebnis)
    ))

    return ergebnis


def aktualisieren(limit=0):

    start = time.monotonic()

    alt = status_laden()

    stand = alt.get("dateien", {})
    geprueft = alt.get("geprueft", {})

    verzeichnis = verzeichnis_erfassen()

    auftraege = auftraege_erstellen(
        verzeichnis, stand
    )

    offen = len(auftraege)

    if limit:

        def prioritaet(auftrag):

            bereich, sid = auftrag

            try:
                cache = cache_laden(bereich, sid)

                if not cache:
                    return float("-inf")

                zeiten = [
                    datetime.fromisoformat(
                        m["messzeit_utc"]
                    ).timestamp()
                    for m in cache["daten"]["messwerte"].values()
                    if m and m.get("plausibel") is True
                ]

                return max(zeiten) if zeiten else float("-inf")

            except (OSError, ValueError, KeyError, TypeError):
                return float("-inf")

        if os.environ.get("GITHUB_ACTIONS") == "true":
            auftraege = cloud_auftraege(
                auftraege, geprueft, prioritaet, limit
            )

        auftraege = auftraege[:limit]

    print("Offene Aktualisierungen:", offen)
    print("Geplanter Abruf:", len(auftraege))

    statistik = Counter()
    download = 0

    logs = BASIS / "logs/messdaten"
    logs.mkdir(parents=True, exist_ok=True)

    logpfad = logs / (
        "dwd_update_"
        + datetime.now().strftime("%Y%m%d_%H%M%S_%f")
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

                schluessel = bereich + "/" + sid
                # Abrufversuch fuer faire Rotation erfassen.
                # Erfolgreiche Dateistaende bleiben separat in stand.
                geprueft[schluessel] = jetzt()

                if (
                    status in ERFOLG
                    and bereits_erfasst(bereich, sid)
                ):

                    stand[schluessel] = signatur(
                        verzeichnis["messnetze"][bereich][sid]
                    )

                else:

                    stand.pop(schluessel, None)

                zeile = (
                    f"{nummer}/{len(auftraege)} | "
                    f"{bereich} | {sid} | "
                    f"{status} | {fehler}"
                )

                log.write(zeile + "\n")
                log.flush()

                if (
                    nummer % 25 == 0
                    or nummer == len(auftraege)
                    or status not in ERFOLG
                ):

                    print(zeile, flush=True)

                if nummer % 100 == 0:

                    status_speichern({
                        "letzte_sicherung_utc": jetzt(),
                        "dateien": stand,
                        "geprueft": geprueft
                    })

    status_speichern({
        "letzter_durchlauf_utc": jetzt(),
        "dateien": stand,
        "geprueft": geprueft,
        "statistik": dict(statistik),
        "download_bytes": download
    })

    print("\n===== DWD UPDATE STATISTIK =====")

    for name, anzahl in statistik.items():
        print(name + ":", anzahl)

    print("Bestaetigte Dateistaende:", len(stand))
    print("Download:", round(download / 1024, 2), "KB")
    print("Dauer:", round(time.monotonic() - start, 1), "Sekunden")
    print("Protokoll:", logpfad)
    print("AKTUALISIERUNGSLAUF BEENDET")


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument("--limit", type=int, default=0)

    args = parser.parse_args()

    if args.limit < 0:
        parser.error("Limit darf nicht negativ sein")

    aktualisieren(args.limit)
