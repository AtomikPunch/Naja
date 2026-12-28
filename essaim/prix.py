"""Prix : bougies de 5 minutes et historique journalier.

Règle de base : on n'enregistre que des bougies TERMINÉES, et on ne les modifie plus jamais (une bougie
arrivée en retard peut seulement combler un trou). Les contrats à terme de Yahoo arrivent avec une dizaine de minutes de retard : sans conséquence sur
l'équité, car un ordre n'est exécuté qu'à l'ouverture d'une bougie postérieure à la décision.
"""
from __future__ import annotations

import logging
import time

import numpy as np
import pandas as pd
import requests
import yfinance as yf

from . import contrats
from .base import Base
from .config import DONNEES, MARCHES
from .temps import maintenant

logging.getLogger("yfinance").setLevel(logging.CRITICAL)
PAS = 300
PANNE_LONGUE = 3600
AGE_SUR = 1800     # une dernière bougie plus vieille que ça est considérée comme terminée
COLS = ["o", "h", "l", "c"]
REPIT = 900        # après un échec de Yahoo, on ne redemande pas le même historique avant un quart d'heure
_echecs: dict[str, float] = {}


def nettoyer(df: pd.DataFrame, instant: int) -> pd.DataFrame:
    """Index ts (secondes UTC), colonnes o h l c. Enlève la bougie en cours et les lignes fausses."""
    if df.empty:
        return df
    df = df[COLS].astype(float)
    df = df[np.isfinite(df).all(axis=1) & (df > 0).all(axis=1)]
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df[df.index % PAS == 0]
    if df.empty:
        return df
    derniere = int(df.index[-1])
    if instant - derniere < AGE_SUR:
        df = df.iloc[:-1]
    df = df[df.index + PAS <= instant]
    df["h"] = df[COLS].max(axis=1)
    df["l"] = df[COLS].min(axis=1)
    return df


def _telecharger_5m(tickers: list[str], periode: str) -> dict[str, pd.DataFrame]:
    brut = yf.download(tickers, period=periode, interval="5m", progress=False, group_by="ticker",
                       auto_adjust=True, threads=True)
    sortie = {}
    for t in tickers:
        try:
            d = brut[t].dropna(how="any", subset=["Open", "High", "Low", "Close"])
        except KeyError:
            continue
        if d.empty:
            continue
        d = d.rename(columns={"Open": "o", "High": "h", "Low": "l", "Close": "c"})[COLS]
        d.index = en_secondes(d.index)
        sortie[t] = d
    return sortie


def _yahoo_5m(base: Base, codes: list[str], jours: int, instant: int) -> dict[str, pd.DataFrame]:
    """Bougies de Yahoo. Pour un contrat à terme : recolle les contrats successifs et note leur écart."""
    plans = {c: contrats.segments(MARCHES[c].contrat, instant - jours * 86400, instant + PAS)
             if MARCHES[c].contrat else [(MARCHES[c].yahoo, 0, 1 << 60)] for c in codes}
    recus = _telecharger_5m(sorted({t for p in plans.values() for t, _, _ in p}), f"{jours}d")
    sortie = {}
    for c, plan in plans.items():
        for (ancien, _, _), (nouveau, ts, _) in zip(plan, plan[1:]):
            _mesurer_ecart(base, c, ts, ancien, nouveau, recus)
        morceaux = [recus[t][(recus[t].index >= a) & (recus[t].index < z)] for t, a, z in plan if t in recus]
        if morceaux:
            sortie[c] = pd.concat(morceaux)
    return sortie


def _mesurer_ecart(base: Base, code: str, ts: int, ancien: str, nouveau: str, recus: dict) -> None:
    """Écart entre deux contrats juste avant le changement : médiane des dernières bougies communes."""
    if base.un("SELECT 1 AS x FROM contrats WHERE marche=? AND ts=?", code, ts):
        return
    if ancien not in recus or nouveau not in recus:
        return
    x = pd.concat([recus[ancien]["c"], recus[nouveau]["c"]], axis=1, keys=["a", "n"]).dropna()
    x = x[(x.index < ts) & (x.index >= ts - 2 * 86400)].iloc[-60:]
    if len(x) < 5:
        return
    facteur = float((x["n"] / x["a"]).median())
    bas, haut = (0.6, 1.6) if MARCHES[code].famille == "energie" else (0.9, 1.1)     # le gaz d'hiver vaut 10 à 20 % de plus
    if not bas < facteur < haut:
        base.noter(f"Écart de contrat invraisemblable pour {code} : {facteur:.3f}, ignoré", "attention")
        return
    base.ecrire("INSERT OR IGNORE INTO contrats VALUES (?,?,?,?,?)", code, ts, ancien, nouveau, facteur)
    base.corrections.append((code, ts))
    base.noter(f"{MARCHES[code].nom} : passage du contrat {ancien} à {nouveau}, écart de {(facteur - 1) * 100:+.2f} % effacé")


def en_secondes(index: pd.DatetimeIndex) -> pd.Index:
    i = index.tz_localize("UTC") if index.tz is None else index.tz_convert("UTC")
    return pd.Index(i.as_unit("s").asi8, dtype="int64")


def _binance_5m(symbole: str, depuis: int, instant: int) -> pd.DataFrame:
    lignes, debut = [], depuis * 1000
    for _ in range(40):
        r = requests.get("https://data-api.binance.vision/api/v3/klines", timeout=20,
                         params={"symbol": symbole, "interval": "5m", "startTime": debut, "limit": 1000})
        r.raise_for_status()
        lot = r.json()
        lignes += lot
        if len(lot) < 1000 or lot[-1][0] // 1000 >= instant:
            break
        debut = lot[-1][0] + 1
    df = pd.DataFrame([[x[0] // 1000, *map(float, x[1:5])] for x in lignes], columns=["ts", *COLS])
    return df.set_index("ts")


def mettre_a_jour(base: Base, codes: list[str] | None = None) -> dict[str, int]:
    """Télécharge les bougies manquantes. Rend le nombre de nouvelles bougies par marché."""
    codes = codes or list(MARCHES)
    instant = maintenant()
    recus: dict[str, pd.DataFrame] = {}
    dernier = {c: dernier_ts(base, c) for c in codes}

    for c in [c for c in codes if MARCHES[c].binance]:
        depuis = (dernier[c] + PAS) if dernier[c] else instant - 60 * 86400
        try:
            recus[c] = _binance_5m(MARCHES[c].binance, depuis, instant)
        except (requests.RequestException, ValueError, KeyError) as e:
            # Yahoo affiche un prix un peu différent : on ne mélange que si la panne dure
            if dernier[c] and instant - dernier[c] < PANNE_LONGUE:
                recus[c] = pd.DataFrame(columns=COLS)
            else:
                base.noter(f"Binance indisponible pour {c} ({type(e).__name__}), essai avec Yahoo", "attention")
    reste = [c for c in codes if c not in recus]
    longs = [c for c in reste if not dernier[c] or instant - dernier[c] > 4 * 86400]
    courts = [c for c in reste if c not in longs]
    for groupe, jours in ((longs, 60), (courts, 5)):
        if groupe:
            recus.update(_yahoo_5m(base, groupe, jours, instant))

    bilan = {}
    for c, df in recus.items():
        propre = nettoyer(df, instant)
        if dernier[c] and len(propre):
            connus = {x["ts"] for x in base.lire("SELECT ts FROM bougies WHERE marche=? AND ts>=?", c, int(propre.index[0]))}
            propre = propre[~propre.index.isin(connus)]
            if len(propre) and propre.index[0] < dernier[c]:
                base.corrections.append((c, int(propre.index[0])))
        lignes = [(c, int(ts), *map(float, r)) for ts, r in zip(propre.index, propre[COLS].to_numpy())]
        if lignes:
            base.ecrire_lot("INSERT OR IGNORE INTO bougies VALUES (?,?,?,?,?,?)", lignes)
        bilan[c] = len(lignes)
    return bilan


def dernier_ts(base: Base, code: str) -> int | None:
    return base.un("SELECT MAX(ts) AS t FROM bougies WHERE marche=?", code)["t"]


def bougies(base: Base, code: str, depuis: int = 0, jusqua: int | None = None,
            repere: int | None = None) -> pd.DataFrame:
    """Bougies 5 min dont le DÉBUT est dans [depuis, jusqua[.

    Contrats à terme : tous les prix sont exprimés dans le contrat suivi à l'instant `repere` (par défaut,
    celui de la dernière bougie rendue). Le saut au changement de contrat disparaît."""
    r = base.cx.execute("SELECT ts,o,h,l,c FROM bougies WHERE marche=? AND ts>=? AND ts<? ORDER BY ts",
                        (code, int(depuis), int(jusqua if jusqua is not None else 1 << 60))).fetchall()
    df = pd.DataFrame([tuple(x) for x in r], columns=["ts", *COLS]).set_index("ts").astype(float)
    if MARCHES[code].contrat and len(df):
        repere = int(df.index[-1]) if repere is None else repere
        for x in base.lire("SELECT ts, facteur FROM contrats WHERE marche=?", code):
            if repere < x["ts"]:
                df.loc[df.index >= x["ts"]] /= x["facteur"]
            else:
                df.loc[df.index < x["ts"]] *= x["facteur"]
    return df


def dernier_prix(base: Base, code: str) -> tuple[float, int] | None:
    """Dernière clôture connue et l'instant de cette clôture."""
    r = base.un("SELECT ts, c FROM bougies WHERE marche=? ORDER BY ts DESC LIMIT 1", code)
    return (r["c"], r["ts"] + PAS) if r else None


def age_dernier_prix(base: Base, code: str, instant: int) -> int:
    p = dernier_prix(base, code)
    return 10**9 if p is None else max(0, instant - p[1])


def regrouper(df: pd.DataFrame, secondes: int) -> pd.DataFrame:
    """Bougies plus longues, calées sur l'heure UTC."""
    if df.empty:
        return df
    g = df.groupby(df.index // secondes * secondes)
    return pd.DataFrame({"o": g["o"].first(), "h": g["h"].max(), "l": g["l"].min(), "c": g["c"].last()})


# --- historique journalier ------------------------------------------------------------------------
def journalier(ticker: str, age_max: int = 6 * 3600, base: Base | None = None) -> pd.DataFrame:
    """Historique journalier ajusté (dividendes compris), gardé en cache. Index : dates sans fuseau.
    La dernière ligne peut être une journée en cours : l'appelant doit s'en protéger."""
    f = _fichier(ticker)
    f.parent.mkdir(parents=True, exist_ok=True)
    garde = _lire_csv(f)
    recent = garde is not None and maintenant() - f.stat().st_mtime < age_max
    if recent or (garde is not None and time.monotonic() - _echecs.get(ticker, -1e12) < REPIT):
        return garde
    try:
        d = yf.Ticker(ticker).history(period="max", interval="1d", auto_adjust=True)
        d = d[["Open", "High", "Low", "Close"]].dropna(subset=["Close"])
        if len(d) < 30:
            raise ValueError("historique trop court")
        d.columns = COLS
        d.index = pd.DatetimeIndex(d.index.date)
        d = d[~d.index.duplicated(keep="last")]
        provisoire = f.with_suffix(".tmp")
        d.to_csv(provisoire, index_label="jour")
        provisoire.replace(f)
        return d
    except Exception as e:  # noqa: BLE001  (Yahoo lève des erreurs très variées)
        _echecs[ticker] = time.monotonic()
        if garde is None:
            raise
        if base:
            base.noter(f"Yahoo indisponible pour {ticker} ({type(e).__name__}) : dernier historique connu utilisé", "attention")
        return garde


def _fichier(ticker: str):
    return DONNEES / "journalier" / (ticker.replace("=", "_").replace("^", "_") + ".csv")


def releve_le(ticker: str) -> int:
    """Instant du dernier téléchargement : une journée terminée depuis est peut-être incomplète dans le fichier."""
    f = _fichier(ticker)
    return int(f.stat().st_mtime) if f.exists() else maintenant()


def _lire_csv(f) -> pd.DataFrame | None:
    """None si le fichier manque ou est abîmé (coupure de courant) : il sera téléchargé à nouveau."""
    try:
        d = pd.read_csv(f, index_col="jour", parse_dates=True)
        return d if len(d) >= 30 and list(d.columns) == COLS and isinstance(d.index, pd.DatetimeIndex) else None
    except (OSError, ValueError, KeyError):
        return None
