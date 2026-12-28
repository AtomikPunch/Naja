"""Comment l'Essaim apprend, sans se raconter d'histoires.

Trois vitesses, de la plus rapide à la plus lente :
- les DÉFAUTS de méthode se voient tout de suite (scores minuscules, conviction toujours identique, juge qui dit
  toujours oui). Ils se mesurent sans attendre un seul résultat : la coach peut les corriger le soir même ;
- les DUELS comparent deux consignes sur les mêmes marchés au même moment. Le mouvement du marché s'annule dans la
  différence : il faut beaucoup moins de jours que pour comparer une semaine à la suivante ;
- le VERDICT sur l'argent reste celui du protocole : cent paris et quatre-vingt-dix jours. Rien ici ne l'accélère.
"""
from __future__ import annotations

import json

import numpy as np

from . import prix
from .agents import AGENTS, APRES_DEBAT, AVISEURS, CAUSES, JUGES, NOMS, STRATEGES
from .arene import Arene, statistiques
from .base import Base
from .config import MARCHES
from .temps import en_date, maintenant

DUELS_MAX = 4                                        # duels en même temps
DUEL_JOURS_MIN, DUEL_JOURS_MAX, DUEL_PAIRES = 4, 10, 60
RECUL = 10 * 86400                                   # les défauts se cherchent sur les dix derniers jours


# --- défauts de méthode -------------------------------------------------------------------------------
def _depuis_consigne(base: Base, agent: str, instant: int) -> int:
    """Début de la période à examiner : la dernière consigne, ou dix jours. Un défaut corrigé doit être revu à neuf."""
    t = (base.un("SELECT MAX(ts) AS t FROM consignes WHERE agent=?", agent) or {}).get("t") or 0
    return max(t, instant - RECUL)


def _contenus(base: Base, agent: str, depuis: int) -> list:
    return [json.loads(r["contenu"]) for r in base.lire("SELECT contenu FROM rapports WHERE agent=? AND ts>=? ORDER BY id", agent, depuis)]


def defauts(base: Base, agent: str, instant: int | None = None) -> list[str]:
    """Défauts de FORME, mesurés par le code. Aucun ne dépend des gains : les corriger ne peut pas coller au hasard."""
    instant = instant or maintenant()
    depuis, lot = _depuis_consigne(base, agent, instant), []
    if agent in AVISEURS:
        a = base.lire("SELECT score, confiance FROM avis WHERE agent=? AND ts>=?", agent, depuis)
        dits = [x["score"] for x in a if x["score"]]
        if len(dits) >= 30:
            nets = sum(abs(s) >= 20 for s in dits) / len(dits)
            hausse = sum(s > 0 for s in dits) / len(dits)
            if nets < 0.25:
                lot.append(f"scores minuscules : {nets * 100:.0f} % seulement des avis atteignent 20, les autres ne sont pas jugés")
            if sum(18 <= abs(s) <= 26 for s in dits) / len(dits) >= 0.7:
                lot.append("scores presque tous identiques, collés au minimum jugé (20) : ils ne disent pas quelles idées sont les meilleures")
            if max(hausse, 1 - hausse) >= 0.92:
                lot.append(f"toujours le même sens : {max(hausse, 1 - hausse) * 100:.0f} % des avis vont du même côté")
            if np.std([x["confiance"] for x in a]) < 4:
                lot.append("confiance figée : toujours la même valeur, elle ne dit donc rien")
    elif agent in STRATEGES:
        p = [x for r in _contenus(base, agent, depuis) for x in r.get("propositions", [])]
        if len(p) >= 8 and np.std([x["conviction"] for x in p]) < 3:
            lot.append(f"conviction figée autour de {np.mean([x['conviction'] for x in p]):.0f} sur 100, elle ne distingue pas les paris")
        if len(p) >= 8 and np.mean([x["stop_atr"] <= 1.1 for x in p]) >= 0.6:
            lot.append("stops presque toujours au minimum permis : le bruit normal du marché suffit à les toucher")
    elif agent in JUGES:
        v = [x for r in _contenus(base, agent, depuis) for x in r.values()]
        if len(v) >= 10:
            oui = np.mean([bool(x["garder"]) for x in v])
            if oui >= 0.95:
                lot.append(f"dit presque toujours oui ({oui * 100:.0f} %) : son vote ne sert à rien")
            if oui <= 0.05:
                lot.append(f"dit presque toujours non ({100 - oui * 100:.0f} %) : son vote ne sert à rien")
            if np.std([x["proba_succes"] for x in v]) < 3:
                lot.append("chance annoncée figée : toujours la même valeur")
    return lot


# --- mouvements et signaux rapides -----------------------------------------------------------------------
class Mesure:
    """Mouvement d'un marché après un avis, gardé en mémoire : il ne change plus une fois connu."""

    def __init__(self, base: Base):
        self.base, self._garde, self._corrections = base, {}, 0

    def mouvement(self, marche: str, ts: int, atr: float, heures: int, instant: int) -> float | None:
        if len(self.base.corrections) != self._corrections:
            self._garde, self._corrections = {}, len(self.base.corrections)
        cle = (marche, ts, heures)
        if cle not in self._garde:
            premiere = "SELECT MIN(ts) AS t FROM bougies WHERE marche=? AND ts>=? AND ts<=?"
            but = ts + heures * 3600
            a = self.base.un(premiere, marche, ts, ts + 5400)["t"]
            z = self.base.un(premiere, marche, but, min(instant - prix.PAS, but + 4 * 86400))["t"]
            if a is None or z is None:
                return None
            b = prix.bougies(self.base, marche, a, z + 1, repere=ts)
            self._garde[cle] = float(b["o"].iloc[-1] - b["o"].iloc[0])
        return self._garde[cle] / atr

    def signal(self, agent: str, heures: int = 4, instant: int | None = None) -> dict:
        """Les avis d'un agent donnent-ils le bon sens dans les heures qui suivent ? Un avis par marché et par tranche de
        `heures`. Indicatif : sert à la coach, jamais au verdict."""
        instant, vus, lot = instant or maintenant(), set(), []
        for a in self.base.lire("SELECT marche, ts, score, atr FROM avis WHERE agent=? AND ts>=? AND ts<=? AND score!=0 ORDER BY ts",
                                agent, instant - 30 * 86400, instant - heures * 3600 - 1800):
            cle = (a["marche"], a["ts"] // (heures * 3600))
            if cle in vus:
                continue
            m = self.mouvement(a["marche"], a["ts"], a["atr"], heures, instant)
            if m:
                vus.add(cle)
                lot.append((a["score"] / 100 * m, a["score"] * m > 0, str(en_date(a["ts"]).date())))
        s = statistiques([x[0] for x in lot], [x[2] for x in lot])
        return {"avis": len(lot), "jours": len({x[2] for x in lot}), "bon_sens_pct": round(100 * sum(x[1] for x in lot) / len(lot)) if lot else None,
                "t": round(s["t"], 1) if len({x[2] for x in lot}) >= 10 else None}        # sous 10 jours, un t ne veut rien dire


# --- poids et consensus ----------------------------------------------------------------------------------
def poids(fiabilite: dict) -> float:
    """Voix d'un agent dans le consensus : 1 au départ, entre 0,5 et 1,5 selon ses résultats. Cent avis « neutres »
    sont ajoutés d'office, pour qu'une semaine de chance ne suffise pas à prendre le pouvoir."""
    n = fiabilite["nets"]
    justes = (fiabilite["justes"] * n + 50) / (n + 100)
    return round(min(1.5, max(0.5, 1 + 4 * (justes - 0.5))), 2)


def consensus(rapports: dict, voix: dict[str, float], codes) -> dict[str, dict]:
    """Moyenne des avis, pesée par la confiance et la fiabilité. Une spécialiste compte double sur ses marchés, et
    c'est son avis d'après débat qui compte. Un agent qui n'a rien dit ne pèse pas."""
    lot: dict[str, list[tuple[float, float]]] = {c: [] for c in codes}
    for agent in AVISEURS:
        r, double = rapports.get(agent + APRES_DEBAT) or rapports.get(agent), 2.0 if AGENTS[agent].marches else 1.0
        vus = set()
        for a in (r or {}).get("avis", []):
            if a["marche"] in lot and a["marche"] not in vus and a["score"]:
                vus.add(a["marche"])
                lot[a["marche"]].append((a["score"], max(0.05, a["confiance"] / 100) * voix.get(agent, 1.0) * double))
    sortie = {}
    for c, x in lot.items():
        if x:
            somme = sum(p for _, p in x)
            net, brut = sum(s * p for s, p in x), sum(abs(s) * p for s, p in x)
            sortie[c] = {"valeur": round(net / somme, 1), "accord": round(abs(net) / brut, 2), "voix": len(x)}
    return sortie


# --- duels -------------------------------------------------------------------------------------------------
def duels(base: Base, agent: str | None = None) -> list[dict]:
    q = "SELECT * FROM duels WHERE etat='en cours'"
    return base.lire(q + " AND agent=? ORDER BY id", agent) if agent else base.lire(q + " ORDER BY id")


def ouvrir_duel(base: Base, agent: str, texte: str, raison: str) -> int | None:
    """Une nouvelle consigne à l'essai. None s'il y a déjà un duel pour cet agent ou trop de duels en cours."""
    if duels(base, agent) or len(duels(base)) >= DUELS_MAX:
        return None
    return base.ecrire("INSERT INTO duels (agent, ts, texte, raison) VALUES (?,?,?,?)", agent, maintenant(), texte, raison[:400])


def score_duel(mesure: Mesure, d: dict, instant: int) -> dict:
    """Avantage de la nouvelle consigne, marché par marché et conseil par conseil. Se taire vaut zéro : un agent ne gagne
    donc pas en évitant les cas difficiles."""
    paires: dict[tuple, dict] = {}
    for a in mesure.base.lire("SELECT agent, conseil, marche, ts, score, atr FROM avis WHERE agent IN (?,?) AND ts>=? AND ts<=?",
                              d["agent"], f"{d['agent']}~{d['id']}", d["ts"], instant - 86400 - 1800):
        paires.setdefault((a["conseil"], a["marche"]), {})["neuf" if "~" in a["agent"] else "ancien"] = a
    # un conseil où l'un des deux n'a pas répondu ne compte pas
    presents = {cote: {c for (c, _), p in paires.items() if cote in p} for cote in ("neuf", "ancien")}
    communs, vus, x, jours = presents["neuf"] & presents["ancien"], set(), [], []
    for (conseil, marche), p in sorted(paires.items()):
        a = p.get("ancien") or p["neuf"]
        cle = (marche, a["ts"] // 14400)
        if conseil not in communs or cle in vus:
            continue
        m = mesure.mouvement(marche, a["ts"], a["atr"], 24, instant)
        if m is None:
            continue
        vus.add(cle)
        x.append(((p["neuf"]["score"] if "neuf" in p else 0) - (p["ancien"]["score"] if "ancien" in p else 0)) / 100 * m)
        jours.append(str(en_date(a["ts"]).date()))
    s = statistiques(x, jours)
    return {"paires": len(x), "jours": len(set(jours)), "avantage": s["moyenne"], "t": s["t"]}


def juger_duels(base: Base, mesure: Mesure, instant: int | None = None) -> list[tuple[dict, dict, bool]]:
    """Duels qui ont assez duré : (duel, score, gagné ?). Gagner demande un avantage au moins égal au bruit."""
    instant, finis = instant or maintenant(), []
    for d in duels(base):
        s = score_duel(mesure, d, instant)
        if s["jours"] >= DUEL_JOURS_MIN and s["paires"] >= DUEL_PAIRES and abs(s["t"]) >= 1.5:
            finis.append((d, s, s["t"] > 0))
        elif s["jours"] >= DUEL_JOURS_MAX or instant - d["ts"] > 3 * DUEL_JOURS_MAX * 86400:
            finis.append((d, s, s["t"] >= 1.0 and s["paires"] >= DUEL_PAIRES))
    return finis


# --- autopsies et leçons --------------------------------------------------------------------------------------
def a_autopsier(base: Base, arene: Arene) -> list[dict]:
    faits = {x["trade"] for x in base.lire("SELECT trade FROM autopsies")}
    return [t for t in arene.trades("reel") if t["statut"] == "clos" and t["id"] not in faits]


def parcours(base: Base, t: dict) -> dict:
    """Ce que le prix a fait pendant le pari, en R : le meilleur, le pire, et le chemin heure par heure."""
    b = prix.bougies(base, t["marche"], t["entree_ts"], t["sortie_ts"] + prix.PAS, repere=t["ts"])
    r = lambda p: round(float(t["sens"] * (p - t["entree"]) / t["dist_sl"]), 2)  # noqa: E731
    haut, bas = r(b["h"].max()), r(b["l"].min())
    heures = prix.regrouper(b, 3600)["c"]
    pas = max(1, len(heures) // 30)
    return {"meilleur_moment_r": max(haut, bas), "pire_moment_r": min(haut, bas), "chemin_r": [r(x) for x in heures.iloc[::pas]]}


def causes(base: Base) -> dict[str, int]:
    return {CAUSES.get(x["cause"], x["cause"]): x["n"] for x in base.lire(
        "SELECT cause, COUNT(*) AS n FROM autopsies GROUP BY cause ORDER BY n DESC")}


def lecons(base: Base, nombre: int = 10) -> str:
    return "\n".join(f"- {MARCHES[x['marche']].nom}, {CAUSES.get(x['cause'], x['cause'])} : {x['lecon']}" for x in base.lire(
        "SELECT a.cause, a.lecon, t.marche FROM autopsies a JOIN trades t ON t.id=a.trade ORDER BY a.ts DESC LIMIT ?", nombre))


# --- bilan par auteur ---------------------------------------------------------------------------------------
def auteurs(base: Base) -> dict[int, list[str]]:
    return {x["trade"]: json.loads(x["auteurs"]) for x in base.lire("SELECT trade, auteurs FROM details")}


def votes(base: Base) -> dict[int, list[dict]]:
    return {x["trade"]: json.loads(x["votes"]) for x in base.lire("SELECT trade, votes FROM details")}


def par_stratege(base: Base, paires: list[dict]) -> dict[str, list[dict]]:
    qui, lot = auteurs(base), {s: [] for s in STRATEGES}
    for t in paires:
        for a in qui.get(t["id"], []):
            lot.setdefault(a, []).append(t)
    return lot


def note_juge(base: Base, paires: list[dict], juge: str) -> dict:
    """La chance annoncée par un juge, comparée à ce qui est arrivé. Paris pris et refusés ensemble. Brier : 0 = parfait,
    0,25 = quelqu'un qui dit toujours 50 %."""
    v = votes(base)
    lot = [(x["proba_succes"] / 100, t["r"] > 0) for t in paires for x in v.get(t["id"], []) if x["juge"] == juge]
    if not lot:
        return {"paris": 0}
    return {"paris": len(lot), "chance_annoncee_pct": round(100 * float(np.mean([p for p, _ in lot]))),
            "paris_gagnants_pct": round(100 * float(np.mean([o for _, o in lot]))),
            "brier": round(float(np.mean([(p - o) ** 2 for p, o in lot])), 3)}


def par_famille(paires: list[dict]) -> dict[str, dict]:
    lot: dict[str, list[float]] = {}
    for t in paires:
        lot.setdefault(MARCHES[t["marche"]].famille, []).append(t["r"])
    return {k: {"paris": len(v), "gain_moyen_r": round(float(np.mean(v)), 2)} for k, v in lot.items()}


def nom_auteurs(lot: list[str]) -> str:
    return " et ".join(NOMS.get(a, a) for a in lot)
