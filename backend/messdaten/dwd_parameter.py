DWD_VERSION = "v24.03"
DWD_QUELLE = "Deutscher Wetterdienst - CDC"
DWD_LIZENZ = "CC BY 4.0"
DWD_FEHLWERT = -999
DWD_ZEITZONE = "UTC"

MESSNETZE = {

    "air_temperature": {
        "dateipraefix": "10minutenwerte_TU",
        "parameter": {
            "TT_10": ("temperatur_2m_c", "°C"),
            "TM5_10": ("temperatur_5cm_c", "°C"),
            "TD_10": ("taupunkt_c", "°C"),
            "RF_10": ("luftfeuchtigkeit_prozent", "%"),
            "PP_10": ("stationsluftdruck_hpa", "hPa")
        }
    },

    "precipitation": {
        "dateipraefix": "10minutenwerte_nieder",
        "parameter": {
            "RWS_10": ("niederschlag_10min_mm", "mm"),
            "RWS_DAU_10": ("niederschlagsdauer_min", "min"),
            "RWS_IND_10": ("niederschlagsindikator", "Code")
        }
    },

    "wind": {
        "dateipraefix": "10minutenwerte_wind",
        "parameter": {
            "FF_10": ("wind_m_s", "m/s"),
            "DD_10": ("windrichtung_grad", "Grad")
        }
    },

    "extreme_wind": {
        "dateipraefix": "10minutenwerte_extrema_wind",
        "parameter": {
            "FX_10": ("windboeen_m_s", "m/s"),
            "FNX_10": ("windminimum_m_s", "m/s"),
            "FMX_10": ("windmaximum_mittel_m_s", "m/s"),
            "DX_10": ("boeenrichtung_grad", "Grad")
        }
    },

    "extreme_temperature": {
        "dateipraefix": "10minutenwerte_extrema_temp",
        "parameter": {
            "TX_10": ("temperaturmaximum_2m_c", "°C"),
            "TX5_10": ("temperaturmaximum_5cm_c", "°C"),
            "TN_10": ("temperaturminimum_2m_c", "°C"),
            "TN5_10": ("temperaturminimum_5cm_c", "°C")
        }
    },

    "solar": {
        "dateipraefix": "10minutenwerte_SOLAR",
        "parameter": {
            "DS_10": ("diffusstrahlung_j_cm2", "J/cm²"),
            "GS_10": ("globalstrahlung_j_cm2", "J/cm²"),
            "SD_10": ("sonnenscheindauer_h", "h"),
            "LS_10": ("langwellenstrahlung_j_cm2", "J/cm²")
        }
    }
}

QUALITAET = {
    1: "Nur formal geprueft",
    2: "Nach individuellen Kriterien geprueft",
    3: "Automatisch geprueft und korrigiert"
}

if __name__ == "__main__":

    print("===== DWD PARAMETERKONFIGURATION =====")

    for name, netz in MESSNETZE.items():
        print(name, ":", len(netz["parameter"]), "Parameter")

    print("-------------------------------------")
    print("Messnetze:", len(MESSNETZE))
    print("Parameter gesamt:", sum(
        len(n["parameter"]) for n in MESSNETZE.values()
    ))
    print("Zeitzone:", DWD_ZEITZONE)
    print("Lizenz:", DWD_LIZENZ)
    print("KONFIGURATION ERFOLGREICH")
