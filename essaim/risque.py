"""Gestion du risque : du code simple, qui a toujours le dernier mot sur les agents.

Aucun agent, coach compris, ne peut modifier ces règles. Elles se changent à la main dans config.toml.
"""
from __future__ import annotations

from .config import MARCHES, Marche
from .courtier import cout_aller_retour_r
from .temps import a_l_heure, debut_jour, est_ouvert, lire_heure

CONVICTION_MIN = 55
MARGE_FIN_JOURNEE = 3600     # pas d'entrée intraday à moins d'une heure de la fermeture
AVANT_ROUGE = 300            # un trade intraday est fermé 5 minutes avant une annonce rouge


def annonces_rouges(m: Marche, evenements: list[dict], debut: int, fin: int) -> list[dict]:
    return [e for e in evenements if e["impact"] == "High" and e["devise"] in m.devises and debut <= e["ts"] <= fin]


def preparer(p: dict, fiche: dict, instant: int, evenements: list[dict], reglages) -> dict:
    """Traduit une proposition d'agent en plan chiffré."""
    m = MARCHES[p["marche"]]
    atr = fiche["atr_h1"] if p["horizon"] == "intraday" else fiche["atr_j1"]
    stop_atr = min(3.0, max(1.0, float(p["stop_atr"])))
    if p["horizon"] == "intraday":
        expire = a_l_heure(instant, lire_heure(reglages.horaires["fin"]))
        rouges = annonces_rouges(m, evenements, instant, expire)
        if rouges:
            expire = min(expire, min(e["ts"] for e in rouges) - AVANT_ROUGE)
    else:
        expire = instant + min(20, max(1, int(p["duree_jours"]))) * 86400
    return {"marche": m.code, "sens": 1 if p["sens"] == "achat" else -1, "horizon": p["horizon"],
            "dist_sl": stop_atr * atr, "objectif_r": min(4.0, max(1.0, float(p["objectif_r"]))),
            "expire": int(expire), "conviction": int(p["conviction"]), "proba": int(p["proba_succes"]),
            "raison": p["raison"], "prix": fiche["prix"]}


def marge_necessaire(m: Marche, risque_eur: float, prix: float, dist_sl: float) -> float:
    return risque_eur * prix / dist_sl / m.levier_max


def examiner(plan: dict, compte: dict, ouverts: list[dict], instant: int, evenements: list[dict],
             reglages) -> str | None:
    """None si le trade est autorisé, sinon la raison du refus, en clair.

    compte : valeur, trades_jour, arret (limite de perte franchie, voir Arene.arret), calendrier_ok.
    ouverts : positions en cours ou en attente (marche, sens, risque_eur, prix, dist_sl)."""
    r, m = reglages.risque, MARCHES[plan["marche"]]
    risque = plan["risque_eur"]
    if compte["arret"]:
        return compte["arret"]
    if not compte["calendrier_ok"]:
        return "calendrier des annonces indisponible : on ne parie pas sans savoir ce qui arrive"
    if compte["trades_jour"] >= r["trades_max_jour"]:
        return "nombre maximal de trades du jour atteint"
    if not est_ouvert(m.code, instant):
        return "marché fermé"
    if plan["conviction"] < CONVICTION_MIN:
        return f"conviction trop faible ({plan['conviction']} sur 100, minimum {CONVICTION_MIN})"
    if len(ouverts) >= r["positions_max"]:
        return "trop de positions ouvertes"
    if any(o["marche"] == m.code for o in ouverts):
        return "une position est déjà ouverte sur ce marché"
    if any(MARCHES[o["marche"]].groupe == m.groupe and o["sens"] == plan["sens"] for o in ouverts):
        return "même pari déjà ouvert sur un marché jumeau"
    if sum(o["risque_eur"] for o in ouverts) + risque > r["risque_ouvert_max"] * compte["valeur"] + 1e-9:
        return "risque total ouvert trop élevé"
    dollar = m.sens_dollar * plan["sens"]
    if dollar and sum(MARCHES[o["marche"]].sens_dollar * o["sens"] == dollar for o in ouverts) >= r["meme_sens_dollar_max"]:
        return "trop de paris dans le même sens sur le dollar"
    cout = cout_aller_retour_r(m, plan["prix"], plan["dist_sl"])
    if cout > r["cout_max_en_r"]:
        return f"frais trop lourds : {cout * 100:.0f} % du risque"
    if annonces_rouges(m, evenements, instant - 300, instant + int(r["minutes_avant_annonce"] * 60)):
        return "annonce rouge imminente ou tout juste publiée"
    if plan["horizon"] == "intraday" and plan["expire"] - instant < MARGE_FIN_JOURNEE:
        return "trop peu de temps avant la fermeture obligatoire"
    marge = marge_necessaire(m, risque, plan["prix"], plan["dist_sl"]) + sum(
        marge_necessaire(MARCHES[o["marche"]], o["risque_eur"], o["prix"], o["dist_sl"]) for o in ouverts)
    if marge > r["marge_max"] * compte["valeur"]:
        return "marge nécessaire trop élevée (le stop est trop serré pour ce capital)"
    return None


def jour_de(instant: int) -> int:
    return debut_jour(instant)
