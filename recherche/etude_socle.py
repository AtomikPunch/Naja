"""Rejoue le socle sur le passé, compare à l'étude d'origine, et calcule ce que « 10 euros par jour » demande.

Écrit recherche/resultats.json, lu par le tableau de bord et le jeu.  Usage : python recherche/etude_socle.py
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI.parent))
from essaim import prix, socle  # noqa: E402

FLAT_TAX, LIVRET_A = 0.314, 0.017      # taux en vigueur en décembre 2026
PRUDENT = 0.054     # la même méthode rejouée année après année de 2006 à 2026 (MakeNoMistakes, en dollars)


def arrondi(m: dict) -> dict:
    return {k: round(v, 4) for k, v in m.items()}


if __name__ == "__main__":
    d = socle.charger()
    out = {"genere_le": str(d["clo"].index[-1].date()), "comparaison": {}, "periodes": {}}

    h = socle.historique(d, "2020-01-01", "2026-11-28")
    out["comparaison"] = {"mon_code_usd": arrondi(socle.mesures(h["total"])),
                          "etude_origine_usd": {"par_an": 0.102, "agitation": 0.096, "pire_chute": -0.147}}
    print("2020-2026 en dollars, à comparer à 10,2 % / 9,6 % / -14,7 % :", out["comparaison"]["mon_code_usd"])

    euro = d["euro"]
    total = {}
    for nom, a in (("2015-2026", "2015-10-01"), ("2020-2026", "2020-01-01")):
        x = socle.historique(d, a)
        v = socle.en_euros(x["total"], euro)
        total[nom] = v
        spy = socle.en_euros((d["clo"]["SPY"].loc[a:] / d["clo"]["SPY"].loc[a:].iloc[0]), euro)
        out["periodes"][nom] = {"socle_eur": arrondi(socle.mesures(v)), "socle_usd": arrondi(socle.mesures(x["total"])),
                                "sp500_eur": arrondi(socle.mesures(spy))}
        print(nom, json.dumps(out["periodes"][nom]))
    etf = socle.en_euros(socle.historique(d, "2016-01-01")["etf"], euro)
    out["periodes"]["etf_seuls_2016"] = arrondi(socle.mesures(etf))

    v = total["2015-2026"]
    mois = v.resample("ME").last().pct_change().dropna()
    out["mois"] = [round(float(x), 4) for x in mois]
    jours = v[v.index.dayofweek < 5].pct_change().dropna()
    out["part_jours_positifs"] = round(float((jours > 0).mean()), 3)
    out["mois_positifs"] = round(float((mois > 0).mean()), 3)

    test = out["periodes"]["2020-2026"]["socle_eur"]["par_an"]
    out["capital_pour_10"] = {
        f"{100 * t:.1f}": {"avant_impot": round(3650 / t), "apres_impot": round(3650 / (1 - f) / t)}
        for t, f in ((LIVRET_A, 0.0), (PRUDENT, FLAT_TAX), (round(test, 3), FLAT_TAX))}
    out["gain_jour_socle_8000"] = round(8000 * test / 365, 2)
    out["courbe"] = [[str(i.date()), round(float(x), 4)] for i, x in v.resample("W").last().items()]
    (ICI / "resultats.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print({k: out[k] for k in ("capital_pour_10", "part_jours_positifs", "mois_positifs", "gain_jour_socle_8000")})
