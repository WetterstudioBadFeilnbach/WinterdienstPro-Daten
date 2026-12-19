from zipfile import BadZipFile

from dwd_http import lade_zip
from dwd_parameter import MESSNETZE
from dwd_leerdateien import (
    leerdatei_laden,
    leerdatei_speichern,
    leerdatei_entfernen
)
from dwd_10min import lade_messnetz
from dwd_cache import (
    cache_laden,
    cache_speichern,
    messwerte_zusammenfuehren
)


def aktualisiere_station(bereich, station_id):

    try:
        cache = cache_laden(bereich, station_id)

    except (ValueError, KeyError, TypeError, AttributeError) as fehler:

        print(
            "WARNUNG: Cache nicht lesbar:",
            bereich,
            station_id,
            str(fehler)
        )

        cache = None

    leer = leerdatei_laden(bereich, station_id)

    etag = (
        leer["etag"] if leer
        else cache.get("etag") if cache
        else None
    )

    try:
        antwort = lade_zip(
            bereich,
            station_id,
            etag
        )

    except OSError as fehler:

        if cache is None:
            raise

        return {
            "status": "cache_notbetrieb",
            "http_status": getattr(fehler, "code", None),
            "download_bytes": None,
            "abruffehler": str(fehler),
            "daten": cache["daten"]
        }

    if antwort["status"] == 304 and leer:

        daten = cache["daten"] if cache else {
            "station_id": str(station_id).zfill(5),
            "messnetz": bereich,
            "quelle": "Deutscher Wetterdienst - CDC",
            "lizenz": "CC BY 4.0",
            "messwerte": {
                name: None
                for name, einheit in
                MESSNETZE[bereich]["parameter"].values()
            }
        }

        return {
            "status": "keine_messdaten",
            "http_status": 304,
            "download_bytes": 0,
            "cache_verfuegbar": cache is not None,
            "daten": daten
        }

    if antwort["status"] == 304:

        if cache is None:
            raise RuntimeError("Cache fehlt")

        return {
            "status": "unveraendert",
            "http_status": 304,
            "download_bytes": 0,
            "daten": cache["daten"]
        }

    if antwort["status"] != 200:
        raise RuntimeError("Unerwarteter HTTP-Status")

    try:

        if not antwort["daten"]:
            raise RuntimeError("ZIP-Daten fehlen")

        daten = lade_messnetz(
            bereich,
            station_id,
            zip_daten=antwort["daten"]
        )

        if not any(
            m is not None and m.get("plausibel") is True
            for m in daten["messwerte"].values()
        ):
            if antwort.get("etag"):
                leerdatei_speichern(
                    bereich,
                    station_id,
                    antwort["etag"],
                    antwort.get("last_modified")
                )
            else:
                leerdatei_entfernen(bereich, station_id)

            return {
                "status": "keine_messdaten",
                "http_status": 200,
                "download_bytes": antwort["bytes"],
                "hinweis": "Keine plausiblen Messdaten verfuegbar",
                "cache_verfuegbar": cache is not None,
                "daten": cache["daten"] if cache else daten
            }

    except (BadZipFile, RuntimeError, ValueError, EOFError) as fehler:

        if cache is None:
            raise

        return {
            "status": "cache_notbetrieb",
            "http_status": antwort["status"],
            "download_bytes": antwort["bytes"],
            "abruffehler": str(fehler),
            "daten": cache["daten"]
        }

    daten = messwerte_zusammenfuehren(
        cache["daten"] if cache else None,
        daten
    )

    cache_speichern(
        bereich,
        station_id,
        daten,
        etag=antwort["etag"]
    )

    leerdatei_entfernen(bereich, station_id)

    return {
        "status": "aktualisiert",
        "http_status": 200,
        "download_bytes": antwort["bytes"],
        "daten": daten
    }


if __name__ == "__main__":

    print("===== AUTOMATISCHER CACHE TEST =====")

    for nummer in range(1, 3):

        ergebnis = aktualisiere_station(
            "air_temperature", "02319"
        )

        print("\nAbruf:", nummer)
        print("Status:", ergebnis["status"])
        print("HTTP:", ergebnis["http_status"])
        print("Download:", ergebnis["download_bytes"], "Bytes")

        for name, messung in ergebnis["daten"]["messwerte"].items():

            if messung is None:
                print(name, "| Keine Messung")
                continue

            print(
                name,
                "|", messung["wert"],
                messung["einheit"],
                "| Alter:", messung["alter_minuten"], "Min.",
                "|", messung["status"]
            )

    print("\nCACHE AKTUALISIERUNGSTEST ABGESCHLOSSEN")
