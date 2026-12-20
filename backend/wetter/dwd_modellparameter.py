import json
import re
import tempfile
from pathlib import Path
from urllib.parse import urljoin

import httpx
import numpy as np

from backend.wetter import dwd_modellabruf as quelle
from backend.wetter.dwd_modellproduktion import (
    Produktionsabruf
)

BASIS = Path(__file__).resolve().parents[2]
ZIEL = BASIS / "daten/modellproduktion"

MODELLE = {
    "icon-d2": "icon_d2",
    "icon-eu": "icon_eu",
    "icon": "icon_global"
}

INTERVALLFELDER = (
    "TOT_PREC",
    "SNOW_GSP",
    "SNOW_CON",
    "ASWDIR_S",
    "ASWDIFD_S",
    "VMAX_10M"
)


def paket_finden(name):

    basis = ZIEL if name == "icon_d2" else ZIEL / name

    pakete = sorted(
        basis.glob("*/manifest.json"),
        reverse=True
    )

    if not pakete:
        raise ValueError("Modellpaket fehlt: " + name)

    pfad = pakete[0]

    return pfad.parent, json.loads(
        pfad.read_text(encoding="utf-8")
    )


def intervalle_pruefen(ordner, manifest):

    print("\n===== ZEITINTERVALLE =====")

    for eintrag in manifest["stunden"][:3]:

        with np.load(
            ordner / eintrag["datei"],
            allow_pickle=False
        ) as paket:

            meta = json.loads(
                paket["metadaten"].item()
            )

        print("Prognosestunde:", eintrag["stunde"])

        for feld in meta["felder"]:

            if feld["dwd_parameter"] in INTERVALLFELDER:

                print(
                    feld["dwd_parameter"],
                    json.dumps(feld, ensure_ascii=True)
                )


def bodenschichten(abruf, modell, manifest, ordner):

    basis = (
        quelle.BASE + modell
        + "/p/T_SO/lvt1/"
    )

    ebenen = abruf.links(basis)

    lauf = manifest["modelllauf_utc"][:16]

    print("\n===== BODENSCHICHTEN =====")
    print("Verfuegbare Ebenen:", list(ebenen))

    stunde = manifest["stunden"][0]["stunde"]
    stufe = f"PT{stunde:03d}H00M.grib2"

    ergebnisse = []

    with tempfile.TemporaryDirectory() as tmp:

        for ebene, url in ebenen.items():

            if not re.fullmatch(r"\d+(?:\.\d+)?", ebene):
                continue

            laeufe = abruf.links(
                urljoin(url, "r/")
            )

            if lauf not in laeufe:
                continue

            stufen = abruf.links(
                urljoin(laeufe[lauf], "s/")
            )

            if stufe not in stufen:
                continue

            felder = abruf.datei(
                stufen[stufe],
                Path(tmp) / "boden.grib2"
            )

            for feld in felder:

                if feld["gitterkennung"] != manifest["gitterkennung"]:
                    raise ValueError(
                        "Bodengitter abweichend"
                    )

                werte = feld["werte"]
                gueltig = np.isfinite(werte)

                if not gueltig.any():
                    raise ValueError("Bodenfeld leer")

                info = {
                    k: v for k, v in feld.items()
                    if k != "werte"
                }

                info["ebene"] = ebene
                info["punkte"] = int(werte.size)
                info["minimum"] = float(
                    np.min(werte[gueltig])
                )
                info["maximum"] = float(
                    np.max(werte[gueltig])
                )

                ergebnisse.append(info)

                print(
                    json.dumps(
                        info, ensure_ascii=True
                    ),
                    flush=True
                )

            if len(ergebnisse) >= 4:
                break

    if not ergebnisse:
        raise ValueError(
            "Keine Bodenschicht erfolgreich gelesen"
        )

    return ergebnisse


def hauptprogramm():

    quelle.DATEILIMIT = 64 * 1024 * 1024
    quelle.GESAMTLIMIT = 192 * 1024 * 1024

    ergebnisse = {}
    fehler = []

    with httpx.Client(
        timeout=90,
        follow_redirects=True
    ) as client:

        abruf = Produktionsabruf(client)

        for modell, name in MODELLE.items():

            print(
                "\n===== MODELL:", name, "=====",
                flush=True
            )

            try:

                ordner, manifest = paket_finden(name)

                print(
                    "Modelllauf:",
                    manifest["modelllauf_utc"]
                )

                intervalle_pruefen(ordner, manifest)

                ergebnisse[name] = bodenschichten(
                    abruf, modell, manifest, ordner
                )

                print(
                    "Bodenschichten erfolgreich:",
                    len(ergebnisse[name])
                )

            except Exception as exc:

                fehler.append(name)

                print(
                    "MODELLFEHLER:",
                    name,
                    type(exc).__name__,
                    str(exc)
                )

                if isinstance(exc, httpx.HTTPStatusError):
                    if exc.response.status_code in (429, 503):
                        print(
                            "ABRUFPAUSE:",
                            exc.response.headers.get(
                                "Retry-After",
                                "nicht angegeben"
                            )
                        )
                        break

    print("\n===== GESAMTERGEBNIS =====")

    for name in MODELLE.values():

        print(
            name,
            "OK" if name in ergebnisse
            else "NICHT ERFOLGREICH"
        )

    print("Download Bytes:", abruf.bytes)

    if fehler or len(ergebnisse) != 3:
        raise SystemExit(1)

    print("MODELLPARAMETERPRUEFUNG ERFOLGREICH")


if __name__ == "__main__":
    hauptprogramm()
