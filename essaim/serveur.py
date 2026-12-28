"""Tableau de bord local : http://127.0.0.1:8777. Lecture seule, sauf la boîte à idées et le laboratoire (/labo).

Écoute uniquement sur ta machine. L'en-tête Host est vérifié pour qu'un site web ouvert dans ton
navigateur ne puisse pas interroger l'Essaim en se faisant passer pour une page locale.
"""
from __future__ import annotations

import json
import math
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import agents, apprentissage, prix
from .arene import Arene, statistiques
from .base import Base
from .claude import Claude
from .config import MARCHES, RACINE, Reglages
from .orchestre import ralenti
from .temps import debut_jour, en_date, est_ouvert, maintenant

WEB = Path(__file__).resolve().parent / "web"
PAGES = {"/": "tableau.html", "/jeu": "jeu.html", "/labo": "labo.html"}
NOMS_COMPTES = {"essaim": "L'Essaim (agents Claude)", "singe": "Le Singe (pile ou face)", "socle": "Le Socle (long terme)",
                "paresseux": "Le Paresseux (S&P 500, sans rien faire)"}


PERIODES = {"1": 900, "5": 3600, "20": 14400}       # jours affichés : durée d'une bougie
SOURCES = ("news", "social", "calendrier", "barometres", "paris_publics", "positions", "resultats")


class Garde:
    """Garde un calcul lourd un moment : la page se rafraîchit toutes les quelques secondes, ces chiffres-là non."""

    def __init__(self):
        self._lot: dict[str, tuple[float, object, object]] = {}

    def __call__(self, cle: str, secondes: float, f, version=None):
        """Refait le calcul quand il est trop vieux, ou dès que `version` change (un nouveau conseil, par exemple)."""
        fait, vue, x = self._lot.get(cle, (-1e12, None, None))
        if time.monotonic() - fait >= secondes or vue != version:
            x = f()
            self._lot[cle] = (time.monotonic(), version, x)
        return x


def cotes(base: Base, instant: int) -> list[dict]:
    """Dernier prix de chaque marché et variation sur 24 heures."""
    lot = []
    for c, m in MARCHES.items():
        b = prix.bougies(base, c, instant - 4 * 86400)
        if len(b):
            avant = b["c"][b.index <= b.index[-1] - 86400]
            ref = float(avant.iloc[-1] if len(avant) else b["o"].iloc[0])
            lot.append({"code": c, "nom": m.nom, "famille": m.famille, "decimales": m.decimales, "prix": float(b["c"].iloc[-1]),
                        "ts": int(b.index[-1]) + prix.PAS, "var": (float(b["c"].iloc[-1]) / ref - 1) * 100,
                        "ouvert": est_ouvert(c, instant)})
    return lot


def graphique(base: Base, code: str, periode: str) -> dict:
    b = prix.regrouper(prix.bougies(base, code, maintenant() - int(periode) * 86400), PERIODES[periode])
    return {"marche": code, "periode": periode, "pas": PERIODES[periode],
            "bougies": [[int(t), *(round(float(x), 6) for x in r)] for t, r in zip(b.index, b.to_numpy())]}


CHAMPS = ("id", "conseil", "ts", "marche", "sens", "horizon", "statut", "motif", "entree", "sl", "tp", "sortie", "sortie_ts", "entree_ts",
          "dernier", "r", "eur", "frais_r", "risque_eur", "expire", "conviction", "proba", "raison", "objection", "refus", "ferme_raison")


def paris(base: Base, arene: Arene, genre: str, instant: int, nombre: int = 60) -> list[dict]:
    """Derniers paris, le plus récent d'abord, avec leurs auteurs, les votes des juges et l'autopsie."""
    rolls = base.lire("SELECT marche, ts, facteur FROM contrats")
    details = {d["trade"]: d for d in base.lire("SELECT * FROM details")}
    autopsies = {a["trade"]: a for a in base.lire("SELECT trade, cause, lecon, recit FROM autopsies")}
    # niveaux convertis dans le contrat actuel, pour les poser sur le graphique
    conv = lambda t: math.prod(x["facteur"] for x in rolls if x["marche"] == t["marche"] and t["ts"] < x["ts"] <= instant)  # noqa: E731
    lot = []
    for t in arene.trades(genre, instant)[-nombre:][::-1]:
        d, a, m = details.get(t["id"]), autopsies.get(t["id"]), MARCHES[t["marche"]]
        lot.append({k: t[k] for k in CHAMPS} | {
            "conv": conv(t), "nom": m.nom, "decimales": m.decimales,
            "auteurs": json.loads(d["auteurs"]) if d else [], "votes": json.loads(d["votes"]) if d else [],
            "consensus": d and d["consensus"], "esperance": d and d["esperance"], "hasard": d and d["hasard"],
            "autopsie": a and {"cause": agents.CAUSES.get(a["cause"], a["cause"]), "lecon": a["lecon"], "recit": a["recit"]}})
    return lot


def fiches_agents(base: Base, reglages: Reglages) -> list[dict]:
    vus = {r["agent"]: r for r in base.lire("SELECT * FROM agents_etat")}
    notes, duels = base.meta("notes_agents") or {}, {d["agent"] for d in apprentissage.duels(base)}
    return [{"code": a.code, "nom": a.nom, "etage": a.etage, "marches": a.marches, "etat": vus.get(a.code, {}).get("etat", "repos"),
             "ts": vus.get(a.code, {}).get("ts"), "message": vus.get(a.code, {}).get("message", ""),
             "version": agents.consigne(base, a.code)[0], "modele": reglages.modele(a.code), "duel": a.code in duels,
             **{k: notes.get(a.code, {}).get(k) for k in ("fiabilite", "voix", "defauts")}} for a in agents.AGENTS.values()]


def etat(base: Base, reglages: Reglages, arene: Arene, garde: Garde | None = None) -> dict:
    """Tout ce que le tableau de bord affiche, en un seul objet."""
    garde = garde or Garde()
    instant, depart = maintenant(), base.meta("depart", maintenant())
    claude = Claude(base, reglages)
    socle, robots = base.meta("socle") or {}, base.meta("robots") or []
    parlant = (base.un("SELECT id FROM conseils WHERE etat='terminé' ORDER BY id DESC LIMIT 1") or {}).get("id")
    u = base.un("SELECT COUNT(*) AS n, COALESCE(SUM(entree),0) AS entree, COALESCE(SUM(sortie),0) AS sortie, "
                "COALESCE(SUM(equivalent_usd),0) AS usd FROM appels WHERE ts>=?", debut_jour(instant))
    revue = base.un("SELECT ts, contenu FROM revues ORDER BY id DESC LIMIT 1")
    etude = RACINE / "recherche" / "resultats.json"
    devises = sorted({d for m in MARCHES.values() for d in m.devises})
    scores = base.meta("notes_duels") or {}

    def refuses():
        return {"fantomes": paris(base, arene, "fantome", instant),
                "filtres": {k: statistiques([x["r"] for x in arene.refus_juges(instant) if (x["refus"] or "").startswith(k)])
                            for k in ("jury", "risque")}}

    return {
        "instant": instant, "depart": depart, "battement": base.meta("battement", 0), "mode": reglages.mode, "saison": reglages.saison,
        "objectif": reglages.objectif_jour, "minutes_conseil": reglages.minutes_conseil * ralenti(base), "ralenti": ralenti(base), "horaires": reglages.horaires,
        "limites": {k: int(reglages.risque[k]) for k in ("positions_max", "trades_max_jour")},
        "marches": {k: m.nom for k, m in MARCHES.items()}, "etages": agents.ETAGES,
        "capital": {"labo": reglages.capital_labo, "socle": reglages.capital_socle},
        "compte": arene.compte(instant), "valeur_singe": arene.valeur_singe(instant), "socle": socle, "robots": robots,
        "noms": NOMS_COMPTES | {r["code"]: r["nom"] for r in robots},
        "agents": fiches_agents(base, reglages),
        "conseil": base.un("SELECT * FROM conseils ORDER BY id DESC LIMIT 1"), "rapports_conseil": parlant,
        "rapports": {r["agent"]: json.loads(r["contenu"]) for r in base.lire(
            "SELECT agent, contenu FROM rapports WHERE conseil=?", parlant)},
        "consensus": {c["marche"]: c for c in base.lire("SELECT marche, valeur, accord, voix FROM consensus WHERE conseil=?", parlant)},
        "messages": base.lire("SELECT conseil, ts, de, pour, texte, reponse FROM messages ORDER BY id DESC LIMIT 60"),
        "memoire": base.lire("SELECT conseil, ts, note FROM memoire ORDER BY id DESC LIMIT 5"),
        "alertes": base.lire("SELECT marche, ts, sens, niveau, raison, etat, fin FROM alertes WHERE etat IN ('active','franchie') "
                             "ORDER BY etat, id DESC LIMIT 10"),
        "duels": [d | {"score": scores.get(str(d["id"]))} for d in base.lire("SELECT * FROM duels ORDER BY etat!='en cours', id DESC LIMIT 12")],
        "cahier": base.meta("cahier"), "archive": base.meta("archive"), "causes": apprentissage.causes(base),
        "trades": paris(base, arene, "reel", instant), "verdict": arene.verdict(instant), **garde("refus", 300, refuses, parlant),
        "cotes": garde("cotes", 20, lambda: cotes(base, instant)),
        "valeurs": base.lire("SELECT ts, compte, valeur FROM valeurs WHERE ts>=? AND compte IN "
                             "('essaim','singe','socle','paresseux') ORDER BY ts", instant - 2 * 86400),
        "courbes": base.lire("SELECT jour, compte, valeur FROM courbe ORDER BY jour"),
        "claude": {**u, "plafond": reglages.appels_max_jour, "empechement": claude.empechement(), "pause": claude.pause_jusqua(),
                   "deconnecte": bool(base.meta("claude_deconnecte"))},
        "sources": {k: base.meta(f"sources_{k}") for k in SOURCES},
        "annonces": base.lire("SELECT ts, devise, titre, impact, prevision, precedent FROM evenements WHERE ts>=? AND impact='High' "
                              f"AND devise IN ({','.join('?' * len(devises))}) ORDER BY ts LIMIT 8", instant - 1800, *devises),
        "revue": {"ts": revue["ts"], **json.loads(revue["contenu"])} if revue else None,
        "consignes": base.lire("SELECT agent, version, ts, texte, raison, auteur FROM consignes ORDER BY id DESC LIMIT 20"),
        "idees": base.lire("SELECT id, ts, auteur, texte, reponse FROM idees ORDER BY id DESC LIMIT 30"),
        "journal": base.lire("SELECT ts, niveau, message FROM journal ORDER BY id DESC LIMIT 60"),
        "etude": json.loads(etude.read_text(encoding="utf-8")) if etude.exists() else None,
        "jour": str(en_date(instant).date()),
    }


class Serveur(ThreadingHTTPServer):
    allow_reuse_address = False      # un seul Essaim à la fois : le port sert aussi de verrou
    daemon_threads = True
    labo = None                      # fabriqué à la première visite


def fabriquer(base: Base, reglages: Reglages) -> Serveur:
    arene, garde, verrou, verrou_labo = Arene(base, reglages), Garde(), threading.Lock(), threading.Lock()
    hotes = {f"127.0.0.1:{reglages.port}", f"localhost:{reglages.port}"}

    def laboratoire():
        from .laboratoire import Laboratoire
        with verrou_labo:
            if serveur.labo is None:
                serveur.labo = Laboratoire(base, reglages)
        return serveur.labo

    class Page(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _envoyer(self, code: int, corps: bytes, genre: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", genre + "; charset=utf-8")
            self.send_header("Content-Length", str(len(corps)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(corps)

        def _json(self, code: int, x) -> None:
            self._envoyer(code, json.dumps(x, ensure_ascii=False).encode("utf-8"), "application/json")

        def _local(self) -> bool:
            if self.headers.get("Host", "") in hotes:
                return True
            self._json(403, {"erreur": "accès local uniquement"})
            return False

        def do_GET(self):
            if not self._local():
                return
            chemin = self.path.split("?")[0]
            try:
                if chemin == "/api/etat":
                    with verrou:
                        x = etat(base, reglages, arene, garde)
                    return self._json(200, x)
                if chemin == "/api/bougies":
                    q = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
                    if q.get("marche") not in MARCHES or q.get("periode") not in PERIODES:
                        return self._json(400, {"erreur": "marché ou période inconnus"})
                    return self._json(200, graphique(base, q["marche"], q["periode"]))
                if chemin.startswith("/api/labo/"):
                    from .laboratoire import repondre
                    return self._json(*repondre(laboratoire(), chemin.removeprefix("/api/labo/"), {}, False))
                if chemin in PAGES:
                    return self._envoyer(200, (WEB / PAGES[chemin]).read_bytes(), "text/html")
                self._json(404, {"erreur": "page inconnue"})
            except (BrokenPipeError, ConnectionError):
                pass
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                self._json(500, {"erreur": f"{type(e).__name__} {e}"})

        def do_POST(self):
            if not self._local():
                return
            origine = self.headers.get("Origin")
            if origine and origine.removeprefix("http://") not in hotes:
                return self._json(403, {"erreur": "origine refusée"})
            labo = self.path.startswith("/api/labo/")
            if not (labo or self.path == "/api/idee") or not self.headers.get("Content-Type", "").startswith("application/json"):
                return self._json(404, {"erreur": "page inconnue"})
            try:
                n = int(self.headers.get("Content-Length", 0))
                if not 0 < n <= (20000 if labo else 8000):
                    return self._json(413, {"erreur": "texte trop long"})
                recu = json.loads(self.rfile.read(n))
                if labo:
                    if not isinstance(recu, dict):
                        raise ValueError
                else:
                    texte = str(recu["texte"]).strip()[:1500]
            except (ValueError, KeyError, TypeError):
                return self._json(400, {"erreur": "demande illisible"})
            if labo:
                try:
                    from .laboratoire import repondre
                    return self._json(*repondre(laboratoire(), self.path.removeprefix("/api/labo/"), recu, True))
                except (BrokenPipeError, ConnectionError):
                    return None
                except Exception as e:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json(500, {"erreur": f"{type(e).__name__} {e}"})
            if not texte:
                return self._json(400, {"erreur": "idée vide"})
            base.ecrire("INSERT INTO idees (ts, auteur, texte) VALUES (?,?,?)", maintenant(), "toi", texte)
            self._json(200, {"ok": True})

    serveur = Serveur(("127.0.0.1", reglages.port), Page)
    return serveur
