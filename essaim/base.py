"""Base SQLite : tout ce que l'Essaim sait et décide y est écrit, rien n'est effacé."""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from .config import DONNEES
from .temps import maintenant

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (cle TEXT PRIMARY KEY, valeur TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS bougies (
  marche TEXT NOT NULL, ts INTEGER NOT NULL, o REAL NOT NULL, h REAL NOT NULL, l REAL NOT NULL,
  c REAL NOT NULL, PRIMARY KEY (marche, ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS contrats (marche TEXT NOT NULL, ts INTEGER NOT NULL, ancien TEXT NOT NULL,
  nouveau TEXT NOT NULL, facteur REAL NOT NULL, PRIMARY KEY (marche, ts));
CREATE TABLE IF NOT EXISTS textes (
  id TEXT PRIMARY KEY, genre TEXT NOT NULL, source TEXT NOT NULL, publie INTEGER NOT NULL,
  recu INTEGER NOT NULL, titre TEXT NOT NULL, corps TEXT NOT NULL DEFAULT '', poids REAL NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS textes_recu ON textes (genre, recu);
CREATE INDEX IF NOT EXISTS textes_publie ON textes (genre, publie);
CREATE TABLE IF NOT EXISTS evenements (
  id TEXT PRIMARY KEY, ts INTEGER NOT NULL, devise TEXT NOT NULL, titre TEXT NOT NULL,
  impact TEXT NOT NULL, prevision TEXT, precedent TEXT);
CREATE TABLE IF NOT EXISTS barometres (nom TEXT NOT NULL, ts INTEGER NOT NULL, valeur REAL NOT NULL,
  detail TEXT NOT NULL DEFAULT '', PRIMARY KEY (nom, ts));
CREATE TABLE IF NOT EXISTS conseils (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, declencheur TEXT NOT NULL,
  etat TEXT NOT NULL DEFAULT 'en cours', resume TEXT NOT NULL DEFAULT '', fin INTEGER);
CREATE TABLE IF NOT EXISTS rapports (
  id INTEGER PRIMARY KEY AUTOINCREMENT, conseil INTEGER NOT NULL, agent TEXT NOT NULL,
  ts INTEGER NOT NULL, version INTEGER NOT NULL DEFAULT 0, contenu TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS avis (
  id INTEGER PRIMARY KEY AUTOINCREMENT, conseil INTEGER NOT NULL, agent TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 0, marche TEXT NOT NULL, ts INTEGER NOT NULL,
  score INTEGER NOT NULL, confiance INTEGER NOT NULL, atr REAL NOT NULL);
CREATE TABLE IF NOT EXISTS trades (
  id INTEGER PRIMARY KEY AUTOINCREMENT, conseil INTEGER NOT NULL, ts INTEGER NOT NULL,
  marche TEXT NOT NULL, sens INTEGER NOT NULL, horizon TEXT NOT NULL, dist_sl REAL NOT NULL,
  objectif_r REAL NOT NULL, expire INTEGER NOT NULL, ferme_ts INTEGER, ferme_raison TEXT,
  genre TEXT NOT NULL, refus TEXT, risque_eur REAL NOT NULL, conviction INTEGER NOT NULL,
  proba INTEGER NOT NULL, raison TEXT NOT NULL, objection TEXT NOT NULL DEFAULT '',
  version INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS consignes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT NOT NULL, version INTEGER NOT NULL,
  ts INTEGER NOT NULL, texte TEXT NOT NULL, raison TEXT NOT NULL, auteur TEXT NOT NULL,
  UNIQUE (agent, version));
CREATE TABLE IF NOT EXISTS revues (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL,
  contenu TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS idees (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL,
  auteur TEXT NOT NULL, texte TEXT NOT NULL, reponse TEXT);
CREATE TABLE IF NOT EXISTS appels (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, agent TEXT NOT NULL, modele TEXT NOT NULL,
  ok INTEGER NOT NULL, duree REAL NOT NULL, entree INTEGER NOT NULL DEFAULT 0,
  sortie INTEGER NOT NULL DEFAULT 0, equivalent_usd REAL NOT NULL DEFAULT 0, erreur TEXT);
CREATE TABLE IF NOT EXISTS agents_etat (agent TEXT PRIMARY KEY, etat TEXT NOT NULL, ts INTEGER NOT NULL,
  message TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS journal (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL,
  niveau TEXT NOT NULL, message TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS courbe (jour TEXT NOT NULL, compte TEXT NOT NULL, valeur REAL NOT NULL,
  PRIMARY KEY (jour, compte));
CREATE TABLE IF NOT EXISTS valeurs (ts INTEGER NOT NULL, compte TEXT NOT NULL, valeur REAL NOT NULL,
  PRIMARY KEY (ts, compte)) WITHOUT ROWID;
"""

# Saison 2 : ce que les agents se disent, retiennent et apprennent.
SCHEMA += """
CREATE INDEX IF NOT EXISTS avis_agent ON avis (agent, ts);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, conseil INTEGER NOT NULL, ts INTEGER NOT NULL, de TEXT NOT NULL,
  pour TEXT NOT NULL, texte TEXT NOT NULL, reponse TEXT, reponse_ts INTEGER);
CREATE TABLE IF NOT EXISTS consensus (
  conseil INTEGER NOT NULL, marche TEXT NOT NULL, valeur REAL NOT NULL, accord REAL NOT NULL, voix INTEGER NOT NULL,
  PRIMARY KEY (conseil, marche));
CREATE TABLE IF NOT EXISTS details (
  trade INTEGER PRIMARY KEY, auteurs TEXT NOT NULL, votes TEXT NOT NULL DEFAULT '[]', consensus REAL, esperance REAL,
  hasard REAL);
CREATE TABLE IF NOT EXISTS memoire (id INTEGER PRIMARY KEY AUTOINCREMENT, conseil INTEGER NOT NULL, ts INTEGER NOT NULL,
  note TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alertes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, conseil INTEGER NOT NULL, ts INTEGER NOT NULL, marche TEXT NOT NULL,
  sens INTEGER NOT NULL, niveau REAL NOT NULL, raison TEXT NOT NULL, expire INTEGER NOT NULL,
  etat TEXT NOT NULL DEFAULT 'active', fin INTEGER);
CREATE TABLE IF NOT EXISTS duels (
  id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT NOT NULL, ts INTEGER NOT NULL, texte TEXT NOT NULL,
  raison TEXT NOT NULL, etat TEXT NOT NULL DEFAULT 'en cours', fin INTEGER, bilan TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS autopsies (
  trade INTEGER PRIMARY KEY, ts INTEGER NOT NULL, cause TEXT NOT NULL, lecon TEXT NOT NULL, recit TEXT NOT NULL);
"""


class Base:
    """Une connexion par fil d'exécution, mode WAL : le tableau de bord lit pendant que l'Essaim écrit."""

    lecture_seule = False

    def __init__(self, chemin: Path | str | None = None, lecture_seule: bool = False):
        self.chemin, self.lecture_seule = str(chemin or DONNEES / "essaim.db"), lecture_seule
        if self.chemin != ":memory:" and not lecture_seule:
            Path(self.chemin).parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self.corrections: list[tuple[str, int]] = []     # (marché, instant) des prix complétés après coup
        if not lecture_seule:
            with self.cx as c:
                c.executescript(SCHEMA)

    @property
    def cx(self) -> sqlite3.Connection:
        c = getattr(self._local, "cx", None)
        if c is None:
            if self.lecture_seule:           # SQLite lui-même refuse alors toute écriture
                c = sqlite3.connect(Path(self.chemin).resolve().as_uri() + "?mode=ro", timeout=30, uri=True)
            else:
                c = sqlite3.connect(self.chemin, timeout=30)
                c.execute("PRAGMA journal_mode=WAL")
                c.execute("PRAGMA synchronous=NORMAL")
            c.row_factory = sqlite3.Row
            self._local.cx = c
        return c

    def lire(self, sql: str, *args) -> list[dict]:
        return [dict(r) for r in self.cx.execute(sql, args).fetchall()]

    def un(self, sql: str, *args) -> dict | None:
        r = self.cx.execute(sql, args).fetchone()
        return dict(r) if r else None

    def ecrire(self, sql: str, *args) -> int:
        with self.cx as c:
            return c.execute(sql, args).lastrowid or 0

    def ecrire_lot(self, sql: str, lignes) -> int:
        with self.cx as c:
            return c.executemany(sql, lignes).rowcount

    # --- petits raccourcis -------------------------------------------------------------------
    def meta(self, cle: str, defaut=None):
        r = self.un("SELECT valeur FROM meta WHERE cle=?", cle)
        return json.loads(r["valeur"]) if r else defaut

    def fixer_meta(self, cle: str, valeur) -> None:
        if self.lecture_seule:           # consultation : un palier calculé ici est montré, jamais enregistré
            return
        self.ecrire("INSERT INTO meta VALUES (?,?) ON CONFLICT(cle) DO UPDATE SET valeur=excluded.valeur",
                    cle, json.dumps(valeur, ensure_ascii=False))

    def noter(self, message: str, niveau: str = "info") -> None:
        """Écrit dans le journal et dans la fenêtre. Ne lève jamais d'erreur : on s'en sert pour signaler les pannes."""
        try:
            self.ecrire("INSERT INTO journal (ts, niveau, message) VALUES (?,?,?)", maintenant(), niveau, message)
        except sqlite3.Error as e:
            message += f" (journal indisponible : {e})"
        try:
            print(f"[{niveau}] {message}", flush=True)
        except (OSError, ValueError):
            pass

    def etat_agent(self, agent: str, etat: str, message: str = "") -> None:
        self.ecrire("INSERT INTO agents_etat VALUES (?,?,?,?) ON CONFLICT(agent) DO UPDATE SET "
                    "etat=excluded.etat, ts=excluded.ts, message=CASE WHEN excluded.message='' "
                    "THEN agents_etat.message ELSE excluded.message END", agent, etat, maintenant(), message)
