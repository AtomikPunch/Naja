"""Long historique du laboratoire : prix en bougies de 5 minutes depuis 2010, et contexte fondamental.

Les fichiers bruts viennent de recherche/telecharger_histdata.py et preparer_annonces.py. Ce module les nettoie une
fois pour toutes (donnees/historique/CODE.npz), puis ajoute les bougies récentes de l'Essaim.

Règle d'or : chaque donnée porte l'instant où elle était CONNUE du public. Un backtest n'a pas le droit de s'en servir avant.
"""
from __future__ import annotations

import csv
import io
import threading
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from . import prix
from .base import Base
from .config import CODES_LABO, DONNEES, MARCHES
from .temps import maintenant

DOSSIER = DONNEES / "historique"
BRUT = DOSSIER / "brut"
FICHIERS = {"EURUSD": "EURUSD", "GBPUSD": "GBPUSD", "USDJPY": "USDJPY", "OR": "XAUUSD", "ARGENT": "XAGUSD",
            "NASDAQ": "NSXUSD", "BTC": "BTCUSDT", "ETH": "ETHUSDT"}
PAS = 300
BASCULE_HORLOGE = pd.Timestamp("2019-01-01")
ZONES = {"paris": "Europe/Paris", "new_york": "America/New_York", "londres": "Europe/London", "tokyo": "Asia/Tokyo",
         "shanghai": "Asia/Shanghai", "hong_kong": "Asia/Hong_Kong", "francfort": "Europe/Berlin", "sydney": "Australia/Sydney"}


# --- fabrication des fichiers (une seule fois) --------------------------------------------------------
def heure_histdata(etiquette: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """HistData écrit l'heure de New York jusqu'en 2018. À partir de 2019, ses changements d'heure suivent
    l'Europe (heure d'Athènes moins 7 heures). Les minutes ambiguës tombent le week-end : on les jette."""
    avant = etiquette < BASCULE_HORLOGE
    sortie = np.full(len(etiquette), np.datetime64("NaT", "ns"))
    for masque, zone, decalage in ((avant, "America/New_York", 0), (~avant, "Europe/Athens", 7)):
        if masque.any():
            t = (etiquette[masque] + np.timedelta64(decalage * 3600, "s")).tz_localize(zone, ambiguous="NaT", nonexistent="NaT")
            sortie[masque] = t.tz_convert("UTC").tz_localize(None).as_unit("ns").to_numpy()
    return pd.DatetimeIndex(sortie)


def _lire_histdata(paire: str) -> pd.DataFrame:
    lot = []
    for f in sorted((BRUT / paire).glob(f"{paire}_*.zip")):
        with zipfile.ZipFile(f) as z:
            nom = next(n for n in z.namelist() if n.lower().endswith(".csv"))
            lot.append(pd.read_csv(io.BytesIO(z.read(nom)), sep=";", header=None, usecols=range(5),
                                   names=["t", "o", "h", "l", "c"], dtype={"t": str}))
    d = pd.concat(lot, ignore_index=True)
    t = heure_histdata(pd.DatetimeIndex(pd.to_datetime(d.pop("t"), format="%Y%m%d %H%M%S")))
    garde = ~t.isna()
    d = d[garde]
    d.index = t[garde].as_unit("s").asi8
    return d


def _ferme(ts: np.ndarray, famille: str) -> np.ndarray:
    """Vrai quand le marché est fermé (week-end), en heure de New York."""
    ny = heures_locales(ts, "America/New_York")
    jour, sec = (ny // 86400 + 3) % 7, ny % 86400              # 0 = lundi
    ouverture = 17 * 3600 if famille == "forex" else 18 * 3600
    return (jour == 5) | ((jour == 6) & (sec < ouverture)) | ((jour == 4) & (sec >= 17 * 3600))


def construire(code: str) -> dict:
    """Bougies de 5 minutes propres, écrites dans CODE.npz. Rend un petit bilan de qualité."""
    nom, m = FICHIERS[code], MARCHES[code]
    if m.famille == "crypto":
        d = pd.read_csv(BRUT / f"{nom}_5m.csv", header=None, names=["t", "o", "h", "l", "c"])
        d.index = d.pop("t") // 1000
    else:
        d = _lire_histdata(nom)
    brutes = len(d)
    d = d[~d.index.duplicated(keep="last")].sort_index()
    d = d[(d > 0).all(axis=1) & np.isfinite(d).all(axis=1)]
    d = prix.regrouper(d, PAS)
    if m.famille != "crypto":
        d = d[~_ferme(d.index.to_numpy(), m.famille)]
    # une bougie fausse part très loin du prix et y revient aussitôt : la voisine d'avant et celle d'après sont d'accord
    c = d["c"].to_numpy()
    ampleur = pd.Series(d["h"].to_numpy() - d["l"].to_numpy()).rolling(288, min_periods=20).median().bfill().to_numpy()
    avant, apres = np.r_[c[0], c[:-1]], np.r_[d["o"].to_numpy()[1:], c[-1]]
    milieu, accord = (avant + apres) / 2, np.abs(avant - apres)
    loin = np.maximum(d["h"].to_numpy() - milieu, milieu - d["l"].to_numpy())
    fausses = (loin > 40 * ampleur) & (accord < 2 * ampleur) & (loin > 0.004 * milieu)
    d = d[~fausses]
    d["h"], d["l"] = d.max(axis=1), d.min(axis=1)
    f = DOSSIER / f"{code}.npz"
    with open(f.with_suffix(".tmp"), "wb") as sortie:
        np.savez_compressed(sortie, ts=d.index.to_numpy("int64"), **{k: d[k].to_numpy() for k in "ohlc"})
    f.with_suffix(".tmp").replace(f)
    return {"code": code, "lignes brutes": brutes, "bougies": len(d), "fausses": int(fausses.sum()),
            "debut": int(d.index[0]), "fin": int(d.index[-1])}


# --- heures --------------------------------------------------------------------------------------------
def heures_locales(ts: np.ndarray, zone: str) -> np.ndarray:
    """Secondes depuis 1970 telles que les montre une horloge de cette zone."""
    u, inverse = np.unique(np.asarray(ts, "int64") // 3600, return_inverse=True)       # le décalage change à l'heure pile
    t = pd.DatetimeIndex(pd.to_datetime(u * 3600, unit="s", utc=True)).tz_convert(zone).tz_localize(None)
    decalage = t.as_unit("s").asi8 - u * 3600
    return np.asarray(ts, "int64") + decalage[inverse]


def en_utc(locales: np.ndarray, zone: str) -> np.ndarray:
    """Le contraire : horloge locale vers secondes UTC."""
    t = pd.DatetimeIndex(pd.to_datetime(np.asarray(locales, "int64"), unit="s")).tz_localize(
        zone, ambiguous=np.ones(len(locales), bool), nonexistent="shift_forward")
    return t.tz_convert("UTC").as_unit("s").asi8


# --- prix ------------------------------------------------------------------------------------------------
class Serie:
    """Bougies d'un marché. ts = début de bougie ; une bougie n'est connue qu'à ts + pas."""

    def __init__(self, code: str, ts, o, h, l, c, pas: int):
        self.code, self.m, self.pas = code, MARCHES[code], pas
        self.ts, self.o, self.h, self.l, self.c = ts, o, h, l, c
        self._zones: dict[str, np.ndarray] = {}
        self._ut: dict[int, Unites] = {}

    def __len__(self) -> int:
        return len(self.ts)

    def locale(self, zone: str) -> np.ndarray:
        if zone not in self._zones:
            self._zones[zone] = heures_locales(self.ts, ZONES[zone])
        return self._zones[zone]

    def jusqua(self, instant: int) -> "Serie":
        """La même série coupée : aucune bougie terminée après cet instant."""
        n = int(np.searchsorted(self.ts, instant - self.pas, "right"))
        s = Serie(self.code, self.ts[:n], self.o[:n], self.h[:n], self.l[:n], self.c[:n], self.pas)
        s._zones = {k: v[:n] for k, v in self._zones.items()}
        return s

    def unites(self, secondes: int) -> "Unites":
        if secondes not in self._ut:
            self._ut[secondes] = Unites(self, secondes)
        return self._ut[secondes]


class Unites:
    """Bougies plus longues. `fin` = instant où la bougie est terminée, donc connue.
    Journée : de 17 h à 17 h à New York (la coupure du marché), ou de minuit à minuit UTC pour les cryptos."""

    def __init__(self, s: Serie, secondes: int):
        self.secondes = secondes
        if secondes == 86400 and s.m.famille != "crypto":
            cle = (s.locale("new_york") + 7 * 3600) // 86400
        else:
            cle = s.ts // secondes
        d = np.flatnonzero(np.r_[True, cle[1:] != cle[:-1]]) if len(cle) else np.array([], int)
        f = np.r_[d[1:], len(cle)] - 1 if len(d) else d
        k = cle[d]
        if secondes == 86400 and s.m.famille != "crypto":
            self.ts, self.fin = en_utc(k * 86400 - 7 * 3600, ZONES["new_york"]), en_utc(k * 86400 + 17 * 3600, ZONES["new_york"])
        else:
            self.ts, self.fin = k * secondes, (k + 1) * secondes
        self.o, self.c = s.o[d], s.c[f]
        self.h = np.maximum.reduceat(s.h, d) if len(d) else s.h[:0]
        self.l = np.minimum.reduceat(s.l, d) if len(d) else s.l[:0]
        if len(d) and self.fin[-1] > s.ts[-1] + s.pas:          # la dernière n'est pas terminée
            for nom in ("ts", "fin", "o", "h", "l", "c"):
                setattr(self, nom, getattr(self, nom)[:-1])
        self._garde: dict = {}

    def __len__(self) -> int:
        return len(self.ts)

    def garder(self, cle, f):
        if cle not in self._garde:
            self._garde[cle] = f()
        return self._garde[cle]


_verrou, _series, _ordre = threading.Lock(), {}, []
DUREE_CACHE, GARDER = 1800, 4


def pret() -> list[str]:
    return [c for c in CODES_LABO if (DOSSIER / f"{c}.npz").exists()]


def charger(code: str, base: Base | None = None) -> Serie:
    """Série de 5 minutes complète, la plus récente possible. Garde les derniers marchés demandés en mémoire."""
    with _verrou:
        garde = _series.get(code)
        if garde and time.monotonic() - garde[0] < DUREE_CACHE:
            return garde[1]
        with np.load(DOSSIER / f"{code}.npz") as z:
            ts, v = z["ts"], {k: z[k] for k in "ohlc"}
        if base is not None:
            r = prix.bougies(base, code, int(ts[-1]) - 10 * 86400)
            neuf = r[r.index > ts[-1]]
            communs, ia, ib = np.intersect1d(ts[-4000:], r.index.to_numpy("int64"), return_indices=True)
            if len(neuf):
                # même marché, autre fournisseur (contrat à terme ou comptant) : on met le passé au niveau d'aujourd'hui
                f = float(np.median(r["c"].to_numpy()[ib] / v["c"][-4000:][ia])) if len(communs) > 50 else 1.0
                f = f if 0.95 < f < 1.05 else 1.0
                ts = np.r_[ts, neuf.index.to_numpy("int64")]
                v = {k: np.r_[v[k] * f, neuf[k].to_numpy()] for k in "ohlc"}
        s = Serie(code, ts, v["o"], v["h"], v["l"], v["c"], PAS)
        _series[code] = (time.monotonic(), s)
        if code in _ordre:
            _ordre.remove(code)
        _ordre.append(code)
        while len(_ordre) > GARDER:
            _series.pop(_ordre.pop(0), None)
        return s


# --- contexte fondamental ---------------------------------------------------------------------------------
# clé : (nom affiché, ticker Yahoo, zone de la clôture, heure où la valeur du jour est connue de tous)
EXTERNES = {
    "vix": ("Peur des actions US (VIX)", "^VIX", "new_york", 17.0),
    "dollar": ("Indice dollar (DXY)", "DX-Y.NYB", "new_york", 17.0),
    "taux10": ("Taux américain à 10 ans", "^TNX", "new_york", 17.0),
    "sp500": ("Bourse américaine (SPY, S&P 500)", "SPY", "new_york", 17.0),
    "shanghai": ("Bourse chinoise (Shanghai)", "000001.SS", "shanghai", 15.5),
    "hongkong": ("Bourse de Hong Kong (Hang Seng)", "^HSI", "hong_kong", 16.5),
    "nikkei": ("Bourse japonaise (Nikkei)", "^N225", "tokyo", 15.75),
    "dax": ("Bourse allemande (DAX)", "^GDAXI", "francfort", 18.0),
    "petrole": ("Pétrole", "CL=F", "new_york", 17.0),
    "cuivre": ("Cuivre (santé de l'industrie)", "HG=F", "new_york", 17.0),
    "credit": ("Obligations risquées US (HYG)", "HYG", "new_york", 17.0),
}
PEURS = {"vix": "Peur des actions US (VIX)", "crypto": "Peur et avidité crypto (depuis 2018)"}
COT = {"EURUSD": "099741", "GBPUSD": "096742", "USDJPY": "097741", "OR": "088691", "ARGENT": "084691", "NASDAQ": "209742",
       "BTC": "133741", "ETH": "146021",
       "AUDUSD": "232741", "NZDUSD": "112741", "USDCAD": "090741", "USDCHF": "092741", "CUIVRE": "085692", "PLATINE": "076651",
       "PETROLE": "067651", "GAZ": "023651", "SP500": "13874A", "RUSSELL": "239742", "NIKKEI": "240743", "OBLIG": "043602",
       "XRP": "176740"}
COT_INVERSE = {"USDJPY", "USDCAD", "USDCHF"}       # contrats cotés dans l'autre sens que notre marché
FERMETURES_US = [("2013-10-01", "2013-10-26"), ("2018-12-22", "2019-03-09"), ("2025-10-01", "2025-12-31")]
ANNONCES = {
    "emploi_us": "Emploi américain (NFP)", "cpi_us": "Inflation américaine (CPI)", "ppi_us": "Prix à la production US (PPI)",
    "ventes_us": "Ventes au détail US", "pib_us": "Croissance US (PIB, première estimation)",
    "chomage_us": "Inscriptions au chômage US (chaque jeudi)", "ism_industrie": "Industrie US (ISM)",
    "ism_services": "Services US (ISM)", "confiance_us": "Confiance des ménages US", "fed": "Décision de la Fed",
    "minutes_fed": "Compte rendu de la Fed", "bce": "Décision de la BCE", "zew": "Moral des investisseurs allemands (ZEW)",
    "boe": "Décision de la Banque d'Angleterre", "cpi_uk": "Inflation britannique", "pmi_chine": "Industrie chinoise (PMI)",
    "cpi_chine": "Inflation chinoise", "pib_chine": "Croissance chinoise (PIB)"}
MAJEURES = ("emploi_us", "cpi_us", "fed", "bce", "boe")


def _connu(jours: pd.DatetimeIndex, zone: str, heure: float) -> np.ndarray:
    return en_utc(jours.as_unit("s").asi8 + int(heure * 3600), ZONES[zone])


_contexte: dict[str, tuple[float, object]] = {}
_verrou_contexte = threading.RLock()


def _garder(cle: str, f, duree: float = 3 * 3600):
    with _verrou_contexte:
        if cle not in _contexte or time.monotonic() - _contexte[cle][0] > duree:
            _contexte[cle] = (time.monotonic(), f())
        return _contexte[cle][1]


def externe(cle: str) -> tuple[np.ndarray, np.ndarray]:
    """(instants où la valeur est connue, valeurs de clôture) d'un marché qui sert de baromètre."""
    def lire():
        _, ticker, zone, heure = EXTERNES[cle]
        d = prix.journalier(ticker, age_max=12 * 3600)
        t = _connu(pd.DatetimeIndex(d.index), zone, heure)
        garde = t <= min(maintenant(), prix.releve_le(ticker))       # pas de clôture provisoire
        return t[garde], d["c"].to_numpy()[garde]
    return _garder("ext_" + cle, lire)


def _fichier_web(nom: str, telecharger, age_max: int) -> list[dict]:
    """Petit fichier CSV rafraîchi de temps en temps. Si internet ne répond pas, l'ancienne copie suffit."""
    f = DOSSIER / f"{nom}.csv"
    if not f.exists() or time.time() - f.stat().st_mtime > age_max:
        try:
            lignes = telecharger()
            if len(lignes) < 20:
                raise ValueError("réponse trop courte")
            DOSSIER.mkdir(parents=True, exist_ok=True)
            with open(f.with_suffix(".tmp"), "w", newline="", encoding="utf-8") as s:
                w = csv.DictWriter(s, list(lignes[0]))
                w.writeheader()
                w.writerows(lignes)
            f.with_suffix(".tmp").replace(f)
        except (requests.RequestException, ValueError, KeyError, OSError):
            if not f.exists():
                return []
    with open(f, newline="", encoding="utf-8") as s:
        return list(csv.DictReader(s))


def peur(cle: str) -> tuple[np.ndarray, np.ndarray]:
    """Plus la valeur est haute, plus les gens ont peur. Pour l'indice crypto (0 = panique), on prend 100 moins l'indice."""
    if cle == "vix":
        return externe("vix")

    def crypto():
        def web():
            d = requests.get("https://api.alternative.me/fng/?limit=0", timeout=30).json()["data"]
            return [{"ts": int(x["timestamp"]), "valeur": int(x["value"])} for x in d][::-1]
        d = _fichier_web("peur_crypto", web, 12 * 3600)
        return np.array([int(x["ts"]) + 3600 for x in d], "int64"), np.array([100.0 - float(x["valeur"]) for x in d])
    return _garder("peur_crypto", crypto)


def fonds(code: str) -> tuple[np.ndarray, np.ndarray]:
    """Position nette des grands spéculateurs (rapport COT de la CFTC), en % des contrats ouverts. Photo du mardi,
    publiée le vendredi : on ne s'en sert qu'à partir du lundi soir. Signe retourné quand le contrat porte sur l'autre devise (COT_INVERSE)."""
    def web():
        r = requests.get("https://publicreporting.cftc.gov/resource/6dca-aqww.json", timeout=60, params={
            "$select": "report_date_as_yyyy_mm_dd as jour,noncomm_positions_long_all as achat,"
                       "noncomm_positions_short_all as vente,open_interest_all as total",
            "$where": f"cftc_contract_market_code='{COT[code]}'", "$order": "jour", "$limit": 5000})
        r.raise_for_status()
        return [{k: x[k] for k in ("jour", "achat", "vente", "total")} for x in r.json() if float(x.get("total") or 0) > 0]

    def lire():
        d = _fichier_web(f"fonds_{code}", web, 2 * 86400)
        if not d:
            return np.array([], "int64"), np.array([])
        j = pd.DatetimeIndex([x["jour"][:10] for x in d])
        v = np.array([(float(x["achat"]) - float(x["vente"])) / float(x["total"]) * 100 for x in d])
        garde = np.ones(len(j), bool)
        for a, z in FERMETURES_US:                  # administration fermée : rapports publiés avec des semaines de retard
            garde &= ~((j >= a) & (j <= z))
        t = _connu(j + pd.Timedelta(days=6), "new_york", 17.0)
        return t[garde], (v * (-1 if code in COT_INVERSE else 1))[garde]
    return _garder("fonds_" + code, lire, 24 * 3600)


def annonces(cle: str | None = None) -> pd.DataFrame:
    """Annonces passées : ts, cle, resultat, prevision, precedent, et surprise (en écarts types des surprises d'avant)."""
    def lire():
        f = DOSSIER / "annonces.csv"
        if not f.exists():
            return pd.DataFrame(columns=["ts", "cle", "resultat", "prevision", "precedent", "surprise"])
        d = pd.read_csv(f).sort_values("ts")
        ecart = d["resultat"] - d["prevision"]
        d["surprise"] = np.nan
        for k, x in ecart.groupby(d["cle"]):
            d.loc[x.index, "surprise"] = x / x.expanding(10).std().shift(1).replace(0, np.nan)
        return d
    d = _garder("annonces", lire, 24 * 3600)
    return d if cle is None else d[d["cle"] == cle]


def au_moment(t: np.ndarray, v: np.ndarray, quand: np.ndarray) -> np.ndarray:
    """Dernière valeur connue à chaque instant demandé (nan avant la première)."""
    i = np.searchsorted(t, quand, "right") - 1
    return np.where(i >= 0, v[np.maximum(i, 0)], np.nan) if len(v) else np.full(len(quand), np.nan)


def rang(v: np.ndarray, n: int) -> np.ndarray:
    """Place de chaque valeur parmi les n dernières, de 0 (la plus basse) à 100 (la plus haute)."""
    return (pd.Series(v).rolling(n, min_periods=min(n, 50)).rank(pct=True) * 100).to_numpy()


if __name__ == "__main__":
    import sys
    from .temps import texte
    for c in sys.argv[1:] or CODES_LABO:
        b = construire(c)
        print({**b, "debut": texte(b["debut"], fmt="%d/%m/%Y"), "fin": texte(b["fin"], fmt="%d/%m/%Y %H:%M")}, flush=True)
