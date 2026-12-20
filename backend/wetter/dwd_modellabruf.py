import re
import tempfile
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urljoin, unquote

import httpx
import numpy as np

from backend.wetter.dwd_modellimport import (
    grib_lesen, paket_speichern
)

BASE = "https://opendata.dwd.de/weather/nwp/v1/m/"
DATEILIMIT = 16 * 1024 * 1024
GESAMTLIMIT = 64 * 1024 * 1024

PARAMETER = (
    "CLAT", "CLON", "HSURF",
    "T_2M", "TD_2M", "RELHUM_2M",
    "T_G", "U_10M", "V_10M",
    "VMAX_10M", "CLCT", "PS",
    "TOT_PREC", "H_SNOW",
    "ASWDIR_S", "ASWDIFD_S", "WW"
)


class Modellabruf:

    def __init__(self, client):
        self.client = client
        self.bytes = 0

    def links(self, url):
        r = self.client.get(url)
        r.raise_for_status()

        return {
            unquote(x).rstrip("/"): urljoin(url, x)
            for x in re.findall(
                r'href="([^"]+)"', r.text
            )
            if x not in ("../", "./")
            and not x.startswith(("?", "#"))
        }

    def datei(self, url, ziel):
        groesse = 0

        with self.client.stream("GET", url) as r:
            r.raise_for_status()

            with open(ziel, "wb") as f:
                for block in r.iter_bytes(65536):
                    groesse += len(block)
                    self.bytes += len(block)

                    if (
                        groesse > DATEILIMIT
                        or self.bytes > GESAMTLIMIT
                    ):
                        raise ValueError(
                            "Downloadlimit erreicht"
                        )

                    f.write(block)

        return grib_lesen(ziel)

    def lauf(self, modell):
        url = BASE + modell + "/p/T_2M/r/"

        laeufe = self.links(url)

        return sorted(
            n for n in laeufe
            if re.match(
                r"\d{4}-\d{2}-\d{2}T", n
            )
        )[-1]

    def feld(self, modell, parameter, lauf, stufe, ziel):
        url = BASE + modell + "/p/" + parameter + "/r/"
        laeufe = self.links(url)

        if lauf not in laeufe:
            raise ValueError("Modelllauf fehlt")

        stufen = self.links(
            urljoin(laeufe[lauf], "s/")
        )

        if parameter in ("CLAT", "CLON", "HSURF"):
            nullstufen = [
                n for n in stufen
                if n.endswith(".grib2")
                and re.fullmatch(
                    r"PT0+H0+M\.grib2", n
                )
            ]

            if len(nullstufen) == 1:
                stufe = nullstufen[0]

        if stufe not in stufen:
            raise ValueError(
                f"Prognosestufe fehlt: {parameter} "
                f"{stufe}; vorhanden: "
                f"{list(stufen)[:8]}"
            )

        felder = self.datei(stufen[stufe], ziel)

        if len(felder) != 1:
            raise ValueError("Mehrere GRIB-Felder")

        return felder[0]


def koordinaten(feld):
    werte = feld["werte"].astype(np.float64)
    einheit = feld["einheit"].lower()

    if einheit in ("rad", "radian", "radians"):
        return np.degrees(werte)

    if "degree" in einheit or einheit == "deg":
        return werte

    raise ValueError("Unbekannte Koordinateneinheit")


def testimport():
    modell = "icon-d2"
    stufe = "PT001H00M.grib2"

    print("DWD MODELLIMPORT")
    print(datetime.now(timezone.utc).isoformat())

    with httpx.Client(
        timeout=45,
        follow_redirects=True
    ) as client, tempfile.TemporaryDirectory() as tmp:

        abruf = Modellabruf(client)
        lauf = abruf.lauf(modell)

        print("Modell:", modell)
        print("Modelllauf:", lauf)

        felder = {}
        datei = Path(tmp) / "test.grib2"

        for parameter in PARAMETER:
            print("Abruf:", parameter, flush=True)
            feld = abruf.feld(
                modell, parameter,
                lauf, stufe, datei
            )

            felder[parameter] = feld

            print(
                parameter,
                feld["einheit"],
                feld["werte"].size,
                feld["gueltig_utc"],
                flush=True
            )

        gitter = {
            f["gitterkennung"]
            for f in felder.values()
        }

        if len(gitter) != 1:
            raise ValueError(
                "Gitteridentitaet nicht bestaetigt"
            )

        lat = koordinaten(felder["CLAT"])
        lon = koordinaten(felder["CLON"])

        lon = (lon + 180) % 360 - 180

        if any(
            f["werte"].shape != lat.shape
            for f in felder.values()
        ):
            raise ValueError("Gittergroessen verschieden")

        maske = (
            np.isfinite(lat)
            & np.isfinite(lon)
            & (lat >= 45.5)
            & (lat <= 55.5)
            & (lon >= 5.0)
            & (lon <= 16.5)
        )

        if not maske.any():
            raise ValueError("Region enthaelt keine Daten")

        print("Gesamtpunkte:", lat.size)
        print("Regionale Punkte:", int(maske.sum()))

        for parameter, feld in felder.items():
            feld["werte"] = feld["werte"][maske]
            feld["dwd_parameter"] = parameter

        paket = Path(tmp) / "icon_d2_region.npz"

        ergebnis = paket_speichern(
            paket,
            "icon_d2",
            list(felder.values())
        )

        print("Komprimiertes Regionalpaket:", ergebnis)

        distanz = (
            (lat[maske] - 47.773)**2
            + (
                (lon[maske] - 12.010)
                * np.cos(np.radians(47.773))
            )**2
        )

        index = int(np.argmin(distanz))

        print("\n===== BAD FEILNBACH =====")
        print("Breite:", lat[maske][index])
        print("Laenge:", lon[maske][index])

        for parameter, feld in felder.items():
            print(
                parameter,
                float(feld["werte"][index]),
                feld["einheit"]
            )

        print("Download Bytes:", abruf.bytes)
        print("REGIONALIMPORT ERFOLGREICH")


if __name__ == "__main__":
    testimport()
