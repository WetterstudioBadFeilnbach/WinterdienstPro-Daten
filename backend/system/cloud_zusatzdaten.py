import json
import gzip
import base64
import io
from PIL import Image
import os
import re
import tempfile
from pathlib import Path
from datetime import datetime, timezone

BASIS = Path(__file__).resolve().parents[2]

MAX_PAKET = 25 * 1024 * 1024
MAX_ENTPACKT = 60 * 1024 * 1024

MODULE = {
    "sichtweite": {
        "sichtweiten_aktuell.json":
            "daten/messdaten/sichtweite/sichtweiten_aktuell.json"
    },
    "swis": {
        "swis_stationen_test_automatik.json":
            "daten/strassen/swis/swis_stationen_test_automatik.json"
    },
    "schnee": {
        "schneemessungen_alpenraum_aktuell.json":
            "daten/inversionskompass/schneemessungen_alpenraum_aktuell.json"
    }
}


def zielpfad(modul, name):
    if modul == "radar":
        if re.fullmatch(r"(?:radar_\d{8}_\d{4}\.json|(?:radar|abdeckung)_\d{8}_\d{4}\.png)", name):
            return BASIS / "daten/radar/verarbeitet" / name
        raise ValueError("Radar-Dateiname ungueltig")

    pfad = MODULE.get(modul, {}).get(name)
    if not pfad:
        raise ValueError("Datei nicht freigegeben")

    return BASIS / pfad


def zeit_pruefen(wert):
    zeit = datetime.fromisoformat(wert)
    if zeit.tzinfo is None:
        raise ValueError("Zeitzone fehlt")
    if zeit > datetime.now(timezone.utc):
        raise ValueError("Zeitpunkt liegt in der Zukunft")
    return zeit


def paket_pruefen(rohdaten, modul):
    if len(rohdaten) > MAX_PAKET:
        raise ValueError("Paket zu gross")

    import io

    with gzip.GzipFile(fileobj=io.BytesIO(rohdaten)) as gz:
        inhalt = gz.read(MAX_ENTPACKT + 1)

    if len(inhalt) > MAX_ENTPACKT:
        raise ValueError("Entpacktes Paket zu gross")

    paket = json.loads(inhalt)

    if paket["modul"] != modul:
        raise ValueError("Falsches Modul")

    zeit_pruefen(paket["erstellt_utc"])

    dateien = paket["dateien"]

    if not isinstance(dateien, dict) or not dateien:
        raise ValueError("Keine Dateien")

    if len(dateien) > 100:
        raise ValueError("Zu viele Dateien")

    for name, daten in dateien.items():
        zielpfad(modul, name)

        if modul == "radar" and name.endswith(".png"):
            if not isinstance(daten, str):
                raise ValueError("Bilddaten fehlen")
            bild = base64.b64decode(daten, validate=True)
            if len(bild) > 5 * 1024 * 1024:
                raise ValueError("Radarbild zu gross")
            with Image.open(io.BytesIO(bild)) as im:
                if im.format != "PNG":
                    raise ValueError("Kein PNG")
                if im.width * im.height > 10000000:
                    raise ValueError("Bildaufloesung zu gross")
                im.verify()
            continue

        if not isinstance(daten, dict):
            raise ValueError("Ungueltige Datenstruktur")

        if modul == "radar":
            zeit_pruefen(daten["messzeit_utc"])
            for feld in ("bild", "abdeckung"):
                bildname = daten[feld]
                if not re.fullmatch(
                    r"(radar|abdeckung)_\d{8}_\d{4}\.png",
                    bildname
                ):
                    raise ValueError("Bildname ungueltig")
                if bildname not in dateien:
                    raise ValueError("Radarbild fehlt")

        if modul != "radar":
            stationen = daten.get("stationen")
            if not isinstance(stationen, (list, dict)) or not stationen:
                raise ValueError("Keine Stationen")

        json.dumps(daten, allow_nan=False)

    return paket


def atomar_speichern(ziel, daten):
    ziel.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp = tempfile.mkstemp(
        dir=ziel.parent,
        suffix=".tmp"
    )

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(
                daten,
                f,
                ensure_ascii=False,
                allow_nan=False
            )
        os.replace(tmp, ziel)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def importieren(rohdaten, modul):
    paket = paket_pruefen(rohdaten, modul)

    dateien = paket["dateien"]

    for name in sorted(dateien, key=lambda n: not n.endswith(".png")):
        daten = dateien[name]
        ziel = zielpfad(modul, name)

        if modul == "radar" and name.endswith(".png"):
            ziel.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=ziel.parent)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(base64.b64decode(daten, validate=True))
                os.replace(tmp, ziel)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
        else:
            atomar_speichern(ziel, daten)

    return {
        "modul": modul,
        "paketzeit": paket["erstellt_utc"],
        "dateien": len(paket["dateien"])
    }


import asyncio
import logging
import httpx

LOGGER = logging.getLogger("uvicorn.error")

QUELLE = (
    "https://raw.githubusercontent.com/"
    "WetterstudioBadFeilnbach/WinterdienstPro-Daten/"
    "main/zusatzdaten/"
)

ETAGS = {}
PAUSEN = {}
TASK = None


async def modul_laden(client, modul):
    import time

    if time.monotonic() < PAUSEN.get(modul, 0):
        return

    headers = {}

    if modul in ETAGS:
        headers["If-None-Match"] = ETAGS[modul]

    async with client.stream(
        "GET",
        QUELLE + modul + ".json.gz",
        headers=headers
    ) as antwort:

        if antwort.status_code == 304:
            return

        if antwort.status_code in (429, 503):
            retry = antwort.headers.get("Retry-After", "")
            pause = max(60, int(retry)) if retry.isdigit() else 3600
            PAUSEN[modul] = time.monotonic() + pause
            LOGGER.warning(
                "CLOUD ZUSATZDATEN: %s Abrufpause %s Sekunden",
                modul, pause
            )
            return

        if antwort.status_code == 404:
            PAUSEN[modul] = time.monotonic() + 3600
            return

        antwort.raise_for_status()

        puffer = bytearray()

        async for block in antwort.aiter_bytes():
            puffer.extend(block)

            if len(puffer) > MAX_PAKET:
                raise ValueError("Cloudpaket zu gross")

        ergebnis = await asyncio.to_thread(
            importieren, bytes(puffer), modul
        )

        if antwort.headers.get("ETag"):
            ETAGS[modul] = antwort.headers["ETag"]

        LOGGER.info("CLOUD ZUSATZDATEN: %s", ergebnis)


async def cloud_zusatzdaten_betrieb(module):
    async with httpx.AsyncClient(
        timeout=60,
        follow_redirects=False
    ) as client:

        await asyncio.sleep(20)

        while True:
            for modul in module:
                try:
                    await modul_laden(client, modul)
                except Exception:
                    LOGGER.exception(
                        "CLOUD ZUSATZDATEN: %s Importfehler",
                        modul
                    )

                await asyncio.sleep(5)

            await asyncio.sleep(600)


async def cloud_zusatzdaten_start():
    global TASK

    if os.environ.get("RENDER", "").lower() != "true":
        return

    module = os.environ.get(
        "CLOUD_ZUSATZDATEN_MODULE", ""
    ).split(",")

    module = list(dict.fromkeys(
        m.strip() for m in module
        if m.strip() in ("sichtweite", "swis", "radar", "schnee")
    ))

    if not module:
        return

    TASK = asyncio.create_task(
        cloud_zusatzdaten_betrieb(module)
    )


async def cloud_zusatzdaten_stop():
    global TASK

    if TASK is not None:
        TASK.cancel()

        try:
            await TASK
        except asyncio.CancelledError:
            pass

        TASK = None
