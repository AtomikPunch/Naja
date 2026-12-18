"""Le socle : la poche long terme, sans Claude et sans décision humaine.

Règles reprises de l'étude v1 de MakeNoMistakes, choisies sur 2006-2019 puis testées UNE fois sur 2020-2026.
Réécrites ici de zéro pour servir de contre-vérification, et comptées en euros.

75 % en ETF, trois tiers égaux, décidés en fin de mois :
  - VAA : si actions US, pays développés, émergents et obligations montent tous, prendre le plus fort ;
    sinon se réfugier dans la meilleure obligation.
  - Tendance : 13 classes d'actifs, chacune gardée seulement au-dessus de sa moyenne de 126 séances.
  - Permanent : un quart actions, un quart obligations longues, un quart or, un quart obligations courtes.
25 % en bitcoin, décidé chaque jour : seulement au-dessus de sa moyenne de 200 jours, dosé selon l'agitation.

Décision à la clôture, exécution à l'ouverture suivante, frais compris.
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from . import prix
from .base import Base
from .temps import NEW_YORK, en_date, maintenant

TENDANCE = ["SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "LQD", "HYG", "TIP", "GLD", "DBC", "VNQ"]
OFFENSIF, DEFENSIF = ["SPY", "EFA", "EEM", "AGG"], ["LQD", "IEF", "SHY"]
PERMANENT = ["SPY", "TLT", "GLD", "SHY"]
ETF = sorted(set(TENDANCE + OFFENSIF + DEFENSIF + PERMANENT))
PART_ETF, PART_BTC = 0.75, 0.25
FRAIS_ETF, FRAIS_BTC = 5e-4, 15e-4
BANDE = 0.02            # on ne bouge pas une ligne pour moins de 2 % du compte

NOMS = {"SPY": "Actions américaines (S&P 500)", "QQQ": "Nasdaq 100", "IWM": "Petites entreprises US",
        "EFA": "Actions pays développés", "EEM": "Actions pays émergents", "TLT": "Obligations US longues",
        "IEF": "Obligations US moyennes", "LQD": "Obligations d'entreprises", "HYG": "Obligations à haut rendement",
        "TIP": "Obligations indexées inflation", "GLD": "Or", "DBC": "Matières premières", "VNQ": "Immobilier coté US",
        "AGG": "Obligations US variées", "SHY": "Obligations US courtes", "BTC-USD": "Bitcoin"}


def derniere_cloture(instant: int) -> int:
    """Dernière fin de journée (16 h 30 à New York, marge comprise) avant cet instant."""
    d = en_date(instant, NEW_YORK)
    fin = d.replace(hour=16, minute=30, second=0, microsecond=0)
    if d < fin:
        fin = (fin - timedelta(days=1)).replace(hour=16, minute=30)
    return int(fin.timestamp())


# --- données ---------------------------------------------------------------------------------------
def charger(base: Base | None = None, instant: int | None = None) -> dict:
    """Clôtures et ouvertures des journées TERMINÉES, plus le taux sans risque et l'euro."""
    instant = instant or maintenant()
    cloture = derniere_cloture(instant)
    # un fichier téléchargé avant la dernière clôture est relu ; si c'est impossible, on ignore la journée douteuse
    h = {}
    for t in ETF:
        d = prix.journalier(t, min(6 * 3600, instant - cloture), base)
        h[t] = d.loc[:pd.Timestamp(en_date(derniere_cloture(min(instant, prix.releve_le(t))), NEW_YORK).date())]
    ouv = pd.DataFrame({t: d["o"] for t, d in h.items()})
    clo = pd.DataFrame({t: d["c"] for t, d in h.items()})
    garde = clo["SPY"].notna() & ouv["SPY"].notna()
    ouv, clo = ouv[garde], clo[garde]
    complet = clo.notna().all(axis=1)           # Yahoo publie parfois une dernière journée à trous
    while len(complet) and not complet.iloc[-1]:
        ouv, clo, complet = ouv.iloc[:-1], clo.iloc[:-1], complet.iloc[:-1]
    b = prix.journalier("BTC-USD", min(6 * 3600, instant % 86400), base)
    b = b.loc[:pd.Timestamp(min(instant, prix.releve_le("BTC-USD")), unit="s").normalize() - pd.offsets.Day(1)]
    taux = prix.journalier("^IRX", base=base)["c"] / 100
    euro = prix.journalier("EURUSD=X", base=base)["c"]
    return {"ouv": ouv, "clo": clo, "btc": b[["o", "c"]].dropna(), "taux": taux, "euro": euro}


# --- décisions --------------------------------------------------------------------------------------
def fins_de_mois(index: pd.DatetimeIndex) -> np.ndarray:
    """Dernière séance de chaque mois. La dernière ligne n'est marquée que si la prochaine séance
    tombe le mois suivant (jours ouvrés, sans connaître les fériés)."""
    suivant = list(index[1:]) + [index[-1] + pd.tseries.offsets.BDay(1)]
    return np.array([a.month != b.month for a, b in zip(index, suivant)])


def poids_etf(clo: pd.DataFrame) -> pd.DataFrame:
    """Poids visés, décidés aux fins de mois (lignes vides ailleurs). La somme peut être sous 1 : cash."""
    ret = lambda n: clo / clo.shift(n) - 1  # noqa: E731
    w = pd.DataFrame(0.0, index=clo.index, columns=clo.columns)

    score = 12 * ret(21) + 4 * ret(63) + 2 * ret(126) + ret(252)
    off, dfn = score[OFFENSIF], score[DEFENSIF]
    pret = score[OFFENSIF + DEFENSIF].notna().all(axis=1)
    beau = (off > 0).all(axis=1) & pret
    for t in OFFENSIF:
        w[t] += ((off.where(pret, -np.inf).idxmax(axis=1) == t) & beau) / 3
    for t in DEFENSIF:
        w[t] += ((dfn.where(pret, -np.inf).idxmax(axis=1) == t) & pret & ~beau) / 3

    c = clo[TENDANCE]
    present = c.notna() & c.shift(126).notna()
    haut = (c > c.rolling(126, min_periods=126).mean()) & present
    part = haut.astype(float).div(present.sum(axis=1).replace(0, np.nan), axis=0).fillna(0.0)
    w[TENDANCE] += part / 3

    for t in PERMANENT:
        w[t] += clo[t].notna() * 0.25 / 3
    w[~fins_de_mois(clo.index)] = np.nan
    return w


def poids_btc(clo: pd.Series) -> pd.Series:
    agit = np.log(clo / clo.shift(1)).rolling(20, min_periods=20).std(ddof=1) * np.sqrt(365)
    return ((clo > clo.rolling(200, min_periods=200).mean()) * (0.30 / agit).clip(upper=1)).fillna(0.0)


# --- moteur -----------------------------------------------------------------------------------------
def simuler(ouv: pd.DataFrame, clo: pd.DataFrame, poids: pd.DataFrame, debut: pd.Timestamp, frais: float,
            taux: pd.Series | None) -> tuple[pd.Series, pd.Series]:
    """Part de 1,00 $ à la clôture précédant `debut`. Rend la valeur par jour et les poids finaux tenus.

    Le premier jour, on applique la dernière décision connue ; ensuite, seulement les nouvelles."""
    O, C = ouv.to_numpy(float), clo.to_numpy(float)
    W, idx = poids.to_numpy(float), clo.index
    d0 = int(idx.searchsorted(debut))
    interet = np.zeros(len(idx))
    if taux is not None:
        t = taux.reindex(idx.union(taux.index)).ffill().reindex(idx).fillna(0.0).to_numpy()
        ecarts = np.r_[0, np.diff(idx.to_numpy()).astype("timedelta64[D]").astype(int)]
        interet = np.r_[0.0, t[:-1]] * ecarts / 365
    parts, cash, valeurs = np.zeros(C.shape[1]), 1.0, []
    decides = np.flatnonzero(~np.isnan(W).any(axis=1))
    precedentes = decides[decides < d0]
    cible = W[precedentes[-1]] if len(precedentes) else None
    for i in range(d0, len(idx)):
        if i > d0:
            cash *= 1 + interet[i]
            cible = W[i - 1] if not np.isnan(W[i - 1]).any() else None
        if cible is not None:
            px = np.where(np.isnan(O[i]), C[i - 1], O[i])
            px = np.where(np.isnan(px), 0.0, px)
            avant = float(cash + parts @ px)
            actuel = parts * px
            voulu = np.where(px > 0, cible, 0.0) * avant
            bouge = (np.abs(voulu - actuel) >= BANDE * avant) | ((voulu == 0) & (actuel > 0))
            ordre = np.where(bouge, voulu - actuel, 0.0)
            achats, ventes = ordre[ordre > 0].sum(), -ordre[ordre < 0].sum()
            dispo = cash + ventes * (1 - frais)
            if achats > 0 and achats * (1 + frais) > dispo:          # jamais à découvert
                ordre = np.where(ordre > 0, ordre * (dispo / (achats * (1 + frais))), ordre)
            cash += -ordre.sum() - np.abs(ordre).sum() * frais
            parts = parts + np.divide(ordre, px, out=np.zeros_like(px), where=px > 0)
            parts[voulu == 0] = 0.0                   # une ligne soldée l'est exactement
        c = np.where(np.isnan(C[i]), 0.0, C[i])
        valeurs.append(cash + parts @ c)
    finale = valeurs[-1] if valeurs else 1.0
    c = np.where(np.isnan(C[-1]), 0.0, C[-1])
    return pd.Series(valeurs, index=idx[d0:]), pd.Series(parts * c / finale, index=clo.columns)


def assembler(etf: pd.Series, btc: pd.Series, part: float = PART_ETF) -> pd.Series:
    """Deux poches, remises à 75/25 à chaque fin de mois."""
    idx = etf.index.union(btc.index)
    idx = idx[idx >= max(etf.index[0], btc.index[0])]
    ra = etf.reindex(etf.index.union(idx)).ffill().pct_change().reindex(idx).fillna(0.0).to_numpy()
    rb = btc.reindex(btc.index.union(idx)).ffill().pct_change().reindex(idx).fillna(0.0).to_numpy()
    # le premier jour compte depuis la valeur 1 de départ
    ra[0], rb[0] = etf.loc[:idx[0]].iloc[-1] - 1, btc.loc[:idx[0]].iloc[-1] - 1
    a, b, sortie = part, 1 - part, []
    for i in range(len(idx)):
        a, b = a * (1 + ra[i]), b * (1 + rb[i])
        total = a + b
        sortie.append(total)
        if i + 1 < len(idx) and idx[i + 1].month != idx[i].month:
            a, b = part * total, (1 - part) * total
    return pd.Series(sortie, index=idx)


def en_euros(v: pd.Series, euro: pd.Series) -> pd.Series:
    """Valeur en euros, ramenée à 1 au début."""
    e = euro.reindex(euro.index.union(v.index)).ffill().reindex(v.index)
    return v * e.iloc[0] / e


def historique(d: dict, debut: str, fin: str | None = None) -> dict:
    t0 = pd.Timestamp(debut)
    etf, w_etf = simuler(d["ouv"], d["clo"], poids_etf(d["clo"]), t0, FRAIS_ETF, d["taux"])
    b = d["btc"]
    btc, w_btc = simuler(b[["o"]], b[["c"]], poids_btc(b["c"]).to_frame(), t0, FRAIS_BTC, None)
    total = assembler(etf, btc)
    if fin:
        etf, btc, total = etf.loc[:fin], btc.loc[:fin], total.loc[:fin]
    return {"etf": etf, "btc": btc, "total": total, "poids_etf": w_etf, "poids_btc": float(w_btc.iloc[0])}


def mesures(v: pd.Series, jours_an: int | None = None) -> dict:
    """v : valeur quotidienne. Le calendrier union (ETF + crypto) compte environ 365 jours par an."""
    r = v.pct_change().dropna()
    ans = (v.index[-1] - v.index[0]).days / 365.25
    n = jours_an or len(r) / ans
    return {"par_an": float((v.iloc[-1] / v.iloc[0]) ** (1 / ans) - 1), "agitation": float(r.std() * np.sqrt(n)),
            "pire_chute": float((v / v.cummax() - 1).min()), "ans": float(ans)}


# --- en direct ----------------------------------------------------------------------------------------
def bilan(base: Base, depart: int, capital: float) -> dict:
    """Le socle fictif depuis le départ. Recalculé en entier à chaque fois : aucun état à perdre."""
    d = charger(base)
    jour = pd.Timestamp(en_date(depart, NEW_YORK).date()) + pd.Timedelta(days=1)   # premier achat : le lendemain
    poids_e, poids_b = poids_etf(d["clo"]), poids_btc(d["btc"]["c"])
    cible = {t: float(x) * PART_ETF for t, x in poids_e.dropna().iloc[-1].items() if x > 0.001}
    cible["BTC-USD"] = float(poids_b.iloc[-1]) * PART_BTC
    commence = d["clo"].index[-1] >= jour and d["btc"].index[-1] >= jour
    valeur, courbe = 1.0, []
    if commence:
        v = en_euros(historique(d, str(jour.date()))["total"], d["euro"])
        valeur, courbe = float(v.iloc[-1]), [(str(i.date()), round(float(x) * capital, 2)) for i, x in v.items()]
    lignes = [{"code": t, "nom": NOMS[t], "part": round(p, 4), "euros": round(p * capital * valeur, 2)}
              for t, p in sorted(cible.items(), key=lambda x: -x[1]) if p > 0]
    investi = sum(x["part"] for x in lignes)
    paresseux = 1.0
    if commence:                        # témoin : acheter le S&P 500 le même jour et ne plus rien faire
        o, c = d["ouv"]["SPY"].loc[jour:], d["clo"]["SPY"].loc[jour:]
        achat = float(o.iloc[0]) * (1 + FRAIS_ETF)
        e = d["euro"].reindex(d["euro"].index.union(c.index)).ffill().reindex(c.index)
        paresseux = float(c.iloc[-1] / achat * e.iloc[0] / e.iloc[-1])
    return {"valeur": valeur * capital, "paresseux": paresseux * capital, "commence": bool(commence), "courbe": courbe, "lignes": lignes,
            "cash": round(1 - investi, 4), "premier_achat": str(jour.date()), "donnees_au": str(d["clo"].index[-1].date())}
