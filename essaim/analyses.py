"""Analyses chiffrées, faites par du code et non par un modèle : liens entre marchés, situations passées qui
ressemblent à aujourd'hui, positions des grands fonds.

Les agents reçoivent ces tableaux tout faits : ils n'ont rien à calculer de tête, donc rien à inventer. Ce sont des
descriptions, pas des stratégies : aucun réglage n'a été choisi parce qu'il gagnait.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import historique, prix
from .base import Base
from .config import MARCHES
from .indicateurs import journees_completes

VOISINS, HORIZONS = 60, (1, 5)          # journées les plus ressemblantes ; suite mesurée à 1 et 5 séances


# --- liens entre marchés -----------------------------------------------------------------------------
def correlations(base: Base, codes: list[str], instant: int, jours: int = 30) -> pd.DataFrame:
    """Corrélation des variations heure par heure. Vide de sens sous 60 heures communes : on met alors 0."""
    cours = {}
    for c in codes:
        b = prix.bougies(base, c, instant - jours * 86400, instant)
        if len(b):
            cours[c] = prix.regrouper(b, 3600)["c"]
    if not cours:
        return pd.DataFrame()
    x = np.log(pd.DataFrame(cours)).sort_index()
    # variation entre deux heures qui se suivent seulement : ni nuit, ni week-end
    suite = pd.Series(x.index, index=x.index).diff() == 3600
    return x.diff().where(suite, axis=0).corr(min_periods=60).fillna(0.0)


def liens(corr: pd.DataFrame, fiches: dict) -> dict:
    """Les paires les plus liées, et celles qui devraient bouger ensemble mais ne le font pas depuis 24 heures."""
    codes = [c for c in corr.index if c in fiches]
    force = {c: fiches[c]["var_24h"] / 100 * fiches[c]["prix"] / fiches[c]["atr_j1"] for c in codes}
    paires = []
    for i, a in enumerate(codes):
        for b in codes[i + 1:]:
            r = float(corr.at[a, b])
            if abs(r) >= 0.5 and np.isfinite([force[a], force[b]]).all():
                signe = 1 if r > 0 else -1
                paires.append({"a": a, "b": b, "correlation": round(r, 2), "a_24h_atr": round(force[a], 2),
                               "b_24h_atr": round(force[b], 2), "decalage_atr": round(abs(force[a] - signe * force[b]), 2)})
    return {"plus_lies": sorted(paires, key=lambda x: -abs(x["correlation"]))[:14],
            "decales": sorted((x for x in paires if x["decalage_atr"] >= 0.6), key=lambda x: -x["decalage_atr"])[:10]}


# --- situations passées ressemblantes ------------------------------------------------------------------
def _traits(c: np.ndarray, amplitude: np.ndarray) -> np.ndarray:
    """Une ligne par journée : mouvement sur 1, 5 et 20 séances, place dans les 20 dernières, agitation. En amplitudes
    habituelles, donc comparables d'une année à l'autre. Aucune valeur ne regarde après sa journée."""
    s, a = pd.Series(c), pd.Series(amplitude)
    haut, bas = s.rolling(20).max(), s.rolling(20).min()
    return np.column_stack([(s - s.shift(1)) / a, (s - s.shift(5)) / a / np.sqrt(5), (s - s.shift(20)) / a / np.sqrt(20),
                            2 * (s - bas) / (haut - bas).replace(0, np.nan) - 1, np.log(a / a.rolling(120).mean()) * 2])


def ressemblances(cloture: np.ndarray, actuel: float | None = None) -> dict | None:
    """Que s'est-il passé après les journées qui ressemblent le plus à aujourd'hui ? `actuel` : prix du moment."""
    c = np.asarray(cloture, float)
    if actuel is not None:
        c = np.r_[c, actuel]
    if len(c) < 750:
        return None
    amplitude = pd.Series(np.abs(np.diff(c, prepend=c[0]))).rolling(14).mean().to_numpy()
    amplitude[amplitude <= 0] = np.nan
    x, ici = _traits(c, amplitude), len(c) - 1
    loin = np.sqrt(((x - x[ici]) ** 2).sum(axis=1))
    loin[max(0, ici - max(HORIZONS)):] = np.nan            # la suite de ces journées n'est pas encore connue
    if not np.isfinite(x[ici]).all():
        return None
    choisis: list[int] = []
    for i in np.argsort(loin):                             # nan à la fin
        if not np.isfinite(loin[i]) or len(choisis) >= VOISINS:
            break
        if all(abs(i - k) > 3 for k in choisis):           # deux journées voisines racontent la même histoire
            choisis.append(int(i))
    if len(choisis) < VOISINS // 2:
        return None
    k, sortie = np.array(choisis), {"cas": len(choisis)}
    valides = np.arange(140, ici - max(HORIZONS))
    for h in HORIZONS:
        suite = (c[k + h] - c[k]) / amplitude[k]
        base = (c[valides + h] - c[valides]) / amplitude[valides]
        erreur = float(np.std(suite, ddof=1) / np.sqrt(len(suite)))
        sortie[f"j{h}"] = {"hausses_pct": round(float((suite > 0).mean() * 100)), "habituel_pct": round(float((base > 0).mean() * 100)),
                           "suite_moyenne_atr": round(float(suite.mean()), 2),
                           "ecart_a_l_habitude_t": round(float((suite.mean() - np.nanmean(base)) / erreur), 1) if erreur > 0 else 0.0}
    return sortie


def passe(base: Base, fiches: dict, instant: int) -> dict[str, dict]:
    lot = {}
    for c, f in fiches.items():
        try:
            r = ressemblances(journees_completes(c, instant, base)["c"].to_numpy(), f["prix"])
        except Exception:  # noqa: BLE001  (un historique en panne n'empêche pas les autres marchés)
            continue
        if r:
            lot[c] = r
    return lot


# --- la chance d'un pari pris au hasard -------------------------------------------------------------------
def au_hasard(base: Base, marche: str, stop_pct: float, objectif_r: float, duree: int, instant: int) -> dict | None:
    """Même stop, même objectif, même durée, mais à une heure et dans un sens tirés au sort, sur les 75 derniers jours.
    C'est le point de départ honnête de toute estimation : la plupart des paris finissent à l'échéance, ni au stop ni à
    l'objectif. Les deux sens sont comptés : une tendance récente ne gonfle donc rien. Frais non compris."""
    b = prix.regrouper(prix.bougies(base, marche, instant - 75 * 86400, instant), 3600)
    t = b.index.to_numpy()
    if len(t) < 200 or stop_pct <= 0:
        return None
    o, h, l, c = (b[k].to_numpy() for k in "ohlc")  # noqa: E741
    if duree < 86400:                               # dans la journée : des heures qui se suivent vraiment
        n = max(1, round(duree / 3600))
        departs = np.arange(len(t) - n + 1)
        departs = departs[t[departs + n - 1] - t[departs] == (n - 1) * 3600]
    else:
        suite = np.searchsorted(t, t + duree) - np.arange(len(t))
        n = int(np.median(suite[t + duree <= t[-1]])) if (t + duree <= t[-1]).sum() >= 50 else 0
        departs = np.arange(len(t) - n + 1) if n else np.array([], int)
    if len(departs) < 50:
        return None
    departs = departs[::max(1, len(departs) // 800)]
    fenetre = lambda x: np.lib.stride_tricks.sliding_window_view(x, n)[departs] / o[departs][:, None] - 1  # noqa: E731
    hausse, baisse, fin = fenetre(h), -fenetre(l), c[departs + n - 1] / o[departs] - 1
    premier = lambda x: np.where(x.any(axis=1), x.argmax(axis=1), n)  # noqa: E731
    r, stops, buts = [], [], []
    for pour, contre, reste in ((hausse, baisse, fin), (baisse, hausse, -fin)):
        stop, but = premier(contre >= stop_pct), premier(pour >= stop_pct * objectif_r)
        touche_stop, touche_but = (stop < n) & (stop <= but), but < stop         # les deux dans la même heure : le stop
        r.append(np.where(touche_stop, -1.0, np.where(touche_but, objectif_r, reste / stop_pct)))
        stops.append(touche_stop)
        buts.append(touche_but)
    r = np.concatenate(r)
    gagne = r > 0
    if not 0 < gagne.mean() < 1:
        return None
    return {"gagnant_pct": round(float(gagne.mean() * 100), 1), "objectif_pct": round(float(np.concatenate(buts).mean() * 100), 1),
            "stop_pct": round(float(np.concatenate(stops).mean() * 100), 1), "gain_moyen_r": round(float(r[gagne].mean()), 2),
            "perte_moyenne_r": round(float(-r[~gagne].mean()), 2)}


# --- positions des grands fonds -----------------------------------------------------------------------
def positions_fonds(codes: list[str]) -> dict[str, dict]:
    """Rapport hebdomadaire officiel (CFTC). rang_3_ans : 0 = jamais aussi vendeurs, 100 = jamais aussi acheteurs."""
    lot = {}
    for c in codes:
        if c not in historique.COT:
            continue
        try:
            t, v = historique.fonds(c)
        except Exception:  # noqa: BLE001
            continue
        if len(v) > 60:
            lot[c] = {"net_pct_des_contrats": round(float(v[-1]), 1), "il_y_a_4_semaines": round(float(v[-5]), 1),
                      "rang_3_ans": round(float(historique.rang(v, 156)[-1]))}
    return lot


def noms(codes) -> str:
    return ", ".join(MARCHES[c].nom for c in codes)
