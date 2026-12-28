"""Pont vers Claude : appelle `claude -p` avec ton abonnement, sans outil, réponse JSON imposée.

Sécurité : les agents lisent des textes venus d'internet, qui peuvent contenir de fausses consignes.
Ils n'ont donc aucun outil, aucun accès au disque ni au réseau, et ne peuvent rendre qu'un JSON au
format prévu. Les clés API sont retirées de l'environnement : jamais de facturation à part.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .base import Base
from .config import Reglages
from .temps import debut_jour, maintenant

PAUSE_LIMITE = 1800
PAUSE_ERREUR = 300
FENETRE_QUOTA = 5 * 3600     # le quota de l'abonnement se recharge par tranches de cinq heures
PAUSE_CONNEXION = 120        # déconnecté : on réessaie souvent, la reprise est automatique dès que tu es reconnecté
ECHECS_MAX = 6               # les agents travaillent en parallèle : une seule coupure peut en toucher plusieurs
CONNEXION = "Claude est déconnecté : ouvre un terminal, tape « claude » puis « /login ». La reprise est automatique"
_LIMITE = re.compile(r"(hit|reached) your\b.{0,40}\blimit|(usage|session|weekly|rate|spend|credit|5-hour)[ -]?limit|"
                     r"limit reached|out of (extra )?usage|too many requests|\b429\b", re.I)
_PAS_LIMITE = re.compile(r"not your usage limit", re.I)       # serveurs chargés : simple erreur passagère
_DECONNECTE = re.compile(r"failed to authenticate|oauth|not logged in|please run /login|invalid api key|\b401\b", re.I)


class ClaudeIndisponible(RuntimeError):
    """Quota atteint, plafond du jour atteint, ou Claude injoignable."""


def environnement() -> dict[str, str]:
    return {k: v for k, v in os.environ.items()
            if not k.upper().startswith(("CLAUDE", "ANTHROPIC")) and k.upper() != "AI_AGENT"}


def _tuer(p: subprocess.Popen) -> None:
    """Arrête le processus et tous ses enfants."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, timeout=15,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            p.kill()
        p.wait(timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


class Claude:
    def __init__(self, base: Base, reglages: Reglages):
        self.base, self.reglages = base, reglages
        self.exe = shutil.which("claude")
        self._vivants: set[subprocess.Popen] = set()
        self._places, self._verrou = threading.Semaphore(reglages.parallele_max), threading.Lock()

    # --- disponibilité -----------------------------------------------------------------------
    def appels_du_jour(self) -> int:
        return self.base.un("SELECT COUNT(*) AS n FROM appels WHERE ts>=?", debut_jour(maintenant()))["n"]

    def pause_jusqua(self) -> int:
        return int(self.base.meta("claude_pause", 0))

    def empechement(self) -> str | None:
        if not self.exe:
            return "commande claude introuvable"
        if self.pause_jusqua() > maintenant():
            return CONNEXION if self.base.meta("claude_deconnecte") else "en pause (quota ou erreur), reprise automatique"
        if self.appels_du_jour() >= self.reglages.appels_max_jour:
            return "plafond d'appels du jour atteint"
        return None

    # --- processus -----------------------------------------------------------------------------
    def _lancer(self, commande: list[str], message: str, dossier: Path, delai: float) -> tuple[str, str, int | None]:
        """Rend (sortie, erreurs, code). code None : délai dépassé. Tout passe par des fichiers et non par des
        tuyaux : un processus enfant oublié ne peut donc pas bloquer l'Essaim."""
        (dossier / "message.txt").write_bytes(message.encode("utf-8", "replace"))
        with open(dossier / "message.txt", "rb") as entree, open(dossier / "sortie.txt", "wb") as sortie, \
                open(dossier / "erreurs.txt", "wb") as erreurs:
            p = subprocess.Popen(commande, stdin=entree, stdout=sortie, stderr=erreurs, env=environnement(), cwd=dossier,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self._vivants.add(p)
            try:
                code = p.wait(timeout=delai)
            except subprocess.TimeoutExpired:
                code = None
                _tuer(p)
            finally:
                self._vivants.discard(p)
        lire = lambda nom: (dossier / nom).read_text(encoding="utf-8", errors="replace")  # noqa: E731
        return lire("sortie.txt"), lire("erreurs.txt"), code

    def tout_arreter(self) -> None:
        for p in list(self._vivants):
            _tuer(p)

    # --- appel -------------------------------------------------------------------------------
    def demander(self, agent: str, systeme: str, message: str, schema: dict, delai: int = 300, essais: int = 1,
                 au_depart=None) -> dict:
        """Pose une question à un agent. Attend une place libre (parallele_max), puis appelle `au_depart`. Avec
        essais=2, une erreur passagère a droit à une seconde chance ; un quota ou une déconnexion, non."""
        with self._places:
            for reste in range(essais - 1, -1, -1):
                motif = self.empechement()
                if motif:
                    raise ClaudeIndisponible(motif)
                if au_depart:
                    au_depart()
                try:
                    return self._appeler(agent, systeme, message, schema, delai)
                except ClaudeIndisponible as e:
                    if not reste or _LIMITE.search(str(e)) or _DECONNECTE.search(str(e)):
                        raise
        raise ClaudeIndisponible("aucun essai demandé")

    def _appeler(self, agent: str, systeme: str, message: str, schema: dict, delai: int) -> dict:
        modele = self.reglages.modele(agent)
        debut, d, erreur = time.time(), {}, None
        with tempfile.TemporaryDirectory(prefix="essaim_", ignore_cleanup_errors=True) as dossier:
            fichier = Path(dossier) / "systeme.txt"
            fichier.write_bytes(systeme.encode("utf-8", "replace"))
            commande = [self.exe, "-p", "--model", modele, "--system-prompt-file", str(fichier), "--tools", "",
                        "--strict-mcp-config", "--no-session-persistence", "--setting-sources", "",
                        "--output-format", "json", "--json-schema", json.dumps(schema, ensure_ascii=False)]
            try:
                sortie, erreurs, code = self._lancer(commande, message, Path(dossier), delai)
                if code is None:
                    erreur = f"pas de réponse en {delai} s"
                else:
                    try:
                        d = json.loads(sortie)
                    except json.JSONDecodeError:
                        pass
                    if not isinstance(d, dict) or not d:
                        d, erreur = {}, (erreurs or sortie or f"code {code}").strip()[:300]
            except OSError as e:
                erreur = f"lancement impossible : {e}"
        if not erreur and (d.get("is_error") or not isinstance(d.get("structured_output"), dict)):
            erreur = str(d.get("result") or d.get("subtype") or "réponse sans JSON")[:300]
        u = d.get("usage") or {}
        entree = sum(int(u.get(k) or 0) for k in
                     ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        self.base.ecrire("INSERT INTO appels (ts, agent, modele, ok, duree, entree, sortie, equivalent_usd, erreur)"
                         " VALUES (?,?,?,?,?,?,?,?,?)", int(debut), agent, modele, 0 if erreur else 1,
                         round(time.time() - debut, 1), entree, int(u.get("output_tokens") or 0),
                         float(d.get("total_cost_usd") or 0), erreur)
        if erreur:
            self._echec(erreur)
            raise ClaudeIndisponible(erreur)
        self.base.fixer_meta("claude_echecs", 0)
        if self.base.meta("claude_deconnecte"):
            self.base.fixer_meta("claude_deconnecte", False)
            self.base.noter("Claude est reconnecté, les agents reprennent")
        return d["structured_output"]

    def _echec(self, erreur: str) -> None:
        """Quota atteint : longue pause. Déconnecté : courte pause. Autre erreur : pause après plusieurs échecs de suite.
        Plusieurs agents peuvent échouer en même temps : on ne note qu'une fois la même panne."""
        with self._verrou:
            deja = self.pause_jusqua() > maintenant()
            if _DECONNECTE.search(erreur):
                self.base.fixer_meta("claude_pause", maintenant() + PAUSE_CONNEXION)
                if not self.base.meta("claude_deconnecte"):
                    self.base.fixer_meta("claude_deconnecte", True)
                    self.base.noter(f"{CONNEXION}. ({erreur})", "attention")
                return
            if _LIMITE.search(erreur) and not _PAS_LIMITE.search(erreur):
                self.base.fixer_meta("claude_pause", maintenant() + PAUSE_LIMITE)
                quotas = self.base.meta("quotas") or []
                if not quotas or maintenant() - quotas[-1] > FENETRE_QUOTA:        # la même panne, vue par plusieurs agents, compte une fois
                    self.base.fixer_meta("quotas", [*quotas[-20:], maintenant()])
                if not deja:
                    self.base.noter(f"Quota Claude atteint, pause de 30 min. Positions toujours suivies. ({erreur})",
                                    "attention")
                return
            n = int(self.base.meta("claude_echecs", 0)) + 1
            self.base.fixer_meta("claude_echecs", 0 if n >= ECHECS_MAX else n)
            if n >= ECHECS_MAX:
                self.base.fixer_meta("claude_pause", maintenant() + PAUSE_ERREUR)
                self.base.noter(f"Claude ne répond pas bien, pause de 5 min. ({erreur})", "attention")
