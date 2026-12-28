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
    famille: str          # forex, metal, indice, energie, taux, crypto, europe (bourses de Francfort et Paris), action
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
CODES_LABO = [m.code for m in _M]        # les huit marchés d'origine : les seuls du laboratoire et de la saison 1

# Saison 2. Mêmes règles : ordres de grandeur prudents pour un particulier, jamais d'intérêts reçus. Actions : 0,10 %
# par côté, spread et change compris. Les frais des huit premiers marchés n'ont pas bougé.
_M += [
    Marche("AUDUSD", "Dollar australien / Dollar", "forex", "AUDUSD=X", 5, 0.00010, 0, 0.020, 0.020, 20, -1,
           "oceanie", ("AUD", "USD", "CNY")),
    Marche("NZDUSD", "Dollar néo-zélandais / Dollar", "forex", "NZDUSD=X", 5, 0.00018, 0, 0.020, 0.020, 20, -1,
           "oceanie", ("NZD", "USD", "CNY")),
    Marche("USDCAD", "Dollar / Dollar canadien", "forex", "CAD=X", 5, 0.00018, 0, 0.020, 0.025, 30, +1,
           "canada", ("CAD", "USD")),
    Marche("USDCHF", "Dollar / Franc suisse", "forex", "CHF=X", 5, 0.00016, 0, 0.015, 0.045, 30, +1,
           "suisse", ("CHF", "USD")),
    Marche("EURGBP", "Euro / Livre", "forex", "EURGBP=X", 5, 0.00012, 0, 0.030, 0.015, 30, 0,
           "euro_livre", ("EUR", "GBP")),
    Marche("EURJPY", "Euro / Yen", "forex", "EURJPY=X", 3, 0.018, 0, 0.015, 0.040, 30, 0,
           "yen", ("EUR", "JPY")),
    Marche("CUIVRE", "Cuivre", "metal", "HG=F", 4, 0.0040, 0, 0.070, 0.015, 10, -1, "metaux_industrie",
           ("USD", "CNY"), contrat=("HG", "CMX", "HKNUZ"), fonds="CPER"),
    Marche("PLATINE", "Platine", "metal", "PL=F", 2, 2.5, 0, 0.070, 0.015, 10, -1, "metaux", ("USD",),
           contrat=("PL", "NYM", "FJNV"), fonds="PPLT"),
    Marche("PETROLE", "Pétrole (WTI)", "energie", "CL=F", 2, 0.04, 0, 0.070, 0.030, 10, 0, "petrole", ("USD",),
           contrat=("CL", "NYM", "FGHJKMNQUVXZ"), fonds="USO"),
    Marche("GAZ", "Gaz naturel", "energie", "NG=F", 3, 0.006, 0, 0.100, 0.060, 10, 0, "gaz", ("USD",),
           contrat=("NG", "NYM", "FGHJKMNQUVXZ"), fonds="UNG"),
    Marche("SP500", "S&P 500", "indice", "ES=F", 2, 0.6, 0, 0.070, 0.010, 20, 0, "actions", ("USD",),
           contrat=("ES", "CME", "HMUZ"), fonds="SPY"),
    Marche("RUSSELL", "Russell 2000", "indice", "RTY=F", 2, 0.5, 0, 0.070, 0.010, 10, 0, "actions", ("USD",),
           contrat=("RTY", "CME", "HMUZ"), fonds="IWM"),
    Marche("NIKKEI", "Nikkei 225", "indice", "NKD=F", 0, 12.0, 0, 0.070, 0.020, 20, 0, "actions_japon",
           ("JPY", "USD"), contrat=("NKD", "CME", "HMUZ"), fonds="^N225"),
    Marche("DAX", "DAX 40", "europe", "^GDAXI", 1, 1.8, 0, 0.055, 0.020, 20, 0, "actions_europe", ("EUR",)),
    Marche("CAC40", "CAC 40", "europe", "^FCHI", 1, 1.5, 0, 0.055, 0.020, 20, 0, "actions_europe", ("EUR",)),
    Marche("OBLIG", "Obligation US 10 ans", "taux", "ZN=F", 3, 0.030, 0, 0.050, 0.020, 5, 0, "taux", ("USD",),
           contrat=("ZN", "CBT", "HMUZ"), fonds="IEF"),
    Marche("SOL", "Solana", "crypto", "SOL-USD", 3, 0, 0.0013, 0.0, 0.10, 1, 0, "crypto", ("USD",), "SOLUSDT"),
    Marche("XRP", "XRP", "crypto", "XRP-USD", 4, 0, 0.0013, 0.0, 0.10, 1, 0, "crypto", ("USD",), "XRPUSDT"),
    *(Marche(c, n, "action", c, 2, 0, 0.0010, 0.070, 0.030, 5, 0, "geants_tech", ("USD", c)) for c, n in (
        ("NVDA", "Nvidia"), ("AAPL", "Apple"), ("MSFT", "Microsoft"), ("AMZN", "Amazon"), ("META", "Meta"),
        ("TSLA", "Tesla"))),
]
MARCHES: dict[str, Marche] = {m.code: m for m in _M}
CODES = list(MARCHES)
ACTIONS = [m.code for m in _M if m.famille == "action"]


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
        self.saison = int(g.get("saison", 1))
        self.parallele_max = max(1, min(16, int(g.get("parallele_max", 6))))
        self.horaires = brut["horaires"]
        self.modeles = brut["modeles"]
        self.risque = {k: float(v) for k, v in brut["risque"].items()}
        self._verifier()

    def modele(self, agent: str) -> str:
        """Modèle d'un agent : le sien s'il est cité dans config.toml, sinon celui de son étage, sinon sonnet."""
        from .agents import AGENTS
        a = AGENTS.get(agent.split("~")[0])
        return self.modeles.get(agent.split("~")[0]) or self.modeles.get(a.etage if a else "") or "sonnet"

    @property
    def chemin_base(self) -> Path:
        """Une base par saison. Celle de la saison 1 garde son nom d'origine et n'est plus jamais modifiée en dehors
        du suivi de ses derniers paris."""
        return DONNEES / ("essaim.db" if self.saison == 1 else f"saison{self.saison}.db")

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
        if self.saison < 1:
            raise ValueError("saison doit valoir 1 ou plus")


def charger(chemin: Path | None = None, mode: str | None = None) -> Reglages:
    with open(chemin or RACINE / "config.toml", "rb") as f:
        brut = tomllib.load(f)
    if mode:
        brut["general"]["mode"] = mode
    return Reglages(brut)
