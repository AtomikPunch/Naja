"""Laboratoire : le moteur rapide contre le courtier, et l'interdiction de voir le futur. Sans internet ni historique."""
import numpy as np
import pandas as pd
import pytest

from essaim import backtest as B
from essaim import courtier, historique as H, strategies as S
from essaim.config import MARCHES

DEPART = int(pd.Timestamp("2019-01-07", tz="UTC").timestamp())


def fabriquer(code="EURUSD", jours=200, graine=1, depart=DEPART):
    """Marché inventé : marche au hasard avec des périodes calmes et agitées, fermé le week-end."""
    g = np.random.default_rng(graine)
    ts = np.arange(depart, depart + jours * 86400, 300, dtype="int64")
    if MARCHES[code].famille != "crypto":
        ts = ts[~H._ferme(ts, MARCHES[code].famille)]
    vol = 4e-4 * np.exp(.6 * np.sin(np.arange(len(ts)) / 900) + .3 * g.standard_normal(len(ts)))
    base = {"EURUSD": 1.1, "OR": 1800., "BTC": 30000.}.get(code, 100.)
    c = base * np.exp(np.cumsum(vol * g.standard_normal(len(ts))))
    o = np.r_[base, c[:-1]] * (1 + 1e-4 * g.standard_normal(len(ts)))
    h = np.maximum(o, c) * (1 + vol * g.random(len(ts)))
    l = np.minimum(o, c) * (1 - vol * g.random(len(ts)))
    return H.Serie(code, ts, o, h, l, c, 300)


@pytest.fixture(autouse=True)
def contexte(monkeypatch):
    """Baromètres, fonds et annonces inventés, pour ne rien télécharger."""
    def suite(graine, pas, n):
        t = DEPART - 900 * 86400 + np.arange(n, dtype="int64") * pas + 61200
        return t, 20 * np.exp(np.cumsum(.03 * np.random.default_rng(graine).standard_normal(n)))
    monkeypatch.setattr(H, "externe", lambda k: suite(sum(map(ord, k)), 86400, 1300))
    monkeypatch.setattr(H, "peur", lambda k: suite(5, 86400, 1300))
    monkeypatch.setattr(H, "fonds", lambda k: suite(6, 7 * 86400, 180))
    t = DEPART + np.arange(0, 400) * 43200 + 48600
    g = np.random.default_rng(8)
    a = pd.DataFrame({"ts": t, "cle": [list(H.ANNONCES)[k % len(H.ANNONCES)] for k in range(400)], "surprise": g.standard_normal(400)})
    monkeypatch.setattr(H, "annonces", lambda cle=None: a if cle is None else a[a["cle"] == cle])


def config(**k):
    c = {"marche": "EURUSD", "ut": "1h", "entree": {"type": "hasard", "p": {}}, "filtres": {}, "sortie": {}}
    return B.valider(c | k)


@pytest.mark.parametrize("code", ["EURUSD", "OR", "BTC"])
@pytest.mark.parametrize("objectif,stop", [(2.0, 1.5), (.75, .6), (4.0, 3.0)])
def test_meme_resultat_que_le_courtier(code, objectif, stop):
    s = fabriquer(code, 60, graine=len(code))
    X, m = B.Marchand(s, nuit_chere=False), MARCHES[code]
    df = pd.DataFrame({k: getattr(s, k) for k in "ohlc"}, index=s.ts)
    g = np.random.default_rng(3)
    i = np.sort(g.choice(len(s) - 3000, 150, replace=False)) + 50
    sens = g.choice([-1, 1], 150)
    dist = stop * .004 * s.o[i]
    expire = s.ts[i] + g.integers(1, 120, 150) * 3600
    k = np.searchsorted(s.ts, expire)
    sortie, plein, prix, motif, r, frais = B.simuler(X, i, sens, dist, objectif, None, 0.0, k)
    for q in range(150):
        v = courtier.simuler(courtier.Plan(m, int(sens[q]), float(dist[q]), objectif, int(s.ts[i[q]]), int(expire[q])), df, 1 << 40)
        assert v.statut == "clos"
        assert v.motif == {1: "stop", 2: "objectif", 3: "temps"}[motif[q]]
        assert v.sortie_ts == s.ts[sortie[q]] + (300 if plein[q] else 0)
        assert v.sortie == pytest.approx(prix[q], rel=1e-12)
        assert v.r == pytest.approx(r[q], abs=1e-9)
        assert v.frais_r == pytest.approx(frais[q], rel=1e-2)       # le courtier les affiche calculés sur le prix frais compris
    if stop > 1:                      # plus serré, le stop des cryptos est plus petit que les frais : tout saute aussitôt
        assert len(set(motif)) >= (3 if objectif < 4 else 2)


def naif(X, i, s, dist, R, suiveur, equilibre, k):
    """Version lente et évidente, bougie par bougie, du stop suiveur et du stop remonté."""
    e = s * X.o[i] + X.demi[i] + X.gliss
    sl, sommet = e - dist, -np.inf
    for j in range(i, len(X.ts)):
        if sommet > -np.inf:
            if suiveur:
                sl = max(sl, sommet - suiveur)
            if equilibre and sommet >= e + equilibre * dist:
                sl = max(sl, e)
        ouv = s * X.o[j] - X.demi[j]
        if j > i and ouv <= sl:
            return j, ouv - X.gliss
        if j >= k:
            return j, ouv - X.gliss
        if s * (X.l[j] if s > 0 else X.h[j]) - X.demi[j] <= sl:
            return j, sl - X.gliss
        haut = s * (X.h[j] if s > 0 else X.l[j]) - X.demi[j]
        if R and haut >= e + R * dist:
            return j, e + R * dist
        sommet = max(sommet, haut)
    return len(X.ts), None


def test_stop_suiveur_et_stop_remonte():
    s = fabriquer(jours=40, graine=9)
    X, g = B.Marchand(s, nuit_chere=False), np.random.default_rng(4)
    i = np.sort(g.choice(len(s) - 2500, 120, replace=False))
    sens, dist = g.choice([-1, 1], 120), np.full(120, .004)
    k = i + g.integers(5, 2400, 120)
    for R, suiveur, eq in ((0, .003, 0), (3, None, 1.0), (5, .006, .5), (0, None, 0)):
        sv = None if suiveur is None else np.full(120, suiveur)
        sortie, _, prix, *_ = B.simuler(X, i, sens, dist, R, sv, eq, k)
        for q in range(120):
            j, v = naif(X, i[q], sens[q], dist[q], R, suiveur, eq, k[q])
            assert sortie[q] == j and prix[q] == pytest.approx(sens[q] * v, rel=1e-12)


VARIANTES = [(k, v) for k, e in S.ENTREES.items() for v in e["essais"]]


@pytest.mark.parametrize("cle,reglages", VARIANTES, ids=[f"{k}-{n}" for n, (k, _) in enumerate(VARIANTES)])
def test_aucune_strategie_ne_voit_le_futur(cle, reglages):
    """On coupe les données à trois dates : toutes les décisions prises avant doivent rester identiques."""
    ut = "1h" if "1h" in S.ENTREES[cle]["uts"] else "4h"
    if cle == "fonds":
        reglages = {**reglages, "memoire": 60, "seuil": 70}
    s = fabriquer(jours=160, graine=2)
    c = config(entree={"type": cle, "p": reglages}, ut=ut, filtres={"volatilite": {"mini": 0, "maxi": 95}, "tendance": {"jours": 10}},
               sortie={"stop_type": "creux"})
    entier = B.candidats(B.Dossier(s), {**c, "filtres": {}}, 0, None)
    filtre = B.candidats(B.Dossier(s), c, 0, None)
    if cle != "hasard":
        for fin in (70 * 86400 + 13500, 101 * 86400 + 40000, 130 * 86400 + 61500):
            instant = DEPART + fin
            for cc, tout in (({**c, "filtres": {}}, entier), (c, filtre)):
                x = B.candidats(B.Dossier(s.jusqua(instant)), cc, 0, None)
                assert len(x["t"]) and (x["t"] <= instant).all() or not (tout["t"] < instant - 86400 * 4).any()
                m = tout["X"].ts[tout["i"]] < x["X"].ts[-1]
                a = list(zip(tout["t"][m].tolist(), tout["s"][m].tolist(), np.round(tout["dist"][m], 12).tolist()))
                n = x["X"].ts[x["i"]] < x["X"].ts[-1]
                assert list(zip(x["t"][n].tolist(), x["s"][n].tolist(), np.round(x["dist"][n], 12).tolist())) == a
    assert (entier["X"].ts[entier["i"]] >= entier["t"]).all()


@pytest.mark.parametrize("cle", list(S.FILTRES))
def test_les_filtres_ne_voient_pas_le_futur(cle):
    s = fabriquer(jours=120, graine=6)
    c = config(entree={"type": "hasard", "p": {"frequence": 5}}, filtres={cle: {}})
    V = B.Dossier(s).vue("1h")
    t = V.u.fin[200:-1:7]
    sens = np.where(np.arange(len(t)) % 2, 1, -1)
    entier = np.asarray(S.FILTRES[cle]["f"](V, V.u, t, sens, c["filtres"][cle]), bool)
    assert 0 < entier.sum() < len(t) or cle in ("jours", "vix", "volatilite")
    for q in (60, 150, len(t) - 1):
        W = B.Dossier(s.jusqua(int(t[q]))).vue("1h")
        assert (np.asarray(S.FILTRES[cle]["f"](W, W.u, t[:q + 1], sens[:q + 1], c["filtres"][cle]), bool) == entier[:q + 1]).all()


def test_le_coffre_est_bien_ferme(monkeypatch):
    """La recherche ne voit aucune bougie après 2022, et l'examen aucun pari avant 2023."""
    s = fabriquer(jours=500, depart=B.COFFRE - 400 * 86400)
    monkeypatch.setattr(H, "charger", lambda code, base=None: s)
    B._dossiers.clear()
    c = config(entree={"type": "hasard", "p": {"frequence": 10}})
    assert B.dossier("EURUSD").s.ts[-1] + 300 <= B.COFFRE
    r = B.tester(c, essais=3)
    assert r["n"] > 50 and all(p["fin"] <= B.COFFRE for p in r["paris"]) and r["fin"] < B.COFFRE
    e = B.tester(c, coffre=True)
    assert e["n"] > 10 and all(p["ts"] >= B.COFFRE for p in e["paris"])
    B._dossiers.clear()


def test_un_seul_pari_a_la_fois_et_comptes_justes(monkeypatch):
    s = fabriquer(jours=300, graine=12)
    monkeypatch.setattr(H, "charger", lambda code, base=None: s)
    B._dossiers.clear()
    c = config(entree={"type": "moyennes", "p": {"rapide": 5, "lente": 12}}, sortie={"stop": 1.5, "objectif": 1.5, "duree": 20}, debut=2019)
    x, y = B.paris(B.dossier("EURUSD"), c)
    assert len(y["i"]) > 100
    assert (y["i"][1:] >= (y["sortie"] + y["plein"])[:-1]).all()
    r = B.tester(c, essais=1)
    assert r["final"] == pytest.approx(c["capital"] + sum(p["euros"] for p in r["par_annee"]), abs=.01)
    assert sum(p["n"] for p in r["par_heure"]) == sum(p["n"] for p in r["par_sens"]) == sum(r["motifs"].values()) == r["n"]
    assert sum(r["repartition"]) == r["n"] and r["moyenne"] == pytest.approx(r["brut"] - r["frais"])
    assert r["double_frais"] < r["moyenne"]
    B._dossiers.clear()


def test_le_hasard_est_reconnu_comme_hasard(monkeypatch):
    """Sur des marchés inventés sans aucune tendance, presque rien ne doit passer pour solide."""
    solides = total = 0
    for graine in range(3):
        s = fabriquer(jours=700, graine=100 + graine)
        monkeypatch.setattr(H, "charger", lambda code, base=None, s=s: s)
        B._dossiers.clear()
        for cle in ("canal", "bollinger", "rsi", "support", "moyennes", "elan", "seance", "fourchette", "liquidite"):
            c = config(entree={"type": cle, "p": {}}, frais=0, debut=2019)
            x, y = B.paris(B.dossier("EURUSD"), c)
            total += 1
            solides += B.resumer(x["X"], y)["t"] > 1.65
    B._dossiers.clear()
    assert total == 27 and solides <= 5


def test_fermeture_avant_la_nuit(monkeypatch):
    s = fabriquer(jours=100)
    c = config(entree={"type": "hasard", "p": {"frequence": 4}}, sortie={"soir": "oui", "objectif": 0, "stop": 15, "duree": 500, "inverse": "non"})
    x, y = B.paris(B.Dossier(s), c | {"debut": 2019}, False) if s.ts[-1] < B.COFFRE else None
    X = x["X"]
    assert len(y["i"]) > 30 and (X.nuit_debut[y["sortie"]] == X.nuit_debut[y["i"]]).mean() > .97      # sauf entrée juste avant la coupure


@pytest.mark.parametrize("x,mot", [
    ({"marche": "LUNE"}, "Marché"), ({"ut": "3h"}, "Unité"), ({"entree": {"type": "magie"}}, "Stratégie"),
    ({"entree": {"type": "rsi", "p": {"n": 1e9}}}, "entre"), ({"entree": {"type": "rsi", "p": {"n": "14"}}}, "nombre"),
    ({"entree": {"type": "rsi", "p": {"n": float("nan")}}}, "nombre"), ({"filtres": {"x": {}}}, "Filtre"),
    ({"entree": {"type": "moyennes", "p": {"rapide": 60, "lente": 50}}}, "rapide"), ({"ut": "1j", "entree": {"type": "seance"}}, "demande"),
    ({"filtres": {"jours": {"jours": []}}}, "jour"), ({"filtres": {"vix": {"mini": 50, "maxi": 20}}}, "minimum")])
def test_reglages_refuses(x, mot):
    with pytest.raises(B.Invalide, match=mot):
        config(**x)


def test_heure_creuse_evitee_ou_payee_cher():
    s = fabriquer(jours=60)
    d = B.Dossier(s)
    x = B.candidats(d, config(entree={"type": "hasard", "p": {"frequence": 2}}), 0, None)
    assert not x["X"].creuse[x["i"]].any() and x["X"].creuse.any()
    y = B.candidats(d, config(entree={"type": "heure", "p": {"heure": 23, "sens": "acheter"}}), 0, None)
    assert x["X"].creuse[y["i"]].mean() > .9
    chers = B.denouer(y, config())["frais"]
    normaux = B.denouer(y | {"X": B.Marchand(s, nuit_chere=False)}, config())["frais"]
    assert ((chers - normaux) * y["dist"] >= 4 * s.m.spread / 2 - 1e-12).all()


def test_barre_de_la_chance():
    assert B.seuil_chance(1) == pytest.approx(1.645, abs=.01)
    assert B.seuil_chance(1000) > B.seuil_chance(100) > 3
    a, b = config(capital=5000, risque=1), config()
    assert B.empreinte(a) == B.empreinte(b) != B.empreinte(config(ut="4h"))


def test_horloge_histdata():
    """Hiver et été, avant et après 2019 : 8 h 30 à New York doit donner la bonne heure UTC."""
    e = pd.DatetimeIndex(["2015-01-09 08:30", "2015-07-02 08:30", "2022-07-08 08:30", "2022-03-18 08:30"])
    u = H.heure_histdata(e).strftime("%H:%M").tolist()
    assert u == ["13:30", "12:30", "12:30", "13:30"]       # mars 2022 : l'Europe n'est pas encore à l'heure d'été
