"""Indicateurs techniques, calculés sur des bougies terminées uniquement."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import prix
from .base import Base
from .config import MARCHES
from .courtier import cout_aller_retour_r
from .temps import maintenant


def atr(df: pd.DataFrame, n: int = 14) -> float:
    """Amplitude moyenne d'une bougie, sauts compris (moyenne simple des n dernières)."""
    if len(df) < n + 1:
        return float("nan")
    avant = df["c"].shift(1)
    tr = pd.concat([df["h"] - df["l"], (df["h"] - avant).abs(), (df["l"] - avant).abs()], axis=1).max(axis=1)
    return float(tr.iloc[-n:].mean())


def rsi(c: pd.Series, n: int = 14) -> float:
    if len(c) < n + 1:
        return float("nan")
    d = c.diff().iloc[1:]
    hausse = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean().iloc[-1]
    baisse = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean().iloc[-1]
    if hausse + baisse == 0:
        return 50.0
    return float(100 * hausse / (hausse + baisse))


def journees_completes(code: str, instant: int, base: Base | None = None) -> pd.DataFrame:
    """Historique journalier sans la journée en cours."""
    if MARCHES[code].contrat:
        return _journees_contrat(code, instant, base)
    d = prix.journalier(MARCHES[code].yahoo, base=base)
    instant = min(instant, prix.releve_le(MARCHES[code].yahoo))
    aujourdhui = pd.Timestamp(instant, unit="s", tz="America/New_York").tz_localize(None).normalize()
    utc = pd.Timestamp(instant, unit="s").normalize()
    return d[d.index < min(aujourdhui, utc)]


def _journees_contrat(code: str, instant: int, base: Base) -> pd.DataFrame:
    """Contrats à terme : journées refaites avec nos bougies (écarts de contrat effacés). Pour le passé plus
    lointain, le fonds coté qui suit le même marché, mis à la même échelle."""
    b = prix.bougies(base, code, instant - 120 * 86400, instant)
    if b.empty:
        return b
    def seance(ts):                        # une séance va de 18 h à 17 h, heure de New York
        return (pd.to_datetime(ts, unit="s", utc=True).tz_convert("America/New_York") + pd.Timedelta(hours=6)).tz_localize(None).normalize()
    g = b.groupby(seance(b.index))
    d = pd.DataFrame({"o": g["o"].first(), "h": g["h"].max(), "l": g["l"].min(), "c": g["c"].last()})[g.size() >= 60]
    d = d[d.index < seance(pd.Index([instant]))[0]].iloc[1:]      # première journée souvent incomplète
    if d.empty:
        return d
    f = prix.journalier(MARCHES[code].fonds, base=base)
    f = f[f.index <= d.index[0]]
    if f.empty:
        return d
    return pd.concat([f.iloc[:-1] * (d["c"].iloc[0] / f["c"].iloc[-1]), d])


def fiche(base: Base, code: str, instant: int | None = None) -> dict | None:
    """Tout ce que le technicien voit d'un marché. None si les données manquent ou sont trop vieilles."""
    instant = instant or maintenant()
    b = prix.bougies(base, code, instant - 12 * 86400, instant)
    if len(b) < (300 if MARCHES[code].famille in ("action", "europe") else 600):      # ces bourses n'ouvrent que le jour
        return None
    h1 = prix.regrouper(b, 3600)
    if b.index[-1] + prix.PAS < h1.index[-1] + 3600:
        h1 = h1.iloc[:-1]                     # l'heure en cours n'est pas terminée
    j = journees_completes(code, instant, base)
    p = float(b["c"].iloc[-1])
    atr_h, atr_j = atr(h1), atr(j)
    if not np.isfinite([p, atr_h, atr_j]).all() or atr_h <= 0 or atr_j <= 0:
        return None
    t = b.index[-1] + prix.PAS

    def variation(secondes: int) -> float:
        avant = b["c"][b.index + prix.PAS <= t - secondes]
        return float((p / avant.iloc[-1] - 1) * 100) if len(avant) else float("nan")

    def ecart_moyenne(n: int) -> float:
        return float((p - j["c"].iloc[-n:].mean()) / atr_j) if len(j) >= n else float("nan")

    j20, jour = j.iloc[-20:], b[b.index >= t - 86400]
    haut20 = max(float(j20["h"].max()), float(jour["h"].max()))
    bas20 = min(float(j20["l"].min()), float(jour["l"].min()))
    f = {
        "prix": p, "prix_ts": int(t), "atr_h1": atr_h, "atr_j1": atr_j,
        "var_1h": variation(3600), "var_4h": variation(4 * 3600), "var_24h": variation(86400),
        "var_5j": float((p / j["c"].iloc[-5] - 1) * 100), "var_20j": float((p / j["c"].iloc[-20] - 1) * 100),
        "rsi_h1": rsi(h1["c"]), "rsi_j1": rsi(j["c"].iloc[-120:]),
        "ecart_m20": ecart_moyenne(20), "ecart_m50": ecart_moyenne(50), "ecart_m200": ecart_moyenne(200),
        "place_20j": float((p - bas20) / (haut20 - bas20) * 100) if haut20 > bas20 else 50.0,
        "haut_24h": float(jour["h"].max()), "bas_24h": float(jour["l"].min()),
        "haut_20j": haut20, "bas_20j": bas20,
        "cout_r_intraday": cout_aller_retour_r(MARCHES[code], p, 1.5 * atr_h),
        "cout_r_swing": cout_aller_retour_r(MARCHES[code], p, 1.5 * atr_j),
    }
    return f


def arrondir(f: dict, decimales: int) -> dict:
    prix_bruts = {"prix", "atr_h1", "atr_j1", "haut_24h", "bas_24h", "haut_20j", "bas_20j"}
    return {k: (v if isinstance(v, int) else round(v, decimales if k in prix_bruts else 2))
            for k, v in f.items()}
