import json
import os
import math
import hashlib
import tempfile
from pathlib import Path
from datetime import datetime, timezone

import numpy as np

BASIS = Path(__file__).resolve().parents[2]
QUELLE = BASIS / "daten/modellaufbereitung"
ZIEL = BASIS / "daten/modellspeicher"

MODELLE = (
    "icon_d2",
    "icon_eu",
    "icon_global"
)

FELDER = (
    "T_2M",
    "TD_2M",
    "RELHUM_2M",
    "T_G",
    "T_SO_0CM",
    "T_SO_6CM",
    "U_10M",
    "V_10M",
    "VMAX_10M",
    "CLCT",
    "PS",
    "TOT_PREC_1H",
    "SNOW_GSP_1H",
    "SNOW_CON_1H",
    "H_SNOW",
    "ASWDIR_S_1H",
    "ASWDIFD_S_1H",
    "WW"
)

FEHLWERT = -32768
KACHELGROESSE = 0.5
MAX_KACHEL_BYTES = 16 * 1024 * 1024


def lesen(pfad):

    return json.loads(
        pfad.read_text(encoding="utf-8")
    )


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


def sha256(pfad):

    h = hashlib.sha256()

    with pfad.open("rb") as datei:

        for block in iter(
            lambda: datei.read(1048576), b""
        ):
            h.update(block)

    return h.hexdigest()


def paket_finden(modell):

    pakete = sorted(
        (QUELLE / modell).glob("*/manifest.json"),
        reverse=True
    )

    if not pakete:
        raise ValueError(
            "Modellpaket fehlt: " + modell
        )

    pfad = pakete[0]

    return pfad.parent, lesen(pfad)


def kachelname(y, x):

    return f"k_{int(y)}_{int(x)}"


def erstellen(modell):

    ordner, manifest = paket_finden(modell)

    print("\n===== MODELL:", modell, "=====")

    punkte = int(manifest["punkte"])
    stunden = manifest["stunden"]

    if not 1 <= len(stunden) <= 120:
        raise ValueError("Ungueltige Stundenanzahl")

    if not 1 <= punkte <= 300000:
        raise ValueError("Ungueltige Punktzahl")

    gitterpfad = ordner / "gitter.npz"

    if sha256(gitterpfad) != manifest["gitter"]["sha256"]:
        raise ValueError("Gitter beschaedigt")

    with np.load(
        gitterpfad, allow_pickle=False
    ) as gitter:

        lat = gitter["lat"].copy()
        lon = gitter["lon"].copy()
        hoehe = gitter["hoehe"].copy()

    if not (
        lat.size == lon.size == hoehe.size == punkte
    ):
        raise ValueError("Gittergroesse abweichend")

    if not (
        np.isfinite(lat).all()
        and np.isfinite(lon).all()
        and np.isfinite(hoehe).all()
    ):
        raise ValueError("Ungueltige Gitterkoordinaten")

    y = np.floor(
        lat / KACHELGROESSE
    ).astype(np.int32)

    x = np.floor(
        lon / KACHELGROESSE
    ).astype(np.int32)

    gruppen = {}

    for index, (yy, xx) in enumerate(zip(y, x)):

        name = kachelname(yy, xx)

        gruppen.setdefault(
            name, []
        ).append(index)

    gruppen = {
        name: np.asarray(
            indices, dtype=np.int32
        )
        for name, indices in gruppen.items()
    }

    print("Gitterpunkte:", punkte)
    print("Prognosestunden:", len(stunden))
    print("Wetterfelder:", len(FELDER))
    print("Raeumliche Kacheln:", len(gruppen))

    zielbasis = ZIEL / modell
    zielbasis.mkdir(
        parents=True, exist_ok=True
    )

    with tempfile.TemporaryDirectory(
        dir=zielbasis
    ) as tmp:

        arbeit = Path(tmp)

        rohdatei = arbeit / "arbeitsdaten.npy"

        matrix = np.lib.format.open_memmap(
            rohdatei,
            mode="w+",
            dtype=np.int16,
            shape=(
                len(stunden),
                len(FELDER),
                punkte
            )
        )

        feldinfo = {}

        for i, eintrag in enumerate(stunden):

            pfad = ordner / eintrag["datei"]

            if sha256(pfad) != eintrag["sha256"]:
                raise ValueError(
                    "Quelldatei beschaedigt"
                )

            with np.load(
                pfad, allow_pickle=False
            ) as paket:

                meta = json.loads(
                    paket["metadaten"].item()
                )

                if meta["modelllauf_utc"] != manifest["modelllauf_utc"]:
                    raise ValueError(
                        "Modelllauf abweichend"
                    )

                if meta["gueltig_utc"] != eintrag["gueltig_utc"]:
                    raise ValueError(
                        "Gueltigkeitszeit abweichend"
                    )

                infos = {
                    f["array"]: f
                    for f in meta["felder"]
                }

                for j, feld in enumerate(FELDER):

                    if feld not in paket.files:
                        raise ValueError(
                            "Wetterfeld fehlt: " + feld
                        )

                    werte = paket[feld]

                    if (
                        werte.shape != (punkte,)
                        or werte.dtype != np.int16
                    ):
                        raise ValueError(
                            "Wetterfeldformat ungueltig"
                        )

                    matrix[i, j, :] = werte

                    info = {
                        k: infos[feld][k]
                        for k in (
                            "skala",
                            "offset",
                            "einheit"
                        )
                    }

                    if feld in feldinfo:
                        if feldinfo[feld] != info:
                            raise ValueError(
                                "Feldkodierung geaendert"
                            )

                    feldinfo[feld] = info

            if (i + 1) % 12 == 0:
                print(
                    "Stunden eingelesen:",
                    i + 1,
                    flush=True
                )

        matrix.flush()

        indexdaten = {
            "version": "0.3.0",
            "quelle": manifest["quelle"],
            "modell": modell,
            "modelllauf_utc": manifest["modelllauf_utc"],
            "erstellt_utc": datetime.now(
                timezone.utc
            ).isoformat(),
            "region": manifest["region"],
            "testpaket": manifest.get(
                "testpaket", True
            ),
            "kachelgroesse": KACHELGROESSE,
            "fehlwert": FEHLWERT,
            "punkte": punkte,
            "felder": list(FELDER),
            "feldinfo": feldinfo,
            "zeiten": [
                s["gueltig_utc"]
                for s in stunden
            ],
            "kacheln": {}
        }

        for name, indices in gruppen.items():

            pfad = arbeit / (name + ".npz")

            daten = np.ascontiguousarray(
                matrix[:, :, indices]
            )

            np.savez_compressed(
                pfad,
                lat=lat[indices],
                lon=lon[indices],
                hoehe=hoehe[indices],
                originalindex=indices,
                werte=daten
            )

            groesse = pfad.stat().st_size

            if groesse > MAX_KACHEL_BYTES:
                raise ValueError(
                    "Kachel zu gross"
                )

            with np.load(
                pfad, allow_pickle=False
            ) as test:

                if not np.array_equal(
                    test["werte"], daten
                ):
                    raise ValueError(
                        "Kachelintegritaet fehlerhaft"
                    )

            indexdaten["kacheln"][name] = {
                "datei": pfad.name,
                "bytes": groesse,
                "sha256": sha256(pfad),
                "punkte": int(indices.size)
            }

        del matrix

        rohdatei.unlink()

        indexdaten["paket_bytes"] = sum(
            k["bytes"]
            for k in indexdaten["kacheln"].values()
        )

        if sum(
            k["punkte"]
            for k in indexdaten["kacheln"].values()
        ) != punkte:
            raise ValueError(
                "Gitterpunkte verloren"
            )

        schreiben(
            arbeit / "index.json",
            indexdaten
        )

        kennung = datetime.fromisoformat(
            manifest["modelllauf_utc"]
        ).strftime("%Y%m%dT%H%MZ")

        ziel = zielbasis / kennung

        if ziel.exists():
            raise ValueError(
                "Zielpaket existiert bereits"
            )

        os.replace(arbeit, ziel)

        schreiben(
            zielbasis / "aktuell.json",
            {
                "ordner": kennung,
                "modelllauf_utc":
                    manifest["modelllauf_utc"]
            }
        )

        print("Zielordner:", ziel)

        print(
            "Paket MiB:",
            round(
                indexdaten["paket_bytes"]
                / 1048576, 2
            )
        )

        print(
            "Groesste Kachel KiB:",
            round(
                max(
                    k["bytes"]
                    for k in indexdaten["kacheln"].values()
                ) / 1024, 2
            )
        )

        return ziel


def ortsprognose(modell, lat, lon):

    if modell not in MODELLE:
        raise ValueError("Unbekanntes Modell")

    if not (
        math.isfinite(lat)
        and math.isfinite(lon)
    ):
        raise ValueError("Ungueltige Koordinaten")

    basis = ZIEL / modell
    aktuell = lesen(basis / "aktuell.json")

    ordner = basis / aktuell["ordner"]
    index = lesen(ordner / "index.json")

    sued, west, nord, ost = index["region"]

    if not (
        sued <= lat <= nord
        and west <= lon <= ost
    ):
        raise ValueError(
            "Ort ausserhalb Modellregion"
        )

    yy = math.floor(lat / KACHELGROESSE)
    xx = math.floor(lon / KACHELGROESSE)

    kandidaten = []

    for dy in (-1, 0, 1):

        for dx in (-1, 0, 1):

            name = kachelname(
                yy + dy, xx + dx
            )

            if name in index["kacheln"]:
                kandidaten.append(name)

    bester = None
    mindistanz = float("inf")
    gelesen = 0

    for name in kandidaten:

        info = index["kacheln"][name]

        pfad = ordner / info["datei"]

        if pfad.stat().st_size != info["bytes"]:
            raise ValueError(
                "Kachel unvollstaendig"
            )

        if sha256(pfad) != info["sha256"]:
            raise ValueError(
                "Kachel beschaedigt"
            )

        gelesen += info["bytes"]

        with np.load(
            pfad, allow_pickle=False
        ) as paket:

            distanz = (
                (paket["lat"] - lat)**2
                + (
                    (paket["lon"] - lon)
                    * math.cos(
                        math.radians(lat)
                    )
                )**2
            )

            j = int(np.argmin(distanz))

            d = float(distanz[j])

            if d < mindistanz:

                mindistanz = d

                bester = {
                    "lat": float(
                        paket["lat"][j]
                    ),
                    "lon": float(
                        paket["lon"][j]
                    ),
                    "hoehe": float(
                        paket["hoehe"][j]
                    ),
                    "originalindex": int(
                        paket["originalindex"][j]
                    ),
                    "werte":
                        paket["werte"][:, :, j].copy()
                }

    if bester is None:
        raise ValueError(
            "Kein Modellgitterpunkt gefunden"
        )

    entfernung_km = (
        math.sqrt(mindistanz) * 111.2
    )

    if entfernung_km > 30:
        raise ValueError(
            "Modellgitterpunkt zu weit entfernt"
        )

    ergebnis = {
        "quelle": index["quelle"],
        "modell": modell,
        "modelllauf_utc": index["modelllauf_utc"],
        "modell_lat": bester["lat"],
        "modell_lon": bester["lon"],
        "modellhoehe_m": bester["hoehe"],
        "entfernung_km": round(
            entfernung_km, 3
        ),
        "originalindex": bester["originalindex"],
        "gelesene_bytes": gelesen,
        "gelesene_kacheln": len(kandidaten),
        "testpaket": index["testpaket"],
        "stunden": []
    }

    for i, zeit in enumerate(index["zeiten"]):

        stunde = {"zeit_utc": zeit}

        for j, feld in enumerate(index["felder"]):

            roh = int(
                bester["werte"][i, j]
            )

            info = index["feldinfo"][feld]

            stunde[feld] = (
                None
                if roh == FEHLWERT
                else round(
                    roh * info["skala"]
                    + info["offset"],
                    4
                )
            )

        ergebnis["stunden"].append(stunde)

    return ergebnis


def vergleichstest(modell, lat, lon):

    ergebnis = ortsprognose(
        modell, lat, lon
    )

    ordner, manifest = paket_finden(modell)

    with np.load(
        ordner / "gitter.npz",
        allow_pickle=False
    ) as gitter:

        distanz = (
            (gitter["lat"] - lat)**2
            + (
                (gitter["lon"] - lon)
                * math.cos(
                    math.radians(lat)
                )
            )**2
        )

        j = int(np.argmin(distanz))

    assert j == ergebnis["originalindex"]

    anzahl = 0

    for i, eintrag in enumerate(
        manifest["stunden"]
    ):

        with np.load(
            ordner / eintrag["datei"],
            allow_pickle=False
        ) as paket:

            meta = json.loads(
                paket["metadaten"].item()
            )

            infos = {
                f["array"]: f
                for f in meta["felder"]
            }

            for feld in FELDER:

                roh = int(paket[feld][j])

                info = infos[feld]

                erwartet = (
                    None
                    if roh == FEHLWERT
                    else round(
                        roh * info["skala"]
                        + info["offset"],
                        4
                    )
                )

                ist = ergebnis["stunden"][i][feld]

                if ist != erwartet:
                    raise ValueError(
                        "Ortswert abweichend: "
                        + feld
                    )

                anzahl += 1

    print(
        "Vergleichstest:",
        modell, lat, lon,
        "Werte:", anzahl,
        "OK"
    )

    print(
        "Gelesene Kacheln:",
        ergebnis["gelesene_kacheln"]
    )

    print(
        "Gelesene KiB:",
        round(
            ergebnis["gelesene_bytes"]
            / 1024, 2
        )
    )

    return ergebnis


def hauptprogramm():

    for modell in MODELLE:

        erstellen(modell)

        print("\n===== ORTSTESTS =====")

        for name, lat, lon in (
            ("Bad Feilnbach", 47.773, 12.010),
            ("Rosenheim", 47.856, 12.128),
            ("Nuernberg", 49.452, 11.077),
            ("Hamburg", 53.551, 9.994)
        ):

            print("\nOrt:", name)

            ergebnis = vergleichstest(
                modell, lat, lon
            )

            print(
                "Modellhoehe:",
                ergebnis["modellhoehe_m"]
            )

            print(
                "Gitterentfernung km:",
                ergebnis["entfernung_km"]
            )

            print(
                "Prognosestunden:",
                len(ergebnis["stunden"])
            )

            erste = ergebnis["stunden"][0]

            temp = erste["T_2M"]

            print(
                "Erste Modelltemperatur C:",
                None if temp is None
                else round(temp - 273.15, 2)
            )

    print("\n===== GESAMTERGEBNIS =====")
    print("ALLE DREI MODELLSPEICHER OK")
    print("ALLE ORTSVERGLEICHE OK")
    print("KEINE EXTERNEN DATENABRUFE")


if __name__ == "__main__":
    hauptprogramm()
