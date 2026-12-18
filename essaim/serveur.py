"""Tableau de bord local : http://127.0.0.1:8777. Lecture seule, sauf la boîte à idées et le laboratoire (/labo).

Écoute uniquement sur ta machine. L'en-tête Host est vérifié pour qu'un site web ouvert dans ton
navigateur ne puisse pas interroger l'Essaim en se faisant passer pour une page locale.
"""
from __future__ import annotations

import json
import math
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import agents, prix
from .arene import Arene
from .base import Base
from .claude import Claude
from .config import MARCHES, RACINE, Reglages
from .temps import debut_jour, en_date, maintenant

WEB = Path(__file__).resolve().parent / "web"
PAGES = {"/": "tableau.html", "/jeu": "jeu.html", "/labo": "labo.html"}
NOMS_COMPTES = {"essaim": "L'Essaim (agents Claude)", "singe": "Le Singe (pile ou face)", "socle": "Le Socle (long terme)",
                "paresseux": "Le Paresseux (S&P 500, sans rien faire)"}


PERIODES = {"1": 900, "5": 3600, "20": 14400}       # jours affichés : durée d'une bougie


def cotes(base: Base, instant: int) -> list[dict]:
    """Dernier prix de chaque marché et variation sur 24 heures."""
    lot = []
    for c, m in MARCHES.items():
        b = prix.bougies(base, c, instant - 4 * 86400)
        if len(b):
            avant = b["c"][b.index <= b.index[-1] - 86400]
            ref = float(avant.iloc[-1] if len(avant) else b["o"].iloc[0])
            lot.append({"code": c, "nom": m.nom, "decimales": m.decimales, "prix": float(b["c"].iloc[-1]),
                        "ts": int(b.index[-1]) + prix.PAS, "var": (float(b["c"].iloc[-1]) / ref - 1) * 100})
    return lot


def graphique(base: Base, code: str, periode: str) -> dict:
    b = prix.regrouper(prix.bougies(base, code, maintenant() - int(periode) * 86400), PERIODES[periode])
    return {"marche": code, "periode": periode, "pas": PERIODES[periode],
            "bougies": [[int(t), *(round(float(x), 6) for x in r)] for t, r in zip(b.index, b.to_numpy())]}


def etat(base: Base, reglages: Reglages, arene: Arene) -> dict:
    """Tout ce que le tableau de bord affiche, en un seul objet."""
    instant, depart = maintenant(), base.meta("depart", maintenant())
    claude = Claude(base, reglages)
    compte = arene.compte(instant)
    socle, robots = base.meta("socle") or {}, base.meta("robots") or []
    dernier = base.un("SELECT * FROM conseils ORDER BY id DESC LIMIT 1")
    parlant = base.un("SELECT id FROM conseils WHERE etat='terminé' ORDER BY id DESC LIMIT 1")
    rapports = {r["agent"]: json.loads(r["contenu"]) for r in base.lire(
        "SELECT agent, contenu FROM rapports WHERE conseil=?", parlant["id"])} if parlant else {}
    vus = {r["agent"]: r for r in base.lire("SELECT * FROM agents_etat")}
    champs = ("id", "ts", "marche", "sens", "horizon", "statut", "motif", "entree", "sl", "tp", "sortie", "sortie_ts",
              "dernier", "r", "eur", "frais_r", "risque_eur", "expire", "conviction", "proba", "raison", "objection",
              "refus", "ferme_raison")

    def lot(genre):
        rolls = base.lire("SELECT marche, ts, facteur FROM contrats")
        # niveaux convertis dans le contrat actuel, pour les poser sur le graphique
        conv = lambda t: math.prod(x["facteur"] for x in rolls if x["marche"] == t["marche"] and t["ts"] < x["ts"] <= instant)  # noqa: E731
        return [{k: t[k] for k in champs} | {"entree_ts": t["entree_ts"], "conv": conv(t), "nom": MARCHES[t["marche"]].nom, "decimales": MARCHES[t["marche"]].decimales}
                for t in arene.trades(genre, instant)[-60:]][::-1]

    jour = debut_jour(instant)
    u = base.un("SELECT COUNT(*) AS n, COALESCE(SUM(entree),0) AS entree, COALESCE(SUM(sortie),0) AS sortie, "
                "COALESCE(SUM(equivalent_usd),0) AS usd FROM appels WHERE ts>=?", jour)
    revue = base.un("SELECT ts, contenu FROM revues ORDER BY id DESC LIMIT 1")
    etude = RACINE / "recherche" / "resultats.json"
    return {
        "instant": instant, "depart": depart, "battement": base.meta("battement", 0), "mode": reglages.mode,
        "objectif": reglages.objectif_jour, "minutes_conseil": reglages.minutes_conseil,
        "horaires": reglages.horaires, "marches": {k: m.nom for k, m in MARCHES.items()},
        "capital": {"labo": reglages.capital_labo, "socle": reglages.capital_socle},
        "compte": compte, "valeur_singe": arene.valeur_singe(instant), "socle": socle, "robots": robots,
        "noms": NOMS_COMPTES | {r["code"]: r["nom"] for r in robots},
        "agents": [{"code": a, "nom": agents.NOMS[a], "etat": vus.get(a, {}).get("etat", "repos"),
                    "ts": vus.get(a, {}).get("ts"), "message": vus.get(a, {}).get("message", ""),
                    "version": agents.consigne(base, a)[0], "modele": reglages.modeles[a],
                    "fiabilite": arene.fiabilite_texte(a) if a in agents.LECTEURS else ""} for a in agents.NOMS],
        "conseil": dernier, "rapports": rapports, "rapports_conseil": parlant["id"] if parlant else None,
        "trades": lot("reel"), "fantomes": lot("fantome"), "verdict": arene.verdict(instant),
        "filtres": arene.filtres(instant),
        "cotes": cotes(base, instant),
        "appels": base.lire("SELECT agent, modele, ok, ts, duree, entree, sortie FROM appels WHERE id IN "
                            "(SELECT MAX(id) FROM appels GROUP BY agent)"),
        "valeurs": base.lire("SELECT ts, compte, valeur FROM valeurs WHERE ts>=? AND compte IN "
                             "('essaim','singe','socle','paresseux') ORDER BY ts", instant - 2 * 86400),
        "courbes": base.lire("SELECT jour, compte, valeur FROM courbe ORDER BY jour"),
        "claude": {**u, "plafond": reglages.appels_max_jour, "empechement": claude.empechement(),
                   "pause": claude.pause_jusqua()},
        "sources": {k: base.meta(f"sources_{k}") for k in ("news", "social", "calendrier", "barometres")},
        "annonces": base.lire("SELECT ts, devise, titre, impact, prevision, precedent FROM evenements WHERE ts>=? AND "
                              "impact='High' AND devise IN ('USD','EUR','GBP','JPY') ORDER BY ts LIMIT 6", instant - 1800),
        "revue": {"ts": revue["ts"], **json.loads(revue["contenu"])} if revue else None,
        "consignes": base.lire("SELECT agent, version, ts, texte, raison, auteur FROM consignes ORDER BY id DESC LIMIT 20"),
        "idees": base.lire("SELECT id, ts, auteur, texte, reponse FROM idees ORDER BY id DESC LIMIT 30"),
        "journal": base.lire("SELECT ts, niveau, message FROM journal ORDER BY id DESC LIMIT 40"),
        "etude": json.loads(etude.read_text(encoding="utf-8")) if etude.exists() else None,
        "jour": str(en_date(instant).date()),
    }


class Serveur(ThreadingHTTPServer):
    allow_reuse_address = False      # un seul Essaim à la fois : le port sert aussi de verrou
    daemon_threads = True
    labo = None                      # fabriqué à la première visite


def fabriquer(base: Base, reglages: Reglages) -> Serveur:
    arene, verrou, verrou_labo = Arene(base, reglages), threading.Lock(), threading.Lock()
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
                        x = etat(base, reglages, arene)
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
