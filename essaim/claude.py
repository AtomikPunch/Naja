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
import time
from pathlib import Path

from .base import Base
from .config import Reglages
from .temps import debut_jour, maintenant

PAUSE_LIMITE = 1800
PAUSE_ERREUR = 300
_LIMITE = re.compile(r"(hit|reached) your\b.{0,40}\blimit|(usage|session|weekly|rate|spend|credit|5-hour)[ -]?limit|"
                     r"limit reached|out of (extra )?usage|too many requests|\b429\b", re.I)
_PAS_LIMITE = re.compile(r"not your usage limit", re.I)       # serveurs chargés : simple erreur passagère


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

    # --- disponibilité -----------------------------------------------------------------------
    def appels_du_jour(self) -> int:
        return self.base.un("SELECT COUNT(*) AS n FROM appels WHERE ts>=?", debut_jour(maintenant()))["n"]

    def pause_jusqua(self) -> int:
        return int(self.base.meta("claude_pause", 0))

    def empechement(self) -> str | None:
        if not self.exe:
            return "commande claude introuvable"
        if self.pause_jusqua() > maintenant():
            return "en pause (quota ou erreur), reprise automatique"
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
    def demander(self, agent: str, systeme: str, message: str, schema: dict, delai: int = 300) -> dict:
        motif = self.empechement()
        if motif:
            raise ClaudeIndisponible(motif)
        modele = self.reglages.modeles[agent]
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
        return d["structured_output"]

    def _echec(self, erreur: str) -> None:
        """Quota atteint : longue pause. Autre erreur : pause seulement après 3 échecs de suite."""
        if _LIMITE.search(erreur) and not _PAS_LIMITE.search(erreur):
            self.base.fixer_meta("claude_pause", maintenant() + PAUSE_LIMITE)
            self.base.noter(f"Quota Claude atteint, pause de 30 min. Positions toujours suivies. ({erreur})",
                            "attention")
            return
        n = int(self.base.meta("claude_echecs", 0)) + 1
        self.base.fixer_meta("claude_echecs", n)
        if n >= 3:
            self.base.fixer_meta("claude_pause", maintenant() + PAUSE_ERREUR)
            self.base.fixer_meta("claude_echecs", 0)
