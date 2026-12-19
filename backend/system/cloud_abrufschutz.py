import json
import time
import threading
import tempfile
import os

from pathlib import Path
from urllib.parse import urlparse
from email.utils import parsedate_to_datetime

BASIS = Path(__file__).resolve().parents[2]
PAUSEN = BASIS / "daten/cloud/abrufpausen.json"

LOCK = threading.RLock()
ANFRAGEN = {}
LETZTER_ABRUF = {}

MAX_ANFRAGEN = 100
MIN_ABSTAND = 1.0


def anbieter(url):
    host = urlparse(str(url)).hostname or ""

    if host == "dwd.de" or host.endswith(".dwd.de"):
        return "dwd"

    return host.lower()


def pausen_laden():
    if not PAUSEN.exists():
        return {}

    daten = json.loads(PAUSEN.read_text(encoding="utf-8"))

    if not isinstance(daten, dict):
        raise RuntimeError("Ungueltige Abrufpausen")

    return daten


def pause_speichern(name, sekunden):
    with LOCK:
        daten = pausen_laden()
        daten[name] = max(
            float(daten.get(name, 0)),
            time.time() + sekunden
        )

        PAUSEN.parent.mkdir(parents=True, exist_ok=True)

        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=PAUSEN.parent,
            delete=False
        ) as datei:
            json.dump(daten, datei)
            temp = datei.name

        os.replace(temp, PAUSEN)


def abruf_pruefen(url):
    name = anbieter(url)

    if not name:
        raise RuntimeError("Ungueltige Wetterdatenadresse")

    with LOCK:
        if float(pausen_laden().get(name, 0)) > time.time():
            raise RuntimeError("Abrufpause aktiv: " + name)

        if name == "dwd":
            from backend.messdaten.dwd_http import abrufpause_pruefen
            abrufpause_pruefen()

        if ANFRAGEN.get(name, 0) >= MAX_ANFRAGEN:
            raise RuntimeError("Abrufkontingent erreicht: " + name)

        wartezeit = MIN_ABSTAND - (
            time.monotonic() - LETZTER_ABRUF.get(name, 0)
        )

        if wartezeit > 0:
            time.sleep(wartezeit)

        ANFRAGEN[name] = ANFRAGEN.get(name, 0) + 1
        LETZTER_ABRUF[name] = time.monotonic()


def antwort_pruefen(url, status, headers):
    if status not in (403, 429, 503):
        return

    name = anbieter(url)
    retry = str(headers.get("Retry-After", ""))
    pause = 3600

    if retry.isdigit():
        pause = max(60, int(retry))
    elif retry:
        try:
            pause = max(
                60,
                int(parsedate_to_datetime(retry).timestamp() - time.time())
            )
        except (ValueError, TypeError, OverflowError):
            pass

    if status == 403:
        pause = max(pause, 86400)

    pause_speichern(name, pause)

    if name == "dwd":
        from backend.messdaten.dwd_http import (
            pause_speichern as dwd_pause,
            gespeicherte_pause
        )
        dwd_pause(max(pause, gespeicherte_pause()))

    print("ABRUFSTOPP:", name, status, pause, "Sekunden")

    raise RuntimeError("Wetterdienst-Abrufstopp: " + name)


def geschuetzt_get(abruf, url, *args, **kwargs):
    abruf_pruefen(url)
    antwort = abruf(url, *args, **kwargs)
    antwort_pruefen(url, antwort.status_code, antwort.headers)
    return antwort


def geschuetzt_urlopen(abruf, anfrage, *args, **kwargs):
    from urllib.error import HTTPError

    url = getattr(anfrage, "full_url", anfrage)

    abruf_pruefen(url)

    try:
        antwort = abruf(anfrage, *args, **kwargs)
    except HTTPError as fehler:
        antwort_pruefen(url, fehler.code, fehler.headers)
        raise

    antwort_pruefen(url, antwort.status, antwort.headers)
    return antwort


def daten_laden(url, timeout=60):
    import httpx

    antwort = geschuetzt_get(
        httpx.get,
        url,
        timeout=timeout,
        follow_redirects=False
    )

    antwort.raise_for_status()
    return antwort.content
