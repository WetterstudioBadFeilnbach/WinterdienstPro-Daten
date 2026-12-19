import json
import os
import h5py
import numpy as np

from pathlib import Path
from PIL import Image
from pyproj import CRS, Transformer
from datetime import datetime, timezone
from functools import lru_cache

BASIS = Path(__file__).resolve().parents[2]
ROH = BASIS / "daten/radar/roh"
ZIEL = BASIS / "daten/radar/verarbeitet"

FARBEN = [
    (0, 0.5, (185, 232, 255, 190)),
    (0.5, 1, (66, 153, 255, 210)),
    (1, 2, (40, 189, 101, 220)),
    (2, 5, (244, 220, 40, 230)),
    (5, 10, (255, 152, 38, 235)),
    (10, 20, (237, 51, 51, 240)),
    (20, 50, (188, 50, 188, 245)),
    (50, np.inf, (118, 34, 170, 250))
]


@lru_cache(maxsize=2)
def kartengitter(projektion, links, unten, nx, ny, dx, dy):

    crs = CRS.from_proj4(projektion)

    rechts = links + nx * dx
    oben = unten + ny * dy

    vor = Transformer.from_crs(
        crs, 3857, always_xy=True
    )

    zurueck = Transformer.from_crs(
        3857, crs, always_xy=True
    )

    geo = Transformer.from_crs(
        3857, 4326, always_xy=True
    )

    west, sued, ost, nord = vor.transform_bounds(
        links, unten, rechts, oben,
        densify_pts=101
    )

    breite = 1800

    hoehe = round(
        breite * (nord - sued) / (ost - west)
    )

    x = west + (
        np.arange(breite) + 0.5
    ) * (ost - west) / breite

    y = nord - (
        np.arange(hoehe) + 0.5
    ) * (nord - sued) / hoehe

    xx, yy = np.meshgrid(x, y)

    rx, ry = zurueck.transform(xx, yy)

    spalte = np.floor(
        (rx - links) / dx
    ).astype(np.int32)

    zeile = np.floor(
        (oben - ry) / dy
    ).astype(np.int32)

    innen = (
        (spalte >= 0) & (spalte < nx)
        & (zeile >= 0) & (zeile < ny)
    )

    west_lon, sued_lat = geo.transform(west, sued)
    ost_lon, nord_lat = geo.transform(ost, nord)

    grenzen = [
        [sued_lat, west_lon],
        [nord_lat, ost_lon]
    ]

    return (
        breite, hoehe,
        zeile, spalte, innen, grenzen
    )


def bild_speichern(array, ziel):

    temp = ziel.with_suffix(".png.part")

    try:
        Image.fromarray(array).save(
            temp, format="PNG"
        )

        os.replace(temp, ziel)

    finally:
        temp.unlink(missing_ok=True)


def verarbeiten(datei):

    with h5py.File(datei, "r") as radar:

        meta = radar["dataset1/data1/what"].attrs
        geo = radar["where"].attrs
        zeit = radar["dataset1/what"].attrs

        messzeit = datetime.strptime(
            zeit["enddate"].decode()
            + zeit["endtime"].decode(),
            "%Y%m%d%H%M%S"
        ).replace(tzinfo=timezone.utc)

        kennung = messzeit.strftime("%Y%m%d_%H%M")

        bild = ZIEL / f"radar_{kennung}.png"
        maske = ZIEL / f"abdeckung_{kennung}.png"
        info = ZIEL / f"radar_{kennung}.json"

        if all(p.is_file() for p in (bild, maske, info)):
            try:
                daten = json.loads(
                    info.read_text(encoding="utf-8")
                )

                if (
                    daten["bild"] == bild.name
                    and daten["abdeckung"] == maske.name
                    and daten["messzeit_utc"] == messzeit.isoformat()
                ):
                    for p in (bild, maske):
                        with Image.open(p) as pruefbild:
                            pruefbild.verify()

                    return False

            except (OSError, ValueError, KeyError):
                pass

        roh = radar["dataset1/data1/data"][:]

        if meta["quantity"] != b"RATE":
            raise ValueError("Falsches Radarprodukt")

        gain = float(meta["gain"])
        offset = float(meta["offset"])

        nodata = int(meta["nodata"])
        undetect = int(meta["undetect"])

        nx = int(geo["xsize"])
        ny = int(geo["ysize"])

        dx = float(geo["xscale"])
        dy = float(geo["yscale"])

        projektion = geo["projdef"].decode()

        transform = Transformer.from_crs(
            4326,
            CRS.from_proj4(projektion),
            always_xy=True
        )

        links, unten = transform.transform(
            float(geo["LL_lon"]),
            float(geo["LL_lat"])
        )

        if roh.shape != (ny, nx):
            raise ValueError("Rastergroesse falsch")

    breite, hoehe, zeile, spalte, innen, grenzen = (
        kartengitter(
            projektion, links, unten,
            nx, ny, dx, dy
        )
    )

    raster = np.full(
        (hoehe, breite),
        nodata,
        dtype=np.uint16
    )

    raster[innen] = roh[
        zeile[innen], spalte[innen]
    ]

    gueltig = raster != nodata

    niederschlag = (
        gueltig & (raster != undetect)
    )

    werte = (
        raster.astype(np.float32) * gain + offset
    )

    rgba = np.zeros(
        (hoehe, breite, 4),
        dtype=np.uint8
    )

    for minimum, maximum, farbe in FARBEN:

        auswahl = (
            niederschlag
            & (werte >= minimum)
            & (werte < maximum)
        )

        rgba[auswahl] = farbe

    abdeckung = np.zeros_like(rgba)

    abdeckung[~gueltig] = (120, 120, 120, 90)

    bild_speichern(rgba, bild)
    bild_speichern(abdeckung, maske)

    daten = {
        "quelle": "Deutscher Wetterdienst",
        "produkt": "RADOLAN RY",
        "messzeit_utc": messzeit.isoformat(),
        "einheit": "mm/h",
        "projektion": "EPSG:3857",
        "bild": bild.name,
        "abdeckung": maske.name,
        "breite": breite,
        "hoehe": hoehe,
        "grenzen": grenzen
    }

    temp = info.with_suffix(".json.part")

    try:
        temp.write_text(
            json.dumps(daten, indent=2),
            encoding="utf-8"
        )

        os.replace(temp, info)

    finally:
        temp.unlink(missing_ok=True)

    print(
        "VERARBEITET:", kennung,
        "| Niederschlagspixel:",
        np.count_nonzero(rgba[:, :, 3])
    )

    return True


def alle_verarbeiten():

    ZIEL.mkdir(parents=True, exist_ok=True)

    dateien = sorted(
        ROH.glob("*.hdf5"),
        reverse=True
    )

    if not dateien:
        raise RuntimeError("Keine Radardateien")

    neu = 0
    vorhanden = 0
    fehler = 0

    for datei in dateien:

        try:
            if verarbeiten(datei):
                neu += 1
            else:
                vorhanden += 1

        except Exception as exc:
            fehler += 1
            print("FEHLER:", datei.name, str(exc))

    print("\n===== RADARVERARBEITUNG =====")
    print("Radardateien:", len(dateien))
    print("Neu verarbeitet:", neu)
    print("Bereits vorhanden:", vorhanden)
    print("Fehler:", fehler)
    print("Kartengitter:", kartengitter.cache_info())

    if fehler:
        raise RuntimeError("Radarverarbeitung unvollstaendig")

    print("RADARVERARBEITUNG ERFOLGREICH")


if __name__ == "__main__":
    alle_verarbeiten()
