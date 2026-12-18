"""Fabrique donnees/historique/annonces.csv : annonces économiques passées, avec résultat et prévision.

Sources : archive publique Forex Factory (Hugging Face, Ehsanrs2/Forex_Factory_Calendar, 2007 au 07/04/2025), puis,
pour les dates américaines plus récentes, le calendrier officiel recopié par XOOMAR (sans résultat ni prévision).
Dans l'archive, l'heure manque souvent : on garde la DATE, et l'heure vient des horaires officiels de publication.
Usage : python recherche/preparer_annonces.py dossier_des_csv
"""
import re
import sys
from pathlib import Path

import pandas as pd

NY, FR, LO, PE = "America/New_York", "Europe/Berlin", "Europe/London", "Asia/Shanghai"
# clé : (devise, titres, zone, [(à partir du, heure officielle)])
OFFICIEL = {
    "emploi_us": ("USD", ["Non-Farm Employment Change"], NY, [("2007", "08:30")]),
    "cpi_us": ("USD", ["Core CPI m/m"], NY, [("2007", "08:30")]),
    "ppi_us": ("USD", ["PPI m/m"], NY, [("2007", "08:30")]),
    "ventes_us": ("USD", ["Core Retail Sales m/m"], NY, [("2007", "08:30")]),
    "pib_us": ("USD", ["Advance GDP q/q"], NY, [("2007", "08:30")]),
    "chomage_us": ("USD", ["Unemployment Claims"], NY, [("2007", "08:30")]),
    "ism_industrie": ("USD", ["ISM Manufacturing PMI"], NY, [("2007", "10:00")]),
    "ism_services": ("USD", ["ISM Services PMI", "ISM Non-Manufacturing PMI"], NY, [("2007", "10:00")]),
    "confiance_us": ("USD", ["CB Consumer Confidence"], NY, [("2007", "10:00")]),
    "fed": ("USD", ["FOMC Statement"], NY, [("2013-03-20", "14:00")]),
    "minutes_fed": ("USD", ["FOMC Meeting Minutes"], NY, [("2007", "14:00")]),
    "bce": ("EUR", ["Main Refinancing Rate", "Minimum Bid Rate"], FR, [("2007", "13:45"), ("2022-07-21", "14:15")]),
    "zew": ("EUR", ["German ZEW Economic Sentiment"], FR, [("2007", "11:00")]),
    "boe": ("GBP", ["Official Bank Rate"], LO, [("2007", "12:00")]),
    "cpi_uk": ("GBP", ["CPI y/y"], LO, [("2007", "09:30"), ("2020-03-25", "07:00")]),
    "pmi_chine": ("CNY", ["Manufacturing PMI"], PE, [("2012", "09:00"), ("2022-01-01", "09:30")]),
    "cpi_chine": ("CNY", ["CPI y/y"], PE, [("2012", "09:30")]),
    "pib_chine": ("CNY", ["GDP q/y"], PE, [("2012", "10:00")]),
}
XOOMAR = {"emploi_us": "Nonfarm Payrolls", "cpi_us": "Consumer Price Index", "ppi_us": "Producer Price Index",
          "ventes_us": "Retail", "pib_us": "GDP", "fed": "FOMC Rate Decision"}


def nombre(x):
    m = re.fullmatch(r"\s*([<>]?)(-?[\d.,]+)\s*([%KMBT]?)\s*", str(x))
    if not m:
        return float("nan")
    return float(m[2].replace(",", "")) * {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}.get(m[3], 1)


def heure_officielle(dates: pd.Series, zone: str, regles) -> pd.Series:
    h = pd.Series(pd.NaT, index=dates.index, dtype="object")
    for debut, hm in regles:
        h[dates >= pd.Timestamp(debut)] = hm
    garde = h.notna()
    t = pd.to_datetime(dates[garde].dt.strftime("%Y-%m-%d ") + h[garde]).dt.tz_localize(zone)
    return t.dt.tz_convert("UTC")


def main(dossier: Path) -> pd.DataFrame:
    d = pd.read_csv(dossier / "ff.csv", usecols=["DateTime", "Currency", "Event", "Actual", "Forecast", "Previous"])
    d["jour"] = pd.to_datetime(d["DateTime"].str[:10])
    d["sans_heure"] = d["DateTime"].str[11:19] == "00:00:00"
    d["archive"] = pd.to_datetime(d["DateTime"], utc=True)
    lot = []
    for cle, (devise, titres, zone, regles) in OFFICIEL.items():
        x = d[(d["Currency"] == devise) & d["Event"].isin(titres)].drop_duplicates("jour")
        t = heure_officielle(x["jour"], zone, regles)
        x = x.loc[t.index].assign(utc=t)
        v = x[~x["sans_heure"]]
        ecart = ((v["archive"] - v["utc"]).dt.total_seconds() / 60).round()
        print(f"{cle:14s} {len(x):4d} annonces, {x['jour'].min().date()} au {x['jour'].max().date()}, dont {len(v)} avec heure. "
              f"Écart en minutes : {ecart.value_counts().head(4).to_dict()}")
        lot.append(pd.DataFrame({"ts": x["utc"].dt.as_unit("s").astype("int64"), "cle": cle, "resultat": x["Actual"].map(nombre),
                                 "prevision": x["Forecast"].map(nombre), "precedent": x["Previous"].map(nombre)}))
    s = pd.concat(lot)
    r = pd.read_csv(dossier / "xoomar.csv")
    r["ts"] = pd.to_datetime(r["scheduled_at"], utc=True).dt.as_unit("s").astype("int64")
    fin = int(d["archive"].max().timestamp())
    for cle, motif in XOOMAR.items():
        x = r[r["event_name"].str.contains(motif, regex=False)]
        if cle == "pib_us":
            x = x[x["event_name"].str.contains("Advance")]
        communs = set(s[s["cle"] == cle]["ts"]) & set(x["ts"])
        print(f"{cle:14s} XOOMAR {len(x)} ({sorted(set(x['event_name']))[:3]}), {len(communs)} en commun à la seconde près, "
              f"{(x['ts'] > fin).sum()} ajoutées")
        x = x[x["ts"] > fin]
        s = pd.concat([s, pd.DataFrame({"ts": x["ts"], "cle": cle})])
    return s.sort_values(["ts", "cle"]).drop_duplicates(["ts", "cle"])


if __name__ == "__main__":
    s = main(Path(sys.argv[1]))
    f = Path(__file__).resolve().parent.parent / "donnees" / "historique" / "annonces.csv"
    f.parent.mkdir(parents=True, exist_ok=True)
    s.to_csv(f, index=False)
    print(len(s), "annonces écrites")
