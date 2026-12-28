"""Gestion du risque : du code simple, qui a toujours le dernier mot sur les agents.

Aucun agent, coach compris, ne peut modifier ces règles. Elles se changent à la main dans config.toml.
"""
from __future__ import annotations

from .config import MARCHES, Marche
from .courtier import cout_aller_retour_r
from .temps import a_l_heure, est_ouvert, fin_de_seance, lire_heure, nuits

CONVICTION_MIN = 55
MARGE_FIN_JOURNEE = 3600     # pas d'entrée intraday à moins d'une heure de la fermeture
AVANT_ROUGE = 300            # un trade intraday est fermé 5 minutes avant une annonce rouge
AVANT_CLOTURE = 600          # et 10 minutes avant la fermeture d'une bourse qui n'ouvre que le jour
DEFICIT_PERMIS = 0.05        # gain attendu jusqu'à -0,05 R accepté : en argent fictif, un pari pris apprend plus qu'un pari refusé
JUMEAUX = 0.75               # deux marchés plus corrélés que ça comptent comme le même pari


def annonces_rouges(m: Marche, evenements: list[dict], debut: int, fin: int) -> list[dict]:
    return [e for e in evenements if e["impact"] == "High" and e["devise"] in m.devises and debut <= e["ts"] <= fin]


def preparer(p: dict, fiche: dict, instant: int, evenements: list[dict], reglages) -> dict:
    """Traduit une proposition d'agent en plan chiffré."""
    m = MARCHES[p["marche"]]
    atr = fiche["atr_h1"] if p["horizon"] == "intraday" else fiche["atr_j1"]
    stop_atr = min(3.0, max(1.0, float(p["stop_atr"])))
    if p["horizon"] == "intraday":
        expire = a_l_heure(instant, lire_heure(reglages.horaires["fin"]))
        cloture = fin_de_seance(m.code, instant)
        if cloture:
            expire = min(expire, cloture - AVANT_CLOTURE)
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


def interdit(m: Marche, sens: int, compte: dict, ouverts: list[dict], instant: int, evenements: list[dict], reglages,
             correlations=None) -> str | None:
    """Ce qui bloque un pari avant même de regarder ses détails. Sert aussi à prévenir les stratèges à l'avance : un pari
    impossible n'est plus proposé à chaque conseil. correlations : tableau carré, marché par marché."""
    r = reglages.risque
    if compte["arret"]:
        return compte["arret"]
    if not compte["calendrier_ok"]:
        return "calendrier des annonces indisponible : on ne parie pas sans savoir ce qui arrive"
    if compte["trades_jour"] >= r["trades_max_jour"]:
        return "nombre maximal de trades du jour atteint"
    if not est_ouvert(m.code, instant):
        return "marché fermé"
    if len(ouverts) >= r["positions_max"]:
        return "trop de positions ouvertes"
    if any(o["marche"] == m.code for o in ouverts):
        return "une position est déjà ouverte sur ce marché"
    if any(MARCHES[o["marche"]].groupe == m.groupe and o["sens"] == sens for o in ouverts):
        return "même pari déjà ouvert sur un marché jumeau"
    dollar = m.sens_dollar * sens
    if dollar and sum(MARCHES[o["marche"]].sens_dollar * o["sens"] == dollar for o in ouverts) >= r["meme_sens_dollar_max"]:
        return "trop de paris dans le même sens sur le dollar"
    if correlations is not None and m.code in correlations.index:
        for o in ouverts:
            c = float(correlations.at[m.code, o["marche"]]) if o["marche"] in correlations.columns else 0.0
            if c * sens * o["sens"] > JUMEAUX:
                return f"même pari déjà ouvert : {MARCHES[o['marche']].nom} bouge comme ce marché (corrélation {c:+.2f})"
    if annonces_rouges(m, evenements, instant - 300, instant + int(r["minutes_avant_annonce"] * 60)):
        return "annonce rouge imminente ou tout juste publiée"
    return None


def examiner(plan: dict, compte: dict, ouverts: list[dict], instant: int, evenements: list[dict],
             reglages, correlations=None) -> str | None:
    """None si le trade est autorisé, sinon la raison du refus, en clair.

    compte : valeur, trades_jour, arret (limite de perte franchie, voir Arene.arret), calendrier_ok.
    ouverts : positions en cours ou en attente (marche, sens, risque_eur, prix, dist_sl)."""
    r, m, risque = reglages.risque, MARCHES[plan["marche"]], plan["risque_eur"]
    motif = interdit(m, plan["sens"], compte, ouverts, instant, evenements, reglages, correlations)
    if motif:
        return motif
    if plan["conviction"] < CONVICTION_MIN:
        return f"conviction trop faible ({plan['conviction']} sur 100, minimum {CONVICTION_MIN})"
    if sum(o["risque_eur"] for o in ouverts) + risque > r["risque_ouvert_max"] * compte["valeur"] + 1e-9:
        return "risque total ouvert trop élevé"
    cout = cout_aller_retour_r(m, plan["prix"], plan["dist_sl"])
    if cout > r["cout_max_en_r"]:
        return f"frais trop lourds : {cout * 100:.0f} % du risque"
    if plan["horizon"] == "intraday" and plan["expire"] - instant < MARGE_FIN_JOURNEE:
        return "trop peu de temps avant la fermeture obligatoire"
    marge = marge_necessaire(m, risque, plan["prix"], plan["dist_sl"]) + sum(
        marge_necessaire(MARCHES[o["marche"]], o["risque_eur"], o["prix"], o["dist_sl"]) for o in ouverts)
    if marge > r["marge_max"] * compte["valeur"]:
        return "marge nécessaire trop élevée (le stop est trop serré pour ce capital)"
    return None


def cout_complet_r(m: Marche, plan: dict, instant: int) -> float:
    """Frais d'un aller-retour plus le financement des nuits jusqu'à l'échéance, en R. Le pari peut finir plus tôt : c'est
    donc un maximum, du côté prudent."""
    taux = m.nuit_achat if plan["sens"] > 0 else m.nuit_vente
    return cout_aller_retour_r(m, plan["prix"], plan["dist_sl"]) + taux / 365 * nuits(instant, plan["expire"]) * plan["prix"] / plan["dist_sl"]


def esperance(proba: float, hasard: dict, cout_r: float) -> float:
    """Gain moyen attendu en R si la chance annoncée (0 à 100) de finir gagnant est juste. `hasard` donne ce que
    rapportent en moyenne un pari gagnant et un pari perdant de cette forme (voir analyses.au_hasard)."""
    p = proba / 100
    return p * hasard["gain_moyen_r"] - (1 - p) * hasard["perte_moyenne_r"] - cout_r


def jury(votes: list[dict], hasard: dict, cout_r: float) -> tuple[str | None, int, float]:
    """(refus ou None, chance médiane, espérance). Il faut deux juges au moins, deux voix pour, et un gain attendu
    qui ne soit pas nettement négatif. Les frais, eux, sont comptés en entier dans le verdict."""
    if len(votes) < 2:
        return "jury : moins de deux juges ont répondu", 0, 0.0
    chances = sorted(v["proba_succes"] for v in votes)
    n = len(chances)
    proba = chances[n // 2] if n % 2 else (chances[n // 2 - 1] + chances[n // 2]) / 2
    gain, pour = esperance(proba, hasard, cout_r), sum(bool(v["garder"]) for v in votes)
    if pour < 2:
        contre = next((v["motif"] for v in votes if not v["garder"]), "")
        return f"jury : {pour} voix pour sur {n}. {contre}"[:400], round(proba), gain
    if gain < -DEFICIT_PERMIS:
        return f"jury : gain attendu trop faible ({gain:+.2f} R avec {proba:.0f} % de chances, {hasard['gagnant_pct']:.0f} % au hasard)", round(proba), gain
    return None, round(proba), gain
