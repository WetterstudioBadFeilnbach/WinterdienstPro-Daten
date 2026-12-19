import json
import math
from datetime import datetime, timezone
from collections import Counter

MAX_ALTER_STUNDEN = 48

def zusammenfuehren(neu, ziel, land):
    jetzt = datetime.now(timezone.utc)
    stationen = {}
    statistik = Counter()

    assert land in ("DE", "AT", "CH")
    assert neu.get("stationen"), "Keine neuen Messungen"

    quellen = []

    if ziel.exists():
        alt = json.loads(
            ziel.read_text(encoding="utf-8-sig")
        )

        if alt.get("quelle") != neu.get("quelle"):
            raise RuntimeError("Datenquelle stimmt nicht ueberein")

        quellen.append(alt)

    quellen.append(neu)

    for daten in quellen:
        for s in daten["stationen"]:
            try:
                sid = str(s.get("station_id") or "").strip()
                hs = s["schnee_cm"]

                if not sid or s["land"] != land:
                    raise ValueError("Stationskennung")

                if s["datentyp"] != "Messung":
                    raise ValueError("Keine Originalmessung")

                if (
                    type(hs) not in (int, float)
                    or not math.isfinite(hs)
                    or hs < 0
                ):
                    raise ValueError("Schneehoehe")

                zeit = datetime.fromisoformat(
                    s["messzeit_utc"].replace("Z", "+00:00")
                )

                if zeit.utcoffset() is None or zeit > jetzt:
                    raise ValueError("Messzeit")

                alter = (jetzt - zeit).total_seconds() / 60

                if alter > MAX_ALTER_STUNDEN * 60:
                    statistik["abgelaufen"] += 1
                    continue

                bisher = stationen.get(sid)

                if bisher is None or zeit >= bisher[0]:
                    stationen[sid] = (zeit, dict(s))

                if daten is neu:
                    statistik["neue_gueltige_messungen"] += 1

            except (ValueError, TypeError, KeyError, AttributeError):
                statistik["ungueltig"] += 1

    if not statistik["neue_gueltige_messungen"]:
        raise RuntimeError("Keine gueltigen neuen Messungen")

    punkte = []

    for sid, (zeit, s) in sorted(stationen.items()):
        alter = (jetzt - zeit).total_seconds() / 60

        grenze1, grenze2 = (90, 180) if land == "DE" else (30, 60)
        status = (
            "aktuell" if alter <= grenze1 else
            "verzoegert" if alter <= grenze2 else
            "veraltet"
        )

        s["alter_minuten"] = round(alter, 2)
        s["aktuell"] = status == "aktuell"
        s["status"] = status

        statistik[status] += 1
        punkte.append(s)

    if not punkte:
        raise RuntimeError("Keine gueltigen Stationsdaten")

    ausgabe = dict(neu)
    ausgabe["stationen"] = punkte
    ausgabe["gueltige_schneemessungen"] = len(punkte)

    if land in ("DE", "AT"):
        ausgabe["aktuelle_schneemessungen"] = statistik["aktuell"]
    else:
        ausgabe["aktuelle_stationen"] = statistik["aktuell"]

    ausgabe["verzoegerte_stationen"] = statistik["verzoegert"]
    ausgabe["veraltete_stationen"] = statistik["veraltet"]
    ausgabe["ungueltige_messzeiten"] = 0

    ausgabe["messwertspeicher"] = {
        "version": "0.1.0",
        "max_alter_stunden": MAX_ALTER_STUNDEN,
        "zusammengefuehrt_utc": jetzt.isoformat(),
        "statistik": dict(statistik)
    }

    return ausgabe
