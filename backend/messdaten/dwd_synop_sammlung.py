import json
import gzip
import ijson
from collections import Counter
import io
import re
import time
import sys

from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.parse import urljoin, unquote
from urllib.error import HTTPError
from html.parser import HTMLParser
from pathlib import Path

from dwd_http import (
    abrufpause_pruefen,
    abrufbegrenzung_verarbeiten
)

BASIS = (
    "https://opendata.dwd.de/weather/"
    "weather_reports/synoptic/germany/geojson/"
)

MAX_BYTES = 5 * 1024 * 1024
MAX_DATEIEN = 6


class Dateiliste(HTMLParser):

    def __init__(self):
        super().__init__()
        self.dateien = set()

    def handle_starttag(self, tag, attrs):

        if tag != "a":
            return

        href = unquote(dict(attrs).get("href") or "")

        if re.fullmatch(
            r"Z__C_EDZW_\d{14}_bda01,"
            r"synop_bufr_GER_[A-Za-z0-9_,.-]+",
            href
        ):
            if href.endswith((".json.gz", ".geojson.gz")):
                self.dateien.add(href)


def abrufen(url):

    if not url.startswith(BASIS):
        raise ValueError("Unzulaessige Datenquelle")

    abrufpause_pruefen()

    anfrage = Request(
        url,
        headers={
            "User-Agent":
            "WinterdienstPro-WetterstudioAI/0.1.4"
        }
    )

    try:
        with urlopen(anfrage, timeout=30) as antwort:

            if not antwort.geturl().startswith(BASIS):
                raise RuntimeError("Unerwartete Weiterleitung")

            roh = antwort.read(MAX_BYTES + 1)

    except HTTPError as fehler:
        abrufbegrenzung_verarbeiten(fehler)
        raise

    if len(roh) > MAX_BYTES:
        raise RuntimeError("Datei zu gross")

    return roh


def dateien_auswaehlen(html, jetzt=None):

    jetzt = jetzt or datetime.now(timezone.utc)

    parser = Dateiliste()
    parser.feed(html)

    ergebnis = []

    for name in sorted(parser.dateien, reverse=True):

        zeit = datetime.strptime(
            re.match(r"Z__C_EDZW_(\d{14})_", name).group(1), "%Y%m%d%H%M%S"
        ).replace(tzinfo=timezone.utc)

        alter = (jetzt - zeit).total_seconds() / 60

        if 0 <= alter <= 90:
            ergebnis.append(name)

    return ergebnis[:MAX_DATEIEN]


def sammlung_pruefen(daten):

    if not isinstance(daten, dict):
        raise ValueError("Ungueltige GeoJSON Struktur")

    if daten.get("type") != "FeatureCollection":
        raise ValueError("Keine FeatureCollection")

    features = daten.get("features")

    if not isinstance(features, list):
        raise ValueError("Stationsliste fehlt")

    if len(features) > 10000:
        raise ValueError("Zu viele Features")

    return features


def test():

    jetzt = datetime(
        2026, 12, 19, 22, 0,
        tzinfo=timezone.utc
    )

    name = (
        "Z__C_EDZW_20261219215000_"
        "bda01,synop_bufr_GER_999999_999999__MW_857.geojson.gz"
    )

    html = '<a href="' + name + '">Test</a>'

    assert dateien_auswaehlen(html, jetzt) == [name]

    assert dateien_auswaehlen(
        '<a href="../test.geojson">Test</a>',
        jetzt
    ) == []

    assert sammlung_pruefen({
        "type": "FeatureCollection",
        "features": []
    }) == []

    try:
        sammlung_pruefen({"fehler": True})
    except ValueError:
        pass
    else:
        raise AssertionError("Validierung fehlgeschlagen")

    print("OFFLINE FUNKTIONSTEST ERFOLGREICH")



class BegrenzterLeser:

    def __init__(self, quelle, limit):
        self.quelle = quelle
        self.limit = limit
        self.gelesen = 0

    def read(self, n=65536):

        if n == 0:
            return b""

        rest = self.limit - self.gelesen

        if n < 0:
            n = 65536

        daten = self.quelle.read(
            min(n, rest + 1)
        )

        self.gelesen += len(daten)

        if self.gelesen > self.limit:
            raise RuntimeError(
                "Dekompressionsgrenze erreicht"
            )

        return daten


def diagnose():

    print("===== DWD SYNOP SAMMELDATEN =====")
    print("Quelle:", BASIS)

    html = abrufen(BASIS).decode("utf-8")
    dateien = dateien_auswaehlen(html)

    print("Aktuelle Sammeldateien:", len(dateien))

    if not dateien:
        print("Verzeichnis-Auszug:")
        print(html[-12000:])
        raise RuntimeError("Keine passenden Sammeldateien")

    gesamt = 0

    for name_datei in dateien:

        time.sleep(2)

        roh = abrufen(urljoin(BASIS, name_datei))
        anzahl = 0
        parameter = Counter()
        stationen = set()

        with gzip.GzipFile(
            fileobj=io.BytesIO(roh)
        ) as archiv:

            begrenzt = BegrenzterLeser(
                archiv, 256 * 1024 * 1024
            )

            for feature in ijson.items(
                begrenzt, "features.item",
                use_float=True
            ):

                anzahl += 1

                if anzahl > 50000:
                    raise RuntimeError("Zu viele Meldungen")

                if not isinstance(feature, dict):
                    continue

                eigenschaften = feature.get(
                    "properties", {}
                )

                kennung = {}

                for eintrag in eigenschaften.values():

                    if not isinstance(eintrag, dict):
                        continue

                    name = eintrag.get("shortname")
                    wert = eintrag.get("value")

                    if not name or wert is None:
                        continue

                    parameter[name] += 1

                    if name in (
                        "wigosIdentifierSeries",
                        "wigosIssuerOfIdentifier",
                        "wigosIssueNumber",
                        "wigosLocalIdentifierCharacter"
                    ):
                        kennung[name] = str(wert).strip()

                if len(kennung) == 4:
                    stationen.add(
                        tuple(sorted(kennung.items()))
                    )

        gesamt += anzahl

        print("\nDATEI:", name_datei)
        print("Komprimierte Bytes:", len(roh))
        print("Entpackte Bytes:", begrenzt.gelesen)
        print("Meldungen:", anzahl)
        print("Eindeutige WIGOS Kennungen:", len(stationen))

        print("RELEVANTE MESSPARAMETER:")

        for feld in (
            "airTemperature",
            "dewpointTemperature",
            "relativeHumidity",
            "soilTemperature",
            "windSpeed",
            "windDirection",
            "maximumWindGustSpeed",
            "horizontalVisibility",
            "MeteorologicalOpticalRange",
            "totalSnowDepth",
            "totalPrecipitationOrTotalWaterEquivalent"
        ):
            print(feld, parameter.get(feld, 0))

    print("\n===== ERGEBNIS =====")
    print("Sammeldateien:", len(dateien))
    print("Features gesamt:", gesamt)
    print("SAMMELDATEN DIAGNOSE BEENDET")


if __name__ == "__main__":

    test()

    if "--diagnose" in sys.argv:
        diagnose()
