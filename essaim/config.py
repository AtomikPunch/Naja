"""Réglages et description des marchés."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
DONNEES = RACINE / "donnees"
JOURNAUX = RACINE / "journaux"


@dataclass(frozen=True)
class Marche:
    code: str
    nom: str
    famille: str          # forex, metal, indice, crypto
    yahoo: str
    decimales: int
    spread: float         # écart achat/vente en unités de prix (0 pour les cryptos)
    frais_pct: float      # frais par côté en fraction du prix (cryptos)
    nuit_achat: float     # coût annuel de financement d'une position acheteuse (fraction du notionnel)
    nuit_vente: float
    levier_max: float     # plafonds ESMA pour les particuliers
    sens_dollar: int      # +1 : acheter ce marché revient à parier sur la hausse du dollar
    groupe: str           # marchés qui bougent ensemble
    devises: tuple[str, ...]
    binance: str | None = None
    contrat: tuple[str, str, str] | None = None   # (racine, place Yahoo, mois négociés), voir contrats.py
    fonds: str | None = None                      # fonds coté qui suit ce marché sans changer de contrat


# Coûts : spreads particuliers (IG, décembre 2026, pour EURUSD, or et Nasdaq ; ordres de grandeur
# prudents pour les autres). Financement de nuit : approximation volontairement pessimiste, on ne
# compte jamais d'intérêts reçus. Cryptos : 0,12 % par côté, au comptant, jamais de levier.
_M = [
    Marche("EURUSD", "Euro / Dollar", "forex", "EURUSD=X", 5, 0.00008, 0, 0.035, 0.010, 30, -1,
           "europe", ("EUR", "USD")),
    Marche("GBPUSD", "Livre / Dollar", "forex", "GBPUSD=X", 5, 0.00012, 0, 0.015, 0.015, 30, -1,
           "europe", ("GBP", "USD")),
    Marche("USDJPY", "Dollar / Yen", "forex", "JPY=X", 3, 0.010, 0, 0.010, 0.045, 30, +1,
           "yen", ("JPY", "USD")),
    Marche("OR", "Or", "metal", "GC=F", 2, 0.40, 0, 0.070, 0.010, 20, -1, "metaux", ("USD",),
           contrat=("GC", "CMX", "GJMQZ"), fonds="GLD"),
    Marche("ARGENT", "Argent (métal)", "metal", "SI=F", 3, 0.030, 0, 0.070, 0.010, 10, -1,
           "metaux", ("USD",), contrat=("SI", "CMX", "HKNUZ"), fonds="SLV"),
    Marche("NASDAQ", "Nasdaq 100", "indice", "NQ=F", 2, 1.5, 0, 0.070, 0.010, 20, 0, "actions",
           ("USD",), contrat=("NQ", "CME", "HMUZ"), fonds="QQQ"),
    Marche("BTC", "Bitcoin", "crypto", "BTC-USD", 2, 0, 0.0012, 0.0, 0.10, 1, 0, "crypto", ("USD",),
           "BTCUSDT"),
    Marche("ETH", "Ether", "crypto", "ETH-USD", 2, 0, 0.0012, 0.0, 0.10, 1, 0, "crypto", ("USD",),
           "ETHUSDT"),
]
MARCHES: dict[str, Marche] = {m.code: m for m in _M}
CODES = list(MARCHES)


class Reglages:
    """Accès simple au fichier config.toml, avec contrôle des valeurs dangereuses."""

    def __init__(self, brut: dict):
        self.brut = brut
        g = brut["general"]
        self.capital_total = float(g["capital_total"])
        self.part_socle = float(g["part_socle"])
        self.objectif_jour = float(g["objectif_jour"])
        self.mode = str(g["mode"])
        self.port = int(g["port"])
        self.empecher_veille = bool(g.get("empecher_veille", True))
        self.horaires = brut["horaires"]
        self.modeles = brut["modeles"]
        self.risque = {k: float(v) for k, v in brut["risque"].items()}
        self._verifier()

    @property
    def capital_labo(self) -> float:
        return round(self.capital_total * (1 - self.part_socle), 2)

    @property
    def capital_socle(self) -> float:
        return round(self.capital_total * self.part_socle, 2)

    @property
    def minutes_conseil(self) -> int:
        return int(self.brut["modes"][self.mode]["minutes_conseil"])

    @property
    def appels_max_jour(self) -> int:
        return int(self.brut["modes"][self.mode]["appels_max_jour"])

    def _verifier(self) -> None:
        if self.mode not in self.brut["modes"]:
            raise ValueError(f"mode inconnu : {self.mode}")
        if self.capital_total <= 0:
            raise ValueError("capital_total doit être positif")
        if not 0 <= self.part_socle < 1:
            raise ValueError("part_socle doit être entre 0 et 1 (1 exclu)")
        r = self.risque
        if not 0 < r["risque_par_trade"] <= 0.02:
            raise ValueError("risque_par_trade doit rester entre 0 et 2 %")
        if r["risque_ouvert_max"] > 0.10:
            raise ValueError("risque_ouvert_max doit rester sous 10 %")


def charger(chemin: Path | None = None, mode: str | None = None) -> Reglages:
    with open(chemin or RACINE / "config.toml", "rb") as f:
        brut = tomllib.load(f)
    if mode:
        brut["general"]["mode"] = mode
    return Reglages(brut)
