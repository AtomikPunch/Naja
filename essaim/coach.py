"""Le coach : chaque soir, relit les résultats et améliore les consignes des autres agents.

Ses limites sont dans le code, pas dans sa consigne :
- il ne peut changer QUE le texte de consignes d'un agent, jamais les garde-fous, les frais ni la mesure ;
- il lui faut assez de résultats depuis le dernier changement, sinon il ne ferait que réagir au hasard ;
- deux changements par soir au maximum, tous versionnés, et retour en arrière automatique si ça empire.
"""
from __future__ import annotations

import json
import math

from .agents import LECTEURS, NOMS, REGLES, TXT, _donnees, _liste, _objet, consigne, entete
from .arene import Arene
from .base import Base
from .temps import maintenant

AVIS_MIN, TRADES_MIN, RETOUR_MIN, TRADES_RETOUR = 30, 10, 60, 20
LONGUEUR_MAX = 900
CIBLES = [*LECTEURS, "stratege", "avocat"]

ROLE = """Ton rôle : coach de l'Essaim. Tu relis les résultats et tu améliores les consignes des autres agents.
- Sers-toi uniquement des chiffres reçus. Avec peu de résultats, la conclusion honnête est « trop tôt pour savoir ».
- Cherche des erreurs de MÉTHODE répétées (mauvais horizon, confiance trop haute, nouvelles déjà connues), jamais une
  règle qui colle juste aux derniers trades.
- changements : 0, 1 ou 2, seulement pour les agents marqués « modifiable ». nouvelle_consigne remplace l'ancienne en
  entier (900 caractères au plus) et doit garder ce qui marchait.
- Tu ne peux toucher ni aux garde-fous, ni aux frais, ni à la mesure. Si tu penses qu'il faut changer le code, mets-le
  dans idees_code : un humain décidera.
- reponses_idees : réponds simplement aux idées de l'utilisateur, en disant si les chiffres les soutiennent."""

SCHEMA = _objet(
    bilan=TXT, ce_qui_marche=TXT, ce_qui_ne_marche_pas=TXT,
    changements=_liste(_objet(agent={"type": "string", "enum": CIBLES}, nouvelle_consigne=TXT, raison=TXT,
                              effet_attendu=TXT), 2),
    idees_code=_liste(TXT, 3),
    reponses_idees=_liste(_objet(numero={"type": "integer"}, reponse=TXT), 10))


def preuves(base: Base, arene: Arene, agent: str) -> tuple[int, int]:
    """(résultats obtenus depuis la dernière version de consigne, nombre exigé)."""
    version, _ = consigne(base, agent)
    if agent in LECTEURS:
        return arene.fiabilite(agent, version)["avis"], AVIS_MIN
    depuis = (base.un("SELECT MAX(ts) AS t FROM consignes WHERE agent=?", agent) or {}).get("t") or 0
    lot = [t for t in arene.paires("reel") if t["ts"] >= depuis]
    if agent == "avocat":
        lot += [t for t in arene.refus_juges() if t["ts"] >= depuis and (t["refus"] or "").startswith("avocat")]
    return len(lot), TRADES_MIN


def ecrire_consigne(base: Base, agent: str, texte: str, raison: str, auteur: str) -> int:
    version = consigne(base, agent)[0] + 1
    base.ecrire("INSERT INTO consignes (agent, version, ts, texte, raison, auteur) VALUES (?,?,?,?,?,?)", agent,
                version, maintenant(), texte[:LONGUEUR_MAX], raison[:400], auteur)
    return version


def appliquer(base: Base, arene: Arene, changements: list[dict]) -> list[dict]:
    """Applique ce qui est permis, garde une trace de ce qui est refusé."""
    trace, vus = [], set()
    for c in changements[:2]:
        agent = c["agent"]
        if agent not in CIBLES or agent in vus or not c["nouvelle_consigne"].strip():
            continue
        vus.add(agent)
        n, mini = preuves(base, arene, agent)
        if n < mini:
            trace.append({**c, "applique": False, "motif": f"trop peu de résultats : {n} sur {mini}"})
            continue
        v = ecrire_consigne(base, agent, c["nouvelle_consigne"].strip(), c["raison"], "coach")
        trace.append({**c, "applique": True, "motif": f"version {v}"})
    return trace


def retours_arriere(base: Base, arene: Arene) -> list[str]:
    """Si la dernière consigne d'un lecteur ou de la stratège fait nettement moins bien que la précédente, on la
    retire. Pour l'avocate, il n'y a pas de mesure assez directe : c'est la revue du soir qui juge."""
    faits = []
    for agent in (*LECTEURS, "stratege"):
        v = consigne(base, agent)[0]
        if v < 1:
            continue
        if agent == "stratege":
            p = arene.paires("reel")
            a, b = (arene.juger([t for t in p if t["version"] == n])[1] for n in (v, v - 1))
            if min(a["n"], b["n"]) < TRADES_RETOUR:
                continue
        else:
            neuf, vieux = arene.fiabilite(agent, v), arene.fiabilite(agent, v - 1)
            if neuf["avis"] < RETOUR_MIN or vieux["avis"] < AVIS_MIN:
                continue
            a, b = neuf["jours"], vieux["jours"]
        erreur = math.hypot(a["erreur"], b["erreur"])
        if erreur > 0 and (a["moyenne"] - b["moyenne"]) / erreur < -1:
            ancien = base.un("SELECT texte FROM consignes WHERE agent=? AND version=?", agent, v - 1)
            ecrire_consigne(base, agent, ancien["texte"] if ancien else "",
                            f"retour automatique : la version {v} faisait moins bien que la {v - 1}", "code")
            faits.append(f"{NOMS[agent]} : retour à la version {v - 1}")
    return faits


def dossier(base: Base, arene: Arene) -> str:
    """Ce que le coach lit : des résultats structurés, jamais les textes bruts d'internet."""
    lignes = []
    for a in CIBLES:
        v, texte = consigne(base, a)
        n, mini = preuves(base, arene, a)
        etat = "modifiable" if n >= mini else f"PAS modifiable ce soir ({n} résultats sur {mini})"
        detail = ""
        if a in LECTEURS:
            f = arene.fiabilite(a)
            detail = (f" {arene.fiabilite_texte(a)}. Gain moyen par jour si on suivait ses avis : "
                      f"{f['jours']['moyenne']:+.3f} ATR (t = {f['jours']['t']:.1f}, {f['jours']['n']} jours).")
        lignes.append(f"- {a} ({NOMS[a]}), version {v}, {etat}.{detail}\n  Consigne actuelle : {texte or '(aucune)'}")
    v = arene.verdict()
    garde = ("id", "marche", "horizon", "motif", "r", "ecart", "frais_r", "conviction", "proba", "raison", "objection")
    fmt = lambda t: json.dumps({k: (round(t[k], 2) if isinstance(t[k], float) else t[k]) for k in garde}  # noqa: E731
                               | {"sens": "achat" if t["sens"] > 0 else "vente", "refus": t["refus"]}, ensure_ascii=False)
    return "\n\n".join([
        entete(maintenant()),
        _donnees("agents", "\n".join(lignes)),
        _donnees("résultats du labo", json.dumps({k: v[k] for k in (
            "n", "gain", "talent", "taux_gagnants", "frais_r", "proba_annoncee", "objectifs_atteints")}, ensure_ascii=False)
            + "\n« talent » est l'écart avec un singe qui tire le sens à pile ou face. Les filtres (résultat moyen, en R, "
              "des trades refusés : négatif veut dire refus justifié) : " + json.dumps(arene.filtres(), ensure_ascii=False)),
        _donnees("30 derniers trades terminés", "\n".join(fmt(t) for t in arene.paires("reel")[-30:])),
        _donnees("20 derniers trades refusés, terminés", "\n".join(fmt(t) for t in arene.paires("fantome")[-20:])),
        _donnees("idées de l'utilisateur sans réponse", "\n".join(
            f"numéro {i['id']} : {i['texte']}" for i in base.lire(
                "SELECT id, texte FROM idees WHERE auteur='toi' AND reponse IS NULL ORDER BY id LIMIT 10"))),
        "Fais ta revue du soir."])


def revue(claude, arene: Arene) -> dict:
    base = claude.base
    base.etat_agent("coach", "travaille")
    try:
        retours = retours_arriere(base, arene)
        r = claude.demander("coach", f"{REGLES}\n\n{ROLE}", dossier(base, arene), SCHEMA, 600)
        r["changements"] = appliquer(base, arene, r["changements"])
        r["retours"] = retours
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
