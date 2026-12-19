import asyncio
import gzip
import json
import logging
import os
import re
import tempfile

from pathlib import Path
from datetime import datetime, timezone
import httpx

BASIS = Path(__file__).resolve().parents[2]
ZIEL = BASIS / "daten/messdaten"

URL = (
    "https://raw.githubusercontent.com/"
    "WetterstudioBadFeilnbach/"
    "WinterdienstPro-Daten/main/dwd/messdaten.json.gz"
)

LOGGER = logging.getLogger("uvicorn.error")

_cloud_snapshot = (None, ())

def cloud_wetterdatenstatus():

    paketzeit, messzeiten = _cloud_snapshot
    jetzt = datetime.now(timezone.utc).timestamp()

    statistik = {
        "aktuell": 0,
        "verzoegert": 0,
        "veraltet": 0,
        "zeitfehler": 0
    }

    for zeit in messzeiten:
        alter = (jetzt - zeit) / 60

        if alter < 0:
            statistik["zeitfehler"] += 1
        elif alter <= 60:
            statistik["aktuell"] += 1
        elif alter <= 180:
            statistik["verzoegert"] += 1
        else:
            statistik["veraltet"] += 1

    gesamt = len(messzeiten)

    anteil = (
        round(statistik["aktuell"] / gesamt * 100, 1)
        if gesamt else 0
    )

    return {
        "wetterdaten": False,
        "wetterdaten_status": "nicht_bestaetigt",
        "datenbereiche_aktuell": 0,
        "datenbereiche_gesamt": 5,
        "watchdog_alter_minuten": None,
        "datenbereiche": {},
        "statusquelle": "Cloud-Datenimport",
        "cloud_dwd": {
            "paket_erstellt_utc": paketzeit,
            "messwerte_gesamt": gesamt,
            "aktuell_prozent": anteil,
            "messalter": statistik,
            "status": (
                "teilweise_aktuell"
                if statistik["aktuell"] else
                "keine_aktuellen_messwerte"
                if gesamt else
                "noch_nicht_importiert"
            )
        }
    }


NETZE = (
    "air_temperature|precipitation|wind|"
    "extreme_wind|extreme_temperature|solar"
)

MUSTER = re.compile(
    rf"cache/({NETZE})/[0-9]{{5}}\.json"
)


def paket_pruefen(roh):

    if len(roh) > 10 * 1024 * 1024:
        raise ValueError("Datenpaket zu gross")

    import io

    with gzip.GzipFile(fileobj=io.BytesIO(roh)) as f:
        inhalt = f.read(30 * 1024 * 1024 + 1)

    if len(inhalt) > 30 * 1024 * 1024:
        raise ValueError("Entpacktes Paket zu gross")

    paket = json.loads(inhalt)

    if paket["quelle"] != "Deutscher Wetterdienst - CDC":
        raise ValueError("Unbekannte Datenquelle")

    zeit = datetime.fromisoformat(paket["erstellt_utc"])

    if zeit.utcoffset() is None:
        raise ValueError("Zeitzone fehlt")

    dateien = paket["dateien"]

    if "dwd_stationen.json" not in dateien:
        raise ValueError("Stationsmetadaten fehlen")

    if not dateien["dwd_stationen.json"]["stationen"]:
        raise ValueError("Keine Stationsmetadaten")

    if not 1 < len(dateien) <= 10000:
        raise ValueError("Ungueltige Dateianzahl")

    for name, daten in dateien.items():

        if name == "dwd_stationen.json":
            continue

        if not MUSTER.fullmatch(name):
            raise ValueError("Unzulaessiger Dateipfad")

        if not isinstance(daten["daten"]["messwerte"], dict):
            raise ValueError("Ungueltige Messwerte")

    return paket


def speichern(paket):

    global _cloud_snapshot

    messzeiten = []

    for name, daten in paket["dateien"].items():

        if name == "dwd_stationen.json":
            continue

        for messwert in daten["daten"]["messwerte"].values():

            if not messwert or messwert.get("plausibel") is not True:
                continue

            try:
                zeit = datetime.fromisoformat(
                    messwert["messzeit_utc"]
                )

                if zeit.utcoffset() is not None:
                    messzeiten.append(zeit.timestamp())

            except (ValueError, TypeError, KeyError):
                continue


    for name, daten in paket["dateien"].items():

        pfad = ZIEL / name
        pfad.parent.mkdir(parents=True, exist_ok=True)

        fd, temp = tempfile.mkstemp(
            dir=pfad.parent,
            suffix=".tmp"
        )

        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(
                    daten, f,
                    ensure_ascii=False,
                    allow_nan=False
                )

            os.replace(temp, pfad)

        finally:
            if os.path.exists(temp):
                os.unlink(temp)

    _cloud_snapshot = (
        paket["erstellt_utc"],
        tuple(messzeiten)
    )

    LOGGER.info(
        "CLOUD DATEN: %s Dateien importiert | Paketzeit: %s",
        len(paket["dateien"]),
        paket["erstellt_utc"]
    )


async def cloud_daten_dienst():

    etag = None

    async with httpx.AsyncClient(
        timeout=45,
        follow_redirects=True
    ) as client:

        while True:

            try:

                headers = {}

                if etag:
                    headers["If-None-Match"] = etag

                antwort = await client.get(
                    URL, headers=headers
                )

                if antwort.status_code != 304:

                    antwort.raise_for_status()

                    paket = await asyncio.to_thread(
                        paket_pruefen,
                        antwort.content
                    )

                    await asyncio.to_thread(
                        speichern, paket
                    )

                    etag = antwort.headers.get("ETag")

            except asyncio.CancelledError:
                raise

            except Exception:
                LOGGER.exception(
                    "CLOUD DATEN: Import fehlgeschlagen"
                )

            await asyncio.sleep(600)


def cloud_daten_registrieren(app):

    if os.environ.get("RENDER", "").lower() != "true":
        return

    @app.on_event("startup")
    async def cloud_daten_start():

        app.state.cloud_daten_task = asyncio.create_task(
            cloud_daten_dienst()
        )

    @app.on_event("shutdown")
    async def cloud_daten_stop():

        task = getattr(
            app.state, "cloud_daten_task", None
        )

        if task is not None:

            task.cancel()

            try:
                await task
            except asyncio.CancelledError:
                pass
