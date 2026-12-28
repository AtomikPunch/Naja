"""La coach : relit les résultats deux fois par jour et améliore les consignes des autres agents.

Ses limites sont dans le code, pas dans sa consigne :
- elle ne peut changer QUE le texte de consignes d'un agent, jamais les garde-fous, les frais ni la mesure ;
- un défaut de MÉTHODE mesuré par le code se corrige tout de suite, sans attendre de résultats ;
- pour une autre idée sur un agent qui donne des avis, la nouvelle consigne passe d'abord un DUEL contre l'ancienne ;
- pour une stratège, un juge ou l'avocate, il faut assez de paris terminés depuis le dernier changement ;
- tout est versionné, avec retour en arrière automatique si ça empire.
"""
from __future__ import annotations

import json
import math

from . import apprentissage as A
from .agents import (AVISEURS, JUGES, NOMS, REGLES, STRATEGES, TXT, _choix, _donnees, _liste, _objet, consigne, entete, nettoyer)
from .arene import Arene
from .base import Base
from .temps import maintenant

AVIS_MIN, TRADES_MIN, RETOUR_MIN, TRADES_RETOUR = 30, 10, 60, 20
LONGUEUR_MAX, CHANGEMENTS_MAX, CAHIER_MAX = 900, 4, 1500
CIBLES = [*AVISEURS, *STRATEGES, "avocat", *JUGES]

ROLE = f"""Ton rôle : coach de l'Essaim. Tu relis les résultats et tu améliores les consignes des autres agents.
- Sers-toi uniquement des chiffres reçus. Sur les GAINS, avec peu de résultats, la conclusion honnête est « trop tôt pour
  savoir ». Mais ce n'est pas une raison pour ne rien faire : la méthode, elle, se voit tout de suite.
- « défaut mesuré » : le code a constaté un défaut de méthode chez cet agent. Corrige-le maintenant, c'est ton travail
  principal. Ta nouvelle consigne est appliquée aussitôt.
- « duel possible » : propose une meilleure façon de travailler. Ta version sera testée en parallèle de l'actuelle, sur les
  mêmes marchés au même moment, pendant 4 à 10 jours. La meilleure gagne. Tu n'as rien à perdre à essayer : propose-en
  souvent, avec UNE idée claire par duel (pas une liste de bonnes intentions).
- « modifiable » : assez de paris terminés pour changer sa consigne directement.
- « attend » : ne propose rien pour cet agent.
- changements : 0 à {CHANGEMENTS_MAX}. nouvelle_consigne remplace l'ancienne en entier ({LONGUEUR_MAX} caractères au plus) et
  garde ce qui marchait. Cherche des erreurs de MÉTHODE répétées, jamais une règle qui colle juste aux derniers paris.
- cahier : le cahier de leçons que lisent les stratèges et les juges avant chaque décision ({CAHIER_MAX} caractères au plus). Tu le
  réécris en entier à chaque fois : 3 à 8 leçons courtes tirées des autopsies et des objections, avec le nombre de cas entre
  parenthèses. Une leçon vue une seule fois est une piste, dis-le. Enlève celles qui ne tiennent plus.
- Tu ne peux toucher ni aux garde-fous, ni aux frais, ni à la mesure. Si tu penses qu'il faut changer le code, mets-le
  dans idees_code : un humain décidera. Ne répète pas une idée déjà donnée.
- reponses_idees : réponds simplement aux idées de l'utilisateur, en disant si les chiffres les soutiennent."""

SCHEMA = _objet(
    bilan=TXT, ce_qui_marche=TXT, ce_qui_ne_marche_pas=TXT, cahier=TXT,
    changements=_liste(_objet(agent=_choix(CIBLES), nouvelle_consigne=TXT, raison=TXT, effet_attendu=TXT), CHANGEMENTS_MAX),
    idees_code=_liste(TXT, 3),
    reponses_idees=_liste(_objet(numero={"type": "integer"}, reponse=TXT), 10))


def preuves(base: Base, arene: Arene, agent: str) -> tuple[int, int]:
    """(résultats obtenus depuis la dernière version de consigne, nombre exigé)."""
    version, _ = consigne(base, agent)
    if agent in AVISEURS:
        return arene.fiabilite(agent, version)["avis"], AVIS_MIN
    depuis = (base.un("SELECT MAX(ts) AS t FROM consignes WHERE agent=?", agent) or {}).get("t") or 0
    lot = [t for t in arene.paires("reel") if t["ts"] >= depuis]
    if agent in STRATEGES:
        lot = [t for t in lot if agent in A.auteurs(base).get(t["id"], [])]
    else:
        lot += [t for t in arene.refus_juges() if t["ts"] >= depuis and (t["refus"] or "").startswith("jury")]
    return len(lot), TRADES_MIN


def statut(base: Base, arene: Arene, agent: str) -> tuple[str, str]:
    """(ce que la coach peut faire avec cet agent, explication)."""
    d = A.defauts(base, agent)
    if d:
        return "defaut", "défaut mesuré : " + " ; ".join(d)
    if agent in AVISEURS:
        if A.duels(base, agent):
            return "attend", "attend (un duel est en cours)"
        if len(A.duels(base)) >= A.DUELS_MAX:
            return "attend", f"attend ({A.DUELS_MAX} duels en cours, c'est le maximum)"
        return "duel", "duel possible"
    n, mini = preuves(base, arene, agent)
    return ("modifiable", "modifiable") if n >= mini else ("attend", f"attend ({n} paris terminés sur {mini})")


def ecrire_consigne(base: Base, agent: str, texte: str, raison: str, auteur: str) -> int:
    version = consigne(base, agent)[0] + 1
    base.ecrire("INSERT INTO consignes (agent, version, ts, texte, raison, auteur) VALUES (?,?,?,?,?,?)", agent,
                version, maintenant(), texte[:LONGUEUR_MAX], raison[:400], auteur)
    return version


def abandonner_duel(base: Base, agent: str, motif: str) -> None:
    """La consigne officielle change : le duel en cours comparait avec l'ancienne, il n'a plus de sens."""
    base.ecrire("UPDATE duels SET etat='abandonné', fin=?, bilan=? WHERE agent=? AND etat='en cours'", maintenant(), motif, agent)


def appliquer(base: Base, arene: Arene, changements: list[dict]) -> list[dict]:
    """Applique ce qui est permis, garde une trace de ce qui est refusé."""
    trace, vus = [], set()
    for c in changements[:CHANGEMENTS_MAX]:
        agent, texte = c["agent"], c["nouvelle_consigne"].strip()
        if agent not in CIBLES or agent in vus or not texte:
            continue
        vus.add(agent)
        droit, pourquoi = statut(base, arene, agent)
        if droit == "duel":
            n = A.ouvrir_duel(base, agent, texte[:LONGUEUR_MAX], c["raison"])
            trace.append({**c, "applique": n is not None, "motif": f"duel {n} lancé contre la consigne actuelle" if n else "trop de duels"})
        elif droit == "attend":
            trace.append({**c, "applique": False, "motif": pourquoi})
        else:
            abandonner_duel(base, agent, "la consigne officielle a changé")
            v = ecrire_consigne(base, agent, texte, c["raison"], "coach")
            trace.append({**c, "applique": True, "motif": f"version {v}, " + ("défaut de méthode corrigé" if droit == "defaut" else "après assez de paris")})
    return trace


def conclure_duels(base: Base, mesure: A.Mesure) -> list[str]:
    """Le code, pas la coach, désigne le gagnant d'un duel."""
    faits = []
    for d, s, gagne in A.juger_duels(base, mesure):
        bilan = f"{s['paires']} comparaisons sur {s['jours']} jours, avantage {s['avantage']:+.3f} ATR (t = {s['t']:.1f})"
        base.ecrire("UPDATE duels SET etat=?, fin=?, bilan=? WHERE id=?", "gagné" if gagne else "perdu", maintenant(), bilan, d["id"])
        if gagne:
            v = ecrire_consigne(base, d["agent"], d["texte"], f"duel {d['id']} gagné : {bilan}", "duel")
            faits.append(f"{NOMS[d['agent']]} : la nouvelle consigne gagne son duel, version {v} ({bilan})")
        else:
            faits.append(f"{NOMS[d['agent']]} : la nouvelle consigne ne fait pas mieux, abandonnée ({bilan})")
    return faits


def retours_arriere(base: Base, arene: Arene) -> list[str]:
    """Si la dernière consigne d'un agent fait nettement moins bien que la précédente, on la retire. Pour l'avocate et
    les juges, il n'y a pas de mesure assez directe : c'est la revue qui juge."""
    faits = []
    for agent in (*AVISEURS, *STRATEGES):
        v = consigne(base, agent)[0]
        if v < 1:
            continue
        if agent in STRATEGES:
            p = A.par_stratege(base, arene.paires("reel"))[agent]
            dates = {x["version"]: x["ts"] for x in base.lire("SELECT version, ts FROM consignes WHERE agent=?", agent)} | {0: 0}
            neuf, vieux = [t for t in p if t["ts"] >= dates[v]], [t for t in p if dates.get(v - 1, 0) <= t["ts"] < dates[v]]
            a, b = arene.juger(neuf)[1], arene.juger(vieux)[1]
            if min(a["n"], b["n"]) < TRADES_RETOUR:
                continue
        else:
            neuf, vieux = arene.fiabilite(agent, v), arene.fiabilite(agent, v - 1)
            if neuf["avis"] < RETOUR_MIN or vieux["avis"] < AVIS_MIN:
                continue
            a, b = neuf["jours"], vieux["jours"]
        erreur = math.hypot(a["erreur"], b["erreur"])
        if erreur > 0 and (a["moyenne"] - b["moyenne"]) / erreur < -1.5:
            ancien = base.un("SELECT texte FROM consignes WHERE agent=? AND version=?", agent, v - 1)
            abandonner_duel(base, agent, "retour à la consigne d'avant")
            ecrire_consigne(base, agent, ancien["texte"] if ancien else "",
                            f"retour automatique : la version {v} faisait moins bien que la {v - 1}", "code")
            faits.append(f"{NOMS[agent]} : retour à la version {v - 1}")
    return faits


def cahier(base: Base) -> str:
    return (base.meta("cahier") or {}).get("texte", "")


def dossier(base: Base, arene: Arene, mesure: A.Mesure) -> str:
    """Ce que la coach lit : des résultats structurés, jamais les textes bruts d'internet."""
    lignes, reels, refuses = [], arene.paires("reel"), arene.paires("fantome")
    styles = A.par_stratege(base, reels)
    for a in CIBLES:
        v, texte = consigne(base, a)
        detail = ""
        if a in AVISEURS:
            rapide = mesure.signal(a)
            detail = f" {arene.fiabilite_texte(a)}. Sens à 4 h (indicatif) : {json.dumps(rapide, ensure_ascii=False)}."
        elif a in STRATEGES:
            g = [t["r"] for t in styles.get(a, [])]
            detail = f" {len(g)} paris terminés" + (f", {sum(g) / len(g):+.2f} R en moyenne." if g else ".")
        elif a in JUGES:
            detail = f" {json.dumps(A.note_juge(base, reels + refuses, a), ensure_ascii=False)}"
        lignes.append(f"- {a} ({NOMS[a]}), version {v}, {statut(base, arene, a)[1]}.{detail}\n  Consigne actuelle : {texte or '(aucune)'}")
    v, qui = arene.verdict(), A.auteurs(base)
    garde = ("id", "marche", "horizon", "motif", "r", "ecart", "frais_r", "conviction", "proba", "raison", "objection")
    fmt = lambda t: json.dumps({k: (round(t[k], 2) if isinstance(t[k], float) else t[k]) for k in garde}  # noqa: E731
                               | {"sens": "achat" if t["sens"] > 0 else "vente", "refus": t["refus"], "style": qui.get(t["id"], [])},
                               ensure_ascii=False)
    jury = A.statistiques([x["r"] for x in arene.refus_juges() if (x["refus"] or "").startswith("jury")])
    en_cours = [f"- duel {d['id']}, {d['agent']} : {d['raison']} {json.dumps(A.score_duel(mesure, d, maintenant()), ensure_ascii=False)}"
                for d in A.duels(base)]
    finis = [f"- duel {d['id']}, {d['agent']}, {d['etat']} : {d['raison']} {d['bilan']}" for d in base.lire(
        "SELECT * FROM duels WHERE etat!='en cours' ORDER BY id DESC LIMIT 8")]
    return "\n\n".join([
        entete(maintenant()),
        _donnees("agents", "\n".join(lignes)),
        _donnees("duels en cours et derniers duels finis", "\n".join(en_cours + finis)),
        _donnees("résultats des agents", json.dumps({k: v[k] for k in (
            "n", "gain", "talent", "taux_gagnants", "frais_r", "proba_annoncee", "objectifs_atteints")}, ensure_ascii=False)
            + "\n« talent » est l'écart avec un singe qui tire le sens à pile ou face. Par famille de marchés : "
            + json.dumps(A.par_famille(reels), ensure_ascii=False)
            + "\nParis refusés par le jury, résultat moyen en R (négatif = refus justifié) : " + json.dumps(jury, ensure_ascii=False)),
        _donnees("causes trouvées par la légiste", json.dumps(A.causes(base), ensure_ascii=False)),
        _donnees("ses dernières leçons", A.lecons(base, 25)),
        _donnees("cahier de leçons actuel", cahier(base)),
        _donnees("30 derniers paris terminés", "\n".join(fmt(t) for t in reels[-30:])),
        _donnees("20 derniers paris refusés, terminés", "\n".join(fmt(t) for t in refuses[-20:])),
        _donnees("tes idées de code déjà notées", "\n".join(f"- {i['texte']}" for i in base.lire(
            "SELECT texte FROM idees WHERE auteur='coach' ORDER BY id DESC LIMIT 15"))),
        _donnees("idées de l'utilisateur sans réponse", "\n".join(
            f"numéro {i['id']} : {i['texte']}" for i in base.lire(
                "SELECT id, texte FROM idees WHERE auteur='toi' AND reponse IS NULL ORDER BY id LIMIT 10"))),
        "Fais ta revue."])


def revue(claude, arene: Arene, mesure: A.Mesure | None = None) -> dict:
    base, mesure = claude.base, mesure or A.Mesure(claude.base)
    base.etat_agent("coach", "travaille")
    try:
        retours = conclure_duels(base, mesure) + retours_arriere(base, arene)
        r = nettoyer(SCHEMA, claude.demander("coach", f"{REGLES}\n\n{ROLE}", dossier(base, arene, mesure), SCHEMA, 600, 2))
        r["changements"] = appliquer(base, arene, r["changements"])
        r["retours"] = retours
        base.fixer_meta("cahier", {"ts": maintenant(), "texte": r["cahier"].strip()[:CAHIER_MAX]})
        base.ecrire("INSERT INTO revues (ts, contenu) VALUES (?,?)", maintenant(), json.dumps(r, ensure_ascii=False))
        for x in r["idees_code"]:
            base.ecrire("INSERT INTO idees (ts, auteur, texte) VALUES (?,?,?)", maintenant(), "coach", x[:600])
        for x in r["reponses_idees"]:
            base.ecrire("UPDATE idees SET reponse=? WHERE id=? AND auteur='toi' AND reponse IS NULL", x["reponse"][:800],
                        x["numero"])
        base.etat_agent("coach", "repos", r["bilan"])
        return r
    except Exception:
        base.etat_agent("coach", "en panne")
        raise
