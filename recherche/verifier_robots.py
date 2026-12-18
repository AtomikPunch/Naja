"""Contrôle croisé : les robots, réécrits de zéro, retrouvent-ils les chiffres de l'étude v4 ?

Les bougies de MakeNoMistakes (data/v4/bars/*.pkl) sont d'abord converties en .npz par son propre Python.
Usage : python recherche/verifier_robots.py DOSSIER_DES_NPZ
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from essaim.robots import ROBOTS, resultats  # noqa: E402

COUT = {"NASDAQ": 1.5e-4, "ETH": 12e-4}
FICHIER = {"NASDAQ": "NAS100_5m.npz", "ETH": "ETH_5m.npz"}


def charger(nom: str) -> pd.DataFrame:
    """Le fichier .npz contient ts (secondes UTC), v (o h l c) et pos (place dans la séance)."""
    z = np.load(Path(sys.argv[1]) / nom)
    vraies = z["pos"] < z["pos"].max()          # la dernière bougie de chaque séance est artificielle
    return pd.DataFrame(z["v"][vraies], index=z["ts"][vraies], columns=["o", "h", "l", "c"])


if __name__ == "__main__":
    for r in ROBOTS:
        b = charger(FICHIER[r.marche])
        x = resultats(r, b, COUT[r.marche])
        for a, z in (("2011-01-01", "2019-12-31"), ("2020-01-01", "2026-11-28")):
            y = x[(x.index >= a) & (x.index <= z)]
            ans = (pd.Timestamp(y.index[-1]) - pd.Timestamp(y.index[0])).days / 365.25
            total = float((1 + y["net"]).prod())
            jours = 365 if r.marche == "ETH" else 252
            print(f"{r.code:12} {a[:4]}-{z[:4]} séances {len(y):5} | par an {100 * (total ** (1 / ans) - 1):6.1f} % | "
                  f"Sharpe {y['net'].mean() / y['net'].std() * np.sqrt(jours):5.2f} | séances positives "
                  f"{100 * (y['net'] > 0).mean():4.0f} % | avant frais {100 * (float((1 + y['brut']).prod()) ** (1 / ans) - 1):6.1f} %")
