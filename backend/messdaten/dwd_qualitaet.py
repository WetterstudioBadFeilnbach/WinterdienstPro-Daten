import math

GRENZWERTE = {
    "temperatur_2m_c": (-90, 60),
    "temperatur_5cm_c": (-100, 80),
    "taupunkt_c": (-100, 60),
    "luftfeuchtigkeit_prozent": (0, 100),
    "stationsluftdruck_hpa": (500, 1100),
    "niederschlag_10min_mm": (0, 300),
    "niederschlagsdauer_min": (0, 10),
    "wind_m_s": (0, 120),
    "windrichtung_grad": (0, 360),
    "windboeen_m_s": (0, 150),
    "windminimum_m_s": (0, 120),
    "windmaximum_mittel_m_s": (0, 150),
    "boeenrichtung_grad": (0, 360),
    "temperaturmaximum_2m_c": (-90, 60),
    "temperaturminimum_2m_c": (-90, 60),
    "temperaturmaximum_5cm_c": (-100, 80),
    "temperaturminimum_5cm_c": (-100, 80),
    "diffusstrahlung_j_cm2": (0, 150),
    "globalstrahlung_j_cm2": (0, 150),
    "sonnenscheindauer_h": (0, 0.167),
    "langwellenstrahlung_j_cm2": (0, 100)
}


def pruefe_messwert(parameter, wert, qn=None):

    if wert is None:
        return False, "Keine Messung"

    if not isinstance(wert, (int, float)):
        return False, "Ungueltiger Datentyp"

    if not math.isfinite(wert):
        return False, "Ungueltige Zahl"

    if wert == -999:
        return False, "DWD Fehlwert"

    if parameter == "niederschlagsindikator":

        erlaubt = (0, 1, 2, 3) if qn == 1 else (0, 1)

        if qn not in (1, 2, 3):
            return False, "Qualitaetsniveau unbekannt"

        if wert not in erlaubt:
            return False, "Ungueltiger Niederschlagsindikator"

        return True, "Plausibel"

    if parameter not in GRENZWERTE:
        return False, "Unbekannter Parameter"

    minimum, maximum = GRENZWERTE[parameter]

    if not minimum <= wert <= maximum:
        return False, "Ausserhalb des Pruefbereichs"

    return True, "Plausibel"


if __name__ == "__main__":

    tests = [
        ("temperatur_2m_c", 3.8, 2, True),
        ("temperatur_2m_c", -999, 2, False),
        ("temperatur_2m_c", 150, 2, False),
        ("luftfeuchtigkeit_prozent", 92.9, 2, True),
        ("luftfeuchtigkeit_prozent", 120, 2, False),
        ("niederschlag_10min_mm", 0.04, 2, True),
        ("niederschlag_10min_mm", 0, 2, True),
        ("niederschlag_10min_mm", -5, 2, False),
        ("windrichtung_grad", 320, 2, True),
        ("windrichtung_grad", 400, 2, False),
        ("windboeen_m_s", 2.4, 2, True),
        ("sonnenscheindauer_h", 0, 2, True),
        ("sonnenscheindauer_h", 1, 2, False),
        ("niederschlagsindikator", 3, 1, True),
        ("niederschlagsindikator", 3, 2, False),
        ("niederschlagsindikator", 1, None, False),
        ("stationsluftdruck_hpa", None, 2, False)
    ]

    print("===== DWD PLAUSIBILITAETSTEST =====")

    for parameter, wert, qn, erwartet in tests:

        gueltig, grund = pruefe_messwert(
            parameter, wert, qn
        )

        assert gueltig == erwartet, parameter

        print(parameter, wert, "|", grund, "| TEST OK")

    print("----------------------------------")
    print("Tests erfolgreich:", len(tests))
    print("PLAUSIBILITAETSTEST ABGESCHLOSSEN")
