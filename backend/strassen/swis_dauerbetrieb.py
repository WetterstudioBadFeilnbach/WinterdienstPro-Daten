from backend.system.cloud_abrufschutz import geschuetzt_get
import json
import os
import math
import sys
import time
import traceback
import tempfile

from pathlib import Path
from datetime import datetime, timezone
from contextlib import redirect_stdout, redirect_stderr

BASIS = Path(__file__).resolve().parents[2]
ORDNER = BASIS / "daten/strassen/swis"
LOGS = BASIS / "logs/swis"


def dekodieren(daten):

    import eccodes as ec

    position = 0
    nachrichten = []

    while True:

        start = daten.find(b"BUFR", position)

        if start < 0:
            break

        laenge = int.from_bytes(
            daten[start+4:start+7], "big"
        )

        ende = start + laenge

        if laenge < 12 or ende > len(daten):
            raise ValueError("BUFR Laengenfehler")

        nachricht = daten[start:ende]

        if nachricht[-4:] != b"7777":
            raise ValueError("BUFR Endkennung fehlt")

        gid = ec.codes_new_from_message(nachricht)

        try:

            ec.codes_set(gid, "unpack", 1)

            n = ec.codes_get(gid, "numberOfSubsets")
            felder = []

            iterator = ec.codes_bufr_keys_iterator_new(gid)

            try:

                while ec.codes_bufr_keys_iterator_next(iterator):

                    key = ec.codes_bufr_keys_iterator_get_name(iterator)

                    try:
                        roh = ec.codes_get_array(gid, key)

                        werte = (
                            roh.tolist()
                            if hasattr(roh, "tolist")
                            else list(roh)
                        )

                    except Exception:
                        continue

                    werte = [
                        None
                        if isinstance(w, (int, float))
                        and (
                            not math.isfinite(w)
                            or w <= -1e90
                            or w == 2147483647
                        )
                        else w
                        for w in werte
                    ]

                    metadaten = {}

                    for attribut in ("code", "units"):
                        try:
                            metadaten[attribut] = ec.codes_get(
                                gid, key + "->" + attribut
                            )
                        except Exception:
                            metadaten[attribut] = None

                    felder.append({
                        "parameter": key,
                        "werte": werte,
                        "deskriptor": metadaten["code"],
                        "einheit": metadaten["units"]
                    })

            finally:
                ec.codes_bufr_keys_iterator_delete(iterator)

            kennungen = [
                f for f in felder
                if f["parameter"].split("#")[-1]
                == "shortStationName"
            ]

            if len(kennungen) != n:
                raise ValueError(
                    "Unerwartete Stationsstruktur"
                )

            if any(
                len(f["werte"]) != 1
                for f in kennungen
            ):
                raise ValueError(
                    "Unerwartete Stationsfelder"
                )

            nachrichten.append({
                "datensaetze": n,
                "felder": felder
            })

        finally:
            ec.codes_release(gid)

        position = ende

    if not nachrichten:
        raise ValueError("Keine BUFR Nachrichten")

    return nachrichten


def speichern(pfad, daten):

    temp = pfad.with_suffix(".json.part")

    temp.write_text(
        json.dumps(
            daten,
            ensure_ascii=False,
            allow_nan=False
        ),
        encoding="utf-8"
    )

    os.replace(temp, pfad)


def aktualisieren():

    import httpx
    from swis_import_v2 import importieren

    start = time.monotonic()

    bestandspfad = max(
        ORDNER.glob("swis_korrigiert_*.json"),
        key=lambda p: p.stat().st_mtime
    )

    bestand = json.loads(
        bestandspfad.read_text(encoding="utf-8")
    )

    berichte = []
    fehler = []
    erfolgreich = 0

    with httpx.Client(
        timeout=30,
        follow_redirects=True
    ) as client:

        for bericht in bestand["berichte"]:

            quelle = bericht["quelle"]

            try:

                r = geschuetzt_get(client.get, quelle)
                r.raise_for_status()

                nachrichten = dekodieren(r.content)

                berichte.append({
                    "region": bericht["region"],
                    "quelle": quelle,
                    "nachrichten": nachrichten
                })

                erfolgreich += 1

                print("OK:", bericht["region"], quelle)

            except Exception as exc:

                fehler.append(f"{quelle}: {exc}")

                # Letzte vorhandene Messung behalten.
                # Originale Messzeit bleibt unveraendert.
                berichte.append(bericht)

                print("FEHLER:", quelle, exc)

    if erfolgreich == 0:
        raise RuntimeError("Alle SWIS Abrufe fehlgeschlagen")

    jetzt = datetime.now(timezone.utc)

    daten = {
        "quelle": "DWD SWIS",
        "abruf_utc": jetzt.isoformat(),
        "datensaetze": sum(
            n["datensaetze"]
            for b in berichte
            for n in b["nachrichten"]
        ),
        "berichte": berichte,
        "fehler": fehler
    }

    with tempfile.TemporaryDirectory(dir=ORDNER) as temp:

        eingabe = Path(temp) / "rohdaten.json"
        ausgabe = Path(temp) / "stationen.json"

        speichern(eingabe, daten)

        importieren(
            datei=eingabe,
            ziel=ausgabe
        )

        messungen = json.loads(
            ausgabe.read_text(encoding="utf-8")
        )

        stationen = messungen["stationen"]

        if not stationen:
            raise RuntimeError("Keine SWIS Stationen")

        messungen["abruffehler"] = len(fehler)

        messungen["abruf_utc"] = jetzt.isoformat()

        aktuell = sum(
            s["status"] == "aktuell"
            for s in stationen
        )

        if aktuell == 0:
            raise RuntimeError(
                "Keine zeitlich aktuellen SWIS Messungen"
            )

        speichern(
            ORDNER / "swis_stationen_test_automatik.json",
            messungen
        )

        speichern(
            ORDNER / "swis_korrigiert_automatik.json",
            daten
        )

    print("===== SWIS AKTUALISIERUNG =====")
    print("Erfolgreiche Quellen:", erfolgreich)
    print("Abruffehler:", len(fehler))
    print("Stationen:", len(stationen))
    print("Aktuelle Stationsdatensaetze:", aktuell)
    print("Dauer:", round(time.monotonic() - start, 1))

    if fehler:
        raise RuntimeError(
            "Teilweise aktualisiert - Wiederholung erforderlich"
        )

    print("SWIS DAUERBETRIEB ERFOLGREICH")


if __name__ == "__main__":

    LOGS.mkdir(parents=True, exist_ok=True)

    log = LOGS / (
        "swis_" + datetime.now().strftime("%Y-%m-%d") + ".log"
    )

    with log.open(
        "a", encoding="utf-8", buffering=1
    ) as protokoll:

        with redirect_stdout(protokoll), redirect_stderr(protokoll):

            print("=" * 50)
            print("START:", datetime.now().astimezone().isoformat())

            try:
                aktualisieren()
            except Exception:
                traceback.print_exc()
                sys.exit(1)
            finally:
                print("ENDE:", datetime.now().astimezone().isoformat())
