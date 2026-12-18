"""Les robots témoins : trois règles de day trading SANS Claude, figées avant le départ.

Ce sont les trois candidates désignées par l'étude v4 de MakeNoMistakes (12/12/2026). Elles ont brillé
en 2020-2026, mais on les a choisies après coup : elles n'ont rien prouvé. Le seul test honnête est en
direct, sans y toucher. Leur résultat se recalcule entièrement à partir des bougies : même si le PC est
éteint une journée, rien n'est perdu.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import prix
from .base import Base
from .config import MARCHES
from .courtier import couts
from .temps import en_date

PAS_MIN = 5


@dataclass(frozen=True)
class Robot:
    code: str
    nom: str
    marche: str
    zone: str
    debut: str
    n: int                  # bougies de 5 min par séance
    regle: str              # cassure, bruit
    k: float = 0.0          # cassure : part de l'amplitude de la veille
    jours: int = 0          # bruit : profondeur de la moyenne
    vente: bool = True
    explication: str = ""


ROBOTS = [
    Robot("ndx_bruit", "Robot Bruit (Nasdaq)", "NASDAQ", "America/New_York", "09:30", 78, "bruit", jours=20,
          explication="Toutes les 30 minutes, suit le mouvement si le Nasdaq sort de sa zone d'agitation "
                      "habituelle. Ferme tout à la clôture."),
    Robot("ndx_cassure", "Robot Cassure (Nasdaq)", "NASDAQ", "America/New_York", "09:30", 78, "cassure", k=0.3,
          explication="Suit le premier mouvement qui dépasse 30 % de l'amplitude de la veille. Ferme à la clôture."),
    Robot("eth_cassure", "Robot Cassure (Ether)", "ETH", "UTC", "00:00", 287, "cassure", k=0.8, vente=False,
          explication="Achète l'ether quand il monte de plus de 80 % de l'amplitude de la veille. Vend en fin de journée."),
]


def seances(b: pd.DataFrame, r: Robot) -> tuple[list, np.ndarray]:
    """Découpe en séances complètes. Rend les dates et un tableau (séance, bougie, o h l c)."""
    if b.empty:
        return [], np.empty((0, r.n, 4))
    local = pd.to_datetime(b.index, unit="s", utc=True).tz_convert(r.zone)
    h, m = map(int, r.debut.split(":"))
    place = np.asarray((local.hour * 60 + local.minute - h * 60 - m) // PAS_MIN)
    garde = (place >= 0) & (place < r.n)
    jours, place, v = np.asarray(local.date)[garde], place[garde], b[prix.COLS].to_numpy()[garde]
    dates, blocs = [], []
    for jour in pd.unique(jours):
        ici = jours == jour
        p, x = place[ici], v[ici]
        if p[0] != 0 or p[-1] != r.n - 1 or (np.diff(p) > 4).any():      # trou de plus de 15 min : écartée
            continue
        grille = np.full((r.n, 4), np.nan)
        grille[p] = x
        for i in range(1, r.n):                                           # minutes sans échange : prix inchangé
            if np.isnan(grille[i, 0]):
                grille[i] = grille[i - 1, 3]
        dates.append(jour)
        blocs.append(grille)
    return dates, np.array(blocs) if blocs else np.empty((0, r.n, 4))


def positions(r: Robot, dates: list, g: np.ndarray) -> np.ndarray:
    """Position tenue après la clôture de chaque bougie (décidée avec le passé uniquement)."""
    s, n = len(dates), r.n
    w = np.zeros((s, n))
    if s == 0:
        return w
    ouverture, cloture = g[:, 0, 0], g[:, -1, 3]
    amplitude = g[:, :, 1].max(axis=1) - g[:, :, 2].min(axis=1)
    if r.regle == "bruit":
        ecart = np.abs(g[:, :, 3] / ouverture[:, None] - 1)
        seuil = pd.DataFrame(ecart).rolling(r.jours, min_periods=r.jours).mean().shift(1).to_numpy()
    for i in range(1, s):
        if (dates[i] - dates[i - 1]).days > 5:
            continue
        etat = 0.0
        for p in range(n - 1):
            c = g[i, p, 3]
            if r.regle == "cassure":
                if etat == 0:
                    if c > ouverture[i] + r.k * amplitude[i - 1]:
                        etat = 1.0
                    elif r.vente and c < ouverture[i] - r.k * amplitude[i - 1]:
                        etat = -1.0
            elif (p + 1) % 6 == 0 and seuil[i, p] == seuil[i, p]:
                haut, bas = max(ouverture[i], cloture[i - 1]), min(ouverture[i], cloture[i - 1])
                etat = 1.0 if c > haut * (1 + seuil[i, p]) else -1.0 if c < bas * (1 - seuil[i, p]) else 0.0
            w[i, p] = etat
        w[i, n - 1] = 0.0
    return w


def resultats(r: Robot, b: pd.DataFrame, cout: float | None = None) -> pd.DataFrame:
    """Rendement net par séance, sans levier. Ordre exécuté à l'ouverture de la bougie suivante."""
    dates, g = seances(b, r)
    w = positions(r, dates, g)
    lignes = []
    for i, jour in enumerate(dates):
        valeur, pos, entree, ordres, brut = 1.0, 0.0, 0.0, 0, 1.0
        for p in range(r.n):
            voulu = w[i, p - 1] if p else 0.0
            if voulu != pos:
                px = g[i, p, 0]
                demi, gliss = couts(MARCHES[r.marche], px)
                part = cout if cout is not None else (demi + gliss) / px
                if pos:
                    valeur *= (1 + pos * (px / entree - 1)) * (1 - part)
                    brut *= 1 + pos * (px / entree - 1)
                if voulu:
                    valeur *= 1 - part
                    entree = px
                ordres += 1
                pos = voulu
        if pos:
            px = g[i, -1, 3]
            demi, gliss = couts(MARCHES[r.marche], px)
            part = cout if cout is not None else (demi + gliss) / px
            valeur *= (1 + pos * (px / entree - 1)) * (1 - part)
            brut *= 1 + pos * (px / entree - 1)
            ordres += 1
        lignes.append((str(jour), valeur - 1, brut - 1, ordres))
    return pd.DataFrame(lignes, columns=["jour", "net", "brut", "ordres"]).set_index("jour")


def bilan(base: Base, depart: int, capital: float) -> list[dict]:
    """Résultats en direct depuis le départ (le passé ne sert qu'à chauffer les règles)."""
    depuis_jour, lot = str(en_date(depart).date()), []
    for r in ROBOTS:
        x = resultats(r, prix.bougies(base, r.marche, depart - 75 * 86400))
        direct = x[x.index > depuis_jour]       # le jour du départ ne compte pas
        valeur = capital * float((1 + direct["net"]).prod())
        lot.append({"code": r.code, "nom": r.nom, "marche": r.marche, "explication": r.explication,
                    "seances": len(direct), "seances_jouees": int((direct["ordres"] > 0).sum()),
                    "valeur": valeur, "gain": valeur - capital,
                    "dernier_jour": direct.index[-1] if len(direct) else None,
                    "dernier": float(direct["net"].iloc[-1]) * 100 if len(direct) else 0.0})
    return lot
