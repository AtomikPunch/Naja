"""Courtier fictif.

Une position est entièrement décrite par son PLAN (décidé par les agents) et par les bougies qui
suivent. On la recalcule depuis le début à chaque fois : aucun état caché, donc aucun écart possible
entre ce qui est affiché et ce qui s'est passé.

Conventions, toutes choisies contre nous :
- l'ordre part à l'ouverture de la première bougie qui COMMENCE après la décision ;
- on achète au prix vendeur et on vend au prix acheteur (spread), plus un glissement au marché et au stop ;
- si le stop et l'objectif sont touchés dans la même bougie, c'est le stop qui compte ;
- si le marché saute par-dessus le stop, on sort au prix d'ouverture, plus mauvais que le stop.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .config import Marche
from .prix import PAS
from .temps import nuits

DELAI_EXECUTION = 5400      # sans prix pendant 1 h 30, l'ordre est annulé


@dataclass(frozen=True)
class Plan:
    marche: Marche
    sens: int               # +1 achat, -1 vente
    dist_sl: float          # distance du stop, en unités de prix
    objectif_r: float       # objectif, en multiples de cette distance
    cree: int
    expire: int             # sortie forcée à l'ouverture de la première bougie à partir de cet instant
    ferme: int | None = None    # fermeture décidée en route par les agents


@dataclass
class Suivi:
    statut: str             # attente, ouvert, clos, annule
    motif: str = ""         # stop, objectif, temps, agents
    entree_ts: int | None = None
    entree: float | None = None
    sl: float | None = None
    tp: float | None = None
    sortie_ts: int | None = None
    sortie: float | None = None
    r: float = 0.0          # résultat net en R (1 R = le risque accepté), latent si ouvert
    frais_r: float = 0.0    # spread, glissement et financement, déjà compris dans r
    dernier: float | None = None


def couts(m: Marche, prix: float) -> tuple[float, float]:
    """(demi-spread ou frais par côté, glissement) en unités de prix."""
    if m.frais_pct:
        return prix * m.frais_pct, 0.0
    return m.spread / 2, m.spread / 2


def cout_aller_retour_r(m: Marche, prix: float, dist_sl: float) -> float:
    demi, gliss = couts(m, prix)
    return 2 * (demi + gliss) / dist_sl


def simuler(plan: Plan, bougies: pd.DataFrame, instant: int) -> Suivi:
    """bougies : index ts croissant, colonnes o h l c (bougies terminées uniquement)."""
    m, s = plan.marche, plan.sens
    if plan.dist_sl <= 0 or plan.objectif_r <= 0 or s not in (1, -1):
        raise ValueError("plan invalide")
    b = bougies[bougies.index >= plan.cree]
    if b.empty:         # peut-être un simple retard : on n'annule que sur preuve (une bougie trop tardive)
        fin = plan.expire + DELAI_EXECUTION
        return Suivi("annule", "pas de prix", sortie_ts=fin) if instant >= fin else Suivi("attente")
    ts = b.index.to_numpy()
    if ts[0] - plan.cree > DELAI_EXECUTION:
        return Suivi("annule", "pas de prix", sortie_ts=int(ts[0]) + PAS)
    if plan.ferme is not None and ts[0] >= plan.ferme:
        return Suivi("annule", "retiré avant exécution", sortie_ts=int(ts[0]) + PAS)
    if ts[0] >= plan.expire:
        return Suivi("annule", "trop tard", sortie_ts=int(ts[0]) + PAS)

    o, h, l, c = (b[k].to_numpy() for k in "ohlc")
    demi, gliss = couts(m, o[0])
    entree = o[0] + s * (demi + gliss)
    sl = entree - s * plan.dist_sl
    tp = entree + s * plan.objectif_r * plan.dist_sl
    suivi = Suivi("ouvert", entree_ts=int(ts[0]), entree=entree, sl=sl, tp=tp)
    fin = plan.expire if plan.ferme is None else min(plan.expire, plan.ferme)

    for i in range(len(ts)):
        demi, gliss = couts(m, o[i])
        ouverture = o[i] - s * demi                  # prix auquel on pourrait sortir
        pire = (l[i] if s > 0 else h[i]) - s * demi
        mieux = (h[i] if s > 0 else l[i]) - s * demi
        if i > 0 and s * (ouverture - sl) <= 0:      # saut par-dessus le stop
            return _clore(suivi, plan, int(ts[i]), ouverture - s * gliss, "stop", demi + gliss)
        if ts[i] >= fin:
            motif = "agents" if plan.ferme is not None and plan.ferme <= plan.expire else "temps"
            return _clore(suivi, plan, int(ts[i]), ouverture - s * gliss, motif, demi + gliss)
        if s * (pire - sl) <= 0:
            return _clore(suivi, plan, int(ts[i]) + PAS, sl - s * gliss, "stop", demi + gliss)
        if s * (mieux - tp) >= 0:
            return _clore(suivi, plan, int(ts[i]) + PAS, tp, "objectif", demi)

    demi, gliss = couts(m, c[-1])
    _chiffrer(suivi, plan, int(ts[-1]) + PAS, c[-1] - s * demi, demi)
    suivi.dernier = float(c[-1])
    return suivi


def _chiffrer(suivi: Suivi, plan: Plan, quand: int, prix_sortie: float, cout_sortie: float) -> None:
    m, s = plan.marche, plan.sens
    annuel = m.nuit_achat if s > 0 else m.nuit_vente
    nuit_r = annuel / 365 * nuits(suivi.entree_ts, quand) * suivi.entree / plan.dist_sl
    demi, gliss = couts(m, suivi.entree)
    suivi.r = float(s * (prix_sortie - suivi.entree) / plan.dist_sl - nuit_r)
    suivi.frais_r = float((demi + gliss + cout_sortie) / plan.dist_sl + nuit_r)


def _clore(suivi: Suivi, plan: Plan, quand: int, prix_sortie: float, motif: str, cout: float) -> Suivi:
    _chiffrer(suivi, plan, quand, prix_sortie, cout)
    suivi.statut, suivi.motif = "clos", motif
    suivi.sortie_ts, suivi.sortie, suivi.dernier = quand, float(prix_sortie), float(prix_sortie)
    return suivi


def inverse(plan: Plan) -> Plan:
    """Le même pari dans l'autre sens, au même instant : sert à fabriquer le singe."""
    return Plan(plan.marche, -plan.sens, plan.dist_sl, plan.objectif_r, plan.cree, plan.expire, plan.ferme)
