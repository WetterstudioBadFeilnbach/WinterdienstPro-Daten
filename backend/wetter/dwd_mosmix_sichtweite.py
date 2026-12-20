import io
import json
import math
import zipfile
import httpx
import xml.etree.ElementTree as ET

from pathlib import Path
from datetime import datetime, timezone, timedelta

URL = (
    "https://opendata.dwd.de/weather/local_forecasts/"
    "mos/MOSMIX_L/all_stations/kml/MOSMIX_L_LATEST.kmz"
)

MAX_BYTES = 120 * 1024 * 1024
MAX_XML = 2048 * 1024 * 1024

ZIEL = Path(
    "daten/modellcloud_import/mosmix_sichtweite.json"
)

def lokal(tag):
    return tag.split("}")[-1]

def zeit(text):
    return datetime.fromisoformat(
        text.replace("Z", "+00:00")
    )

def zahl(text):
    try:
        v = float(text)
        return v if math.isfinite(v) and v >= 0 else None
    except (ValueError, TypeError):
        return None

def abrufen():
    daten = bytearray()

    with httpx.Client(
        timeout=120,
        follow_redirects=True
    ) as client:
        with client.stream("GET", URL) as r:
            if r.status_code in (429, 503):
                raise RuntimeError(
                    "DWD Abrufpause: "
                    + str(r.headers.get("Retry-After"))
                )

            r.raise_for_status()

            for block in r.iter_bytes():
                daten.extend(block)

                if len(daten) > MAX_BYTES:
                    raise RuntimeError(
                        "Downloadgroesse ueberschritten"
                    )

    print("Download Bytes:", len(daten))
    return daten

def aufbereiten(daten):
    jetzt = datetime.now(timezone.utc)
    zeiten = []
    stationen = []
    modelllauf = None

    with zipfile.ZipFile(io.BytesIO(daten)) as z:
        info = next(
            i for i in z.infolist()
            if i.filename.lower().endswith(".kml")
        )

        if info.file_size > MAX_XML:
            raise RuntimeError("XML zu gross")

        with z.open(info) as xml:
            stack = []

            for event, elem in ET.iterparse(
                xml, events=("start", "end")
            ):
                if event == "start":
                    stack.append(elem)
                    continue

                tag = lokal(elem.tag)

                if tag == "IssueTime":
                    modelllauf = elem.text

                elif tag == "TimeStep":
                    zeiten.append(elem.text)

                elif tag == "Placemark":
                    name = None
                    beschreibung = None
                    koordinaten = None
                    werte = None

                    for e in elem.iter():
                        t = lokal(e.tag)

                        if t == "name":
                            name = e.text

                        elif t == "description":
                            beschreibung = e.text

                        elif t == "coordinates":
                            koordinaten = e.text

                        elif t == "Forecast":
                            parameter = next(
                                (v for k, v in e.attrib.items()
                                 if lokal(k) == "elementName"),
                                None
                            )

                            if parameter == "VV":
                                for w in e:
                                    if lokal(w.tag) == "value":
                                        werte = [
                                            zahl(v)
                                            for v in
                                            (w.text or "").split()
                                        ]

                    if koordinaten and werte:
                        lon, lat, *hoehe = map(
                            float, koordinaten.split(",")
                        )

                        if (
                            45.5 <= lat <= 55.5
                            and 5 <= lon <= 16.5
                            and len(werte) == len(zeiten)
                        ):
                            stationen.append({
                                "station_id": name,
                                "name": beschreibung,
                                "lat": lat,
                                "lon": lon,
                                "hoehe_m": (
                                    hoehe[0] if hoehe else None
                                ),
                                "werte": werte
                            })

                    elem.clear()

                    if len(stack) > 1:
                        stack[-2].remove(elem)

                stack.pop()

    if not modelllauf or not zeiten or not stationen:
        raise RuntimeError("MOSMIX Daten unvollstaendig")

    alter = jetzt - zeit(modelllauf)

    if not timedelta(minutes=-15) <= alter <= timedelta(hours=12):
        raise RuntimeError("MOSMIX Modelllauf nicht aktuell")

    indizes = [
        i for i, t in enumerate(zeiten)
        if jetzt <= zeit(t) <= jetzt + timedelta(hours=48)
    ]

    if len(indizes) < 24:
        raise RuntimeError("Zu wenige Prognosezeiten")

    for s in stationen:
        s["werte"] = [
            s["werte"][i] for i in indizes
        ]

    stationen = [
        s for s in stationen
        if any(v is not None for v in s["werte"])
    ]

    if len(stationen) < 50:
        raise RuntimeError("Zu wenige gueltige Stationen")

    return {
        "quelle": "Deutscher Wetterdienst - MOSMIX-L",
        "parameter": "VV",
        "einheit": "m",
        "modelllauf_utc": modelllauf,
        "erstellt_utc": jetzt.isoformat(),
        "zeiten_utc": [zeiten[i] for i in indizes],
        "stationen": stationen,
        "gemessen": False,
        "einsatzfreigabe": False
    }

def speichern(d):
    ZIEL.parent.mkdir(parents=True, exist_ok=True)

    tmp = ZIEL.with_suffix(".tmp")

    tmp.write_text(
        json.dumps(
            d,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":")
        ),
        encoding="utf-8"
    )

    tmp.replace(ZIEL)

def entfernung(lat, lon, s):
    r = math.pi / 180

    a = (
        math.sin((s["lat"] - lat) * r / 2) ** 2
        + math.cos(lat * r)
        * math.cos(s["lat"] * r)
        * math.sin((s["lon"] - lon) * r / 2) ** 2
    )

    return 6371 * 2 * math.asin(
        math.sqrt(min(1, max(0, a)))
    )

def test(d):
    print("Modelllauf:", d["modelllauf_utc"])
    print("Stationen:", len(d["stationen"]))
    print("Prognosezeiten:", len(d["zeiten_utc"]))

    for name, lat, lon in [
        ("Bad Feilnbach", 47.773, 12.010),
        ("Rosenheim", 47.856, 12.128),
        ("Nuernberg", 49.452, 11.077),
        ("Hamburg", 53.551, 9.994)
    ]:
        s = min(
            d["stationen"],
            key=lambda s: entfernung(lat, lon, s)
        )

        km = entfernung(lat, lon, s)

        werte = [
            v for v in s["werte"]
            if v is not None
        ]

        print("\nOrt:", name)
        print("Prognosestation:", s["name"])
        print("Stations-ID:", s["station_id"])
        print("Entfernung km:", round(km, 2))
        print("Stationshoehe:", s["hoehe_m"])
        print("Gueltige Werte:", len(werte))
        print("Minimum m:", min(werte) if werte else None)
        print("Erste 12 Werte:", s["werte"][:12])

if __name__ == "__main__":
    d = aufbereiten(abrufen())
    test(d)
    speichern(d)
    print("\nGespeichert:", ZIEL)
    print("Dateigroesse:", ZIEL.stat().st_size)
    print("MOSMIX AUFBEREITUNG ERFOLGREICH")