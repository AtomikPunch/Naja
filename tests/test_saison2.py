"""Tests de la saison 2 : marchés, conseil à six étages, duels, coach, alertes, MCP. Sans internet ni Claude."""
import json
import re

import numpy as np
import pandas as pd
import pytest

from test_essaim import (EUR, FICHE, OR, T0, FauxClaude, base, changement, juger, ny, orchestre, poser_bougies, poser_trade,  # noqa: F401
                         pos, prop, reglages, serie)

from essaim import agents, analyses, apprentissage, arene, claude, coach, contrats, orchestre as module, prix, risque, sources, temps
from essaim.base import Base
from essaim.config import ACTIONS, CODES, CODES_LABO, MARCHES, Reglages, charger

PARI = prop(j_ai_tort_si="x")


def marche_hasard(n, graine=1, depart=100.0, pas=0.1):
    """n bougies de 5 minutes, au hasard, qui finissent à T0."""
    c = depart + np.cumsum(np.random.default_rng(graine).normal(0, pas, n))
    o = np.r_[depart, c[:-1]]
    return pd.DataFrame({"o": o, "h": np.maximum(o, c) + pas, "l": np.minimum(o, c) - pas, "c": c}, index=T0 - 300 * np.arange(n, 0, -1))


# --- marchés ------------------------------------------------------------------------------------------
def test_chaque_marche_a_une_specialiste_et_une_seule():
    assert sorted(c for s in agents.SPECIALISTES for c in agents.AGENTS[s].marches) == sorted(CODES)
    assert len(CODES) == 32 and CODES[:8] == CODES_LABO and len(agents.AGENTS) == 28


def test_frais_de_la_saison_1_inchanges():
    """Les huit marchés d'origine gardent leurs frais : les deux saisons restent comparables."""
    vus = {c: (MARCHES[c].spread, MARCHES[c].frais_pct, MARCHES[c].nuit_achat, MARCHES[c].nuit_vente) for c in CODES_LABO}
    assert vus == {"EURUSD": (0.00008, 0, 0.035, 0.010), "GBPUSD": (0.00012, 0, 0.015, 0.015), "USDJPY": (0.010, 0, 0.010, 0.045),
                   "OR": (0.40, 0, 0.070, 0.010), "ARGENT": (0.030, 0, 0.070, 0.010), "NASDAQ": (1.5, 0, 0.070, 0.010),
                   "BTC": (0, 0.0012, 0.0, 0.10), "ETH": (0, 0.0012, 0.0, 0.10)}


@pytest.mark.parametrize("code,quand,attendu", [
    ("SP500", "2026-12-14 16:59", "ESZ26.CME"), ("SP500", "2026-12-14 17:00", "ESH27.CME"),
    ("NIKKEI", "2026-12-06 12:00", "NKDZ26.CME"), ("NIKKEI", "2026-12-07 17:00", "NKDH27.CME"),      # échéance le vendredi 11
    ("PETROLE", "2026-12-11 16:59", "CLF27.NYM"), ("PETROLE", "2026-12-11 17:00", "CLG27.NYM"),      # le 12 est un samedi
    ("GAZ", "2026-12-18 16:59", "NGF27.NYM"), ("GAZ", "2026-12-18 17:00", "NGG27.NYM"),
    ("OBLIG", "2026-11-24 17:00", "ZNH27.CBT"), ("CUIVRE", "2026-12-18 12:00", "HGH27.CMX"), ("PLATINE", "2026-12-18 12:00", "PLF27.NYM")])
def test_contrats_de_la_saison_2(code, quand, attendu):
    t = ny(quand)
    assert contrats.segments(MARCHES[code].contrat, t, t + 60)[0][0] == attendu


@pytest.mark.parametrize("code,quand,ouvert", [
    ("NVDA", "2026-12-18 09:29", False), ("NVDA", "2026-12-18 09:30", True), ("NVDA", "2026-12-18 16:00", False),
    ("NVDA", "2026-12-19 12:00", False), ("DAX", "2026-12-18 02:59", False), ("DAX", "2026-12-18 03:00", True),
    ("DAX", "2026-12-18 11:30", False), ("CAC40", "2026-12-20 04:00", False), ("SOL", "2026-12-20 04:00", True),
    ("PETROLE", "2026-12-18 17:05", False), ("GAZ", "2026-12-15 17:30", False), ("AUDUSD", "2026-12-15 17:30", True)])
def test_horaires_de_la_saison_2(code, quand, ouvert):
    assert temps.est_ouvert(code, ny(quand)) is ouvert


def test_un_pari_du_jour_finit_avant_la_cloture(reglages):
    f, t = {"prix": 180.0, "atr_h1": 1.5, "atr_j1": 5.0}, ny("2026-12-18 10:00")
    p = risque.preparer(prop(marche="NVDA", horizon="intraday"), f, t, [], reglages)
    assert temps.texte(p["expire"], fmt="%H:%M") == "21:45"                  # la journée de l'Essaim finit avant Wall Street
    p = risque.preparer(prop(marche="DAX", horizon="intraday"), f, ny("2026-12-18 05:00"), [], reglages)
    assert temps.texte(p["expire"], fmt="%H:%M") == "17:20"


def test_resultats_d_entreprise_bloquent_la_bonne_action(reglages):
    ev, f = [{"impact": "High", "devise": "NVDA", "ts": T0 + 4 * 3600, "titre": "Résultats"}], {"prix": 180.0, "atr_h1": 1.5, "atr_j1": 5.0}
    t = T0 + 4 * 3600 - 600
    assert "rouge" in juger(reglages, p=prop(marche="NVDA"), evs=ev, fiche=f, instant=t)
    assert juger(reglages, p=prop(marche="AAPL"), evs=ev, fiche=f, instant=t) is None


# --- risque ---------------------------------------------------------------------------------------------
def test_deux_marches_qui_bougent_ensemble_comptent_comme_un(reglages):
    corr = pd.DataFrame([[1, 0.9], [0.9, 1]], index=["SP500", "DAX"], columns=["SP500", "DAX"])
    cas = lambda sens: risque.interdit(MARCHES["DAX"], sens, {"arret": None, "calendrier_ok": True, "trades_jour": 0},  # noqa: E731
                                       [pos("SP500", 1)], ny("2026-12-15 07:00"), [], reglages, corr)
    assert "corrélation" in cas(1) and cas(-1) is None
    corr.loc["SP500", "DAX"] = corr.loc["DAX", "SP500"] = -0.9
    assert cas(1) is None and "corrélation" in cas(-1)


@pytest.mark.parametrize("gardent,chances,attendu", [
    ((1, 1, 1), (50, 50, 50), None), ((1, 1, 0), (49, 55, 10), None), ((1, 0, 0), (60, 60, 60), "1 voix"),
    ((1, 1, 1), (46, 46, 46), None), ((1, 1, 1), (42, 42, 42), "trop faible"), ((1, 1), (50, 50), None), ((1,), (90,), "moins de deux")])
def test_jury(gardent, chances, attendu):
    v = [{"garder": bool(g), "proba_succes": c, "motif": "m"} for g, c in zip(gardent, chances)]
    hasard = {"gagnant_pct": 46.0, "gain_moyen_r": 0.94, "perte_moyenne_r": 0.8}              # un pari au hasard y perd juste les frais
    refus, chance, gain = risque.jury(v, hasard, 0.05)
    assert refus is None if attendu is None else attendu in refus
    assert risque.esperance(50, hasard, 0.05) == pytest.approx(0.02)


def test_pari_au_hasard(base):  # noqa: F811
    """Sur un marché sans aucune tendance, la forme du pari décide de tout : objectif lointain, rarement atteint."""
    poser_bougies(base, marche_hasard(75 * 288, 3, 1000, 0.5), "BTC")
    pres, loin = (analyses.au_hasard(base, "BTC", 0.01, r, 5 * 86400, T0) for r in (1.0, 3.0))
    assert pres["objectif_pct"] > 1.5 * loin["objectif_pct"] > 5 and loin["gain_moyen_r"] > pres["gain_moyen_r"]
    for x in (pres, loin):
        p = x["gagnant_pct"] / 100
        assert p * x["gain_moyen_r"] - (1 - p) * x["perte_moyenne_r"] == pytest.approx(0, abs=0.08)      # sans frais, le hasard ne gagne rien
        assert x["objectif_pct"] + x["stop_pct"] <= 100.1
    assert analyses.au_hasard(base, "BTC", 0.002, 2.0, 5 * 3600, T0)["stop_pct"] > 30
    assert analyses.au_hasard(base, "OR", 0.01, 2.0, 86400, T0) is None                              # aucun prix : pas de chiffre inventé


def test_fusion_des_stratèges():
    f = {c: {} for c in ("OR", "EURUSD", "BTC", "DAX")}
    p = lambda *x: {"propositions": [prop(marche=m, sens=s, conviction=c) for m, s, c in x], "pourquoi_pas_plus": ""}  # noqa: E731
    props, ecartes = module.fusionner({
        "suiveuse": p(("OR", "achat", 60), ("BTC", "achat", 80)), "contraire": p(("OR", "achat", 70), ("EURUSD", "achat", 60)),
        "evenement": p(("EURUSD", "vente", 90), ("DAX", "achat", 90), ("GAZ", "achat", 90))}, f, {("DAX", 1): "marché fermé"})
    assert [(x["marche"], x["auteurs"], x["conviction"]) for x in props] == [("OR", ["suiveuse", "contraire"], 70), ("BTC", ["suiveuse"], 80)]
    assert any("contredisent" in x for x in ecartes) and any("marché fermé" in x for x in ecartes)


# --- analyses ---------------------------------------------------------------------------------------------
def test_ressemblances_ne_voient_pas_le_futur():
    c = 100 * np.exp(np.cumsum(np.random.default_rng(4).normal(0, 0.01, 1500)))
    a = analyses.ressemblances(c[:1200])
    assert a and a == analyses.ressemblances(c[:1200].copy())
    # les journées dont la suite n'est pas connue ne servent pas : changer le dernier prix ne change que la comparaison
    assert a["cas"] == analyses.VOISINS and 0 <= a["j1"]["hausses_pct"] <= 100
    assert analyses.ressemblances(c[:700]) is None


def test_ressemblances_reconnaissent_une_regle():
    """Un marché fabriqué où une forte baisse est toujours suivie d'une hausse : l'outil doit le voir."""
    g, r = np.random.default_rng(5), []
    for _ in range(3000):
        r.append(0.02 if r and r[-1] < -0.015 else g.normal(0, 0.01))
    c = 100 * np.exp(np.cumsum(r))
    i = next(k for k in range(2900, 3000) if r[k] < -0.025)
    s = analyses.ressemblances(c[:i + 1])
    assert s["j1"]["hausses_pct"] > s["j1"]["habituel_pct"] + 20 and s["j1"]["ecart_a_l_habitude_t"] > 3


def test_correlations_et_paires_decalees(base):
    a = marche_hasard(9000, 1)
    poser_bougies(base, a, "SP500")
    poser_bougies(base, a * 2, "NASDAQ")
    poser_bougies(base, marche_hasard(9000, 2), "GAZ")
    c = analyses.correlations(base, ["SP500", "NASDAQ", "GAZ"], T0)
    assert c.at["SP500", "NASDAQ"] > 0.99 and abs(c.at["SP500", "GAZ"]) < 0.3
    f = {"SP500": {"var_24h": 1.0, "prix": 100, "atr_j1": 1}, "NASDAQ": {"var_24h": -1.0, "prix": 200, "atr_j1": 2}, "GAZ": {"var_24h": 0.0, "prix": 1, "atr_j1": 1}}
    x = analyses.liens(c, f)
    assert x["decales"][0]["decalage_atr"] == pytest.approx(2.0) and len(x["plus_lies"]) == 1


# --- le conseil -----------------------------------------------------------------------------------------------
@pytest.fixture
def large(orchestre, monkeypatch):  # noqa: F811
    """Un conseil où deux spécialistes ont un marché ouvert : il y a donc un débat."""
    fiche = {k: 1.0 for k in ("var_1h", "var_24h", "var_5j")}
    monkeypatch.setattr(orchestre, "fiches", lambda: {"OR": fiche | FICHE, "BTC": fiche | {"prix": 85000.0, "atr_h1": 600.0, "atr_j1": 3000.0}})
    return orchestre


def test_les_agents_se_parlent(large):
    large.claude = FauxClaude(large.base, PARI)
    assert large.conseil("test")["etat"] == "terminé"
    m = large.base.un("SELECT * FROM messages")
    assert (m["de"], m["pour"], m["reponse"]) == ("sp_crypto", "sp_metaux", "bonne remarque")
    debat = [x[2] for x in large.claude.recus if x[0] == "sp_metaux"][1]
    assert "question de sp_crypto" in debat and "premiers avis des autres" in debat
    juge = next(x[2] for x in large.claude.recus if x[0] == "juge_preuves")
    assert "déjà dans le prix" in juge and "Spécialiste métaux" in juge          # le juge lit l'objection et le débat
    r = {x["agent"] for x in large.base.lire("SELECT agent FROM rapports")}
    assert {"sp_metaux", "sp_metaux+", "sp_crypto+", "avocat", "juge_chances", "greffiere", "suiveuse"} <= r and "gestion" not in r


def test_la_memoire_passe_d_un_conseil_a_l_autre(large, monkeypatch):
    large.claude = FauxClaude(large.base, PARI)
    large.conseil("un")
    a = large.base.lire("SELECT marche, niveau FROM alertes WHERE etat='active'")
    assert a == [{"marche": "OR", "niveau": 3800.0}]                              # l'alerte déjà franchie est refusée
    large.claude.recus.clear()
    large.conseil("deux")
    lus = {a: "".join(m for b, _, m in large.claude.recus if b == a) for a in agents.AGENTS}
    assert all("On attend l'emploi." in lus[a] for a in ("news", "sp_metaux", "suiveuse", "greffiere", "gestion"))
    assert "position est déjà ouverte" in lus["suiveuse"]                            # elle sait d'avance ce qui serait refusé
    assert large.base.un("SELECT COUNT(*) AS n FROM trades")["n"] == 1                 # le même pari n'est pas reproposé au jury
    assert large.base.un("SELECT COUNT(*) AS n FROM alertes WHERE etat='active'")["n"] == 1


def test_un_duel_n_influence_aucune_decision(large):
    n = apprentissage.ouvrir_duel(large.base, "news", "NOUVELLE FAÇON", "r")
    assert apprentissage.ouvrir_duel(large.base, "news", "autre", "r") is None        # un seul duel par agent
    large.claude = FauxClaude(large.base, PARI)
    large.conseil("test")
    sys = [s for a, s, _ in large.claude.recus if a == "news"]
    assert sum("NOUVELLE FAÇON" in s for s in sys) == 1 and len(sys) == 2
    assert large.base.un("SELECT COUNT(*) AS n FROM avis WHERE agent=?", f"news~{n}")["n"] == 1
    assert not any("~" in m for a, _, m in large.claude.recus)
    assert large.base.un("SELECT voix FROM consensus WHERE marche='OR'")["voix"] == len(agents.LECTEURS) + 1


def test_details_du_pari(large):
    large.claude = FauxClaude(large.base, PARI)
    large.conseil("test")
    d = large.base.un("SELECT * FROM details")
    assert json.loads(d["auteurs"]) == ["suiveuse"] and len(json.loads(d["votes"])) == 3 and d["consensus"] == 30.0
    assert d["esperance"] == pytest.approx(risque.esperance(50, {"gain_moyen_r": 2, "perte_moyenne_r": 1}, 0.8 / 165 + 0.07 / 365 * 5 * 3700 / 165))      # frais et cinq nuits
    assert d["hasard"] == pytest.approx(33.3)                        # pas assez de prix pour le mesurer : chance théorique
    assert "au_hasard" in next(m for a, _, m in large.claude.recus if a == "juge_chances")


def test_greffiere_absente_les_paris_restent(large):
    large.claude = FauxClaude(large.base, PARI, muet=("greffiere",))
    assert large.conseil("test")["etat"] == "terminé" and large.base.un("SELECT genre FROM trades")["genre"] == "reel"


def test_reponse_mal_formee_d_une_lectrice(large, monkeypatch):
    large.claude = FauxClaude(large.base, PARI)
    vrai = large.claude.repondre
    large.claude.repondre = lambda a, m, s: {"n": 1} if a == "news" else vrai(a, m, s)
    monkeypatch.setattr("test_essaim.conforme", lambda *a: None)
    assert large.conseil("test")["etat"] == "terminé"
    assert large.base.un("SELECT COUNT(*) AS n FROM rapports WHERE agent='news'")["n"] == 0
    assert "Absentes ce tour-ci : Lectrice de presse" in next(m for a, _, m in large.claude.recus if a == "sp_metaux")


def test_sentinelle_et_alertes(orchestre, monkeypatch):  # noqa: F811
    b = orchestre.base
    poser_bougies(b, marche_hasard(400, 3, 3700, 1), "OR")
    orchestre.claude = FauxClaude(b, PARI, urgence=True)
    assert orchestre.ronde(T0).startswith("sentinelle")
    orchestre.claude.urgence = False
    assert orchestre.ronde(T0) is None
    b.ecrire("INSERT INTO alertes (conseil, ts, marche, sens, niveau, raison, expire) VALUES (1,?,'OR',1,9999,'r',?)", T0 - 3000, T0 + 9999)
    assert orchestre.alerte_franchie(T0) is None
    b.ecrire("INSERT INTO alertes (conseil, ts, marche, sens, niveau, raison, expire) VALUES (1,?,'OR',-1,9999,'r',?)", T0 - 3000, T0 + 9999)
    assert "Or franchit 9999" in orchestre.alerte_franchie(T0) and orchestre.alerte_franchie(T0) is None      # une seule fois
    assert orchestre.alerte_franchie(T0 + 10**6) is None and b.un("SELECT COUNT(*) AS n FROM alertes WHERE etat='active'")["n"] == 0


def test_cadence_ralentie_apres_un_quota(orchestre):  # noqa: F811
    normal = orchestre._cadence()
    for quotas, facteur in (([T0 - 3600], 2), ([T0 - 86400, T0 - 3600], 3), ([T0 - k * 20000 for k in range(9)], 4), ([T0 - 4 * 86400], 1)):
        orchestre.base.fixer_meta("quotas", quotas)
        assert orchestre._cadence() == facteur * normal
    c = claude.Claude(orchestre.base, orchestre.reglages)
    orchestre.base.fixer_meta("quotas", [])
    for _ in range(3):
        c._echec("You've hit your session limit")
    assert len(orchestre.base.meta("quotas")) == 1                       # trois agents, une seule panne


def test_urgences_limitees(orchestre):  # noqa: F811
    b = orchestre.base
    poser_bougies(b, serie((1, 1, 1, 1), debut=T0 - 600), "OR")
    b.ecrire("INSERT INTO evenements VALUES ('a',?,'USD','Emploi','High','','')", T0 - 500)
    b.ecrire("INSERT INTO conseils (ts, declencheur) VALUES (?, 'x')", T0 - 700)
    assert "Emploi" in orchestre.raison_de_reunir(T0)
    b.ecrire_lot("INSERT INTO conseils (ts, declencheur) VALUES (?, 'alerte')", [(T0 - 5000 - i,) for i in range(module.URGENCES_MAX)])
    assert orchestre.raison_de_reunir(T0) is None


# --- coach et apprentissage ------------------------------------------------------------------------------------
def poser_avis(base, agent, scores, conseil=1, ts=T0, marche="OR", atr=10.0, confiance=None):  # noqa: F811
    base.ecrire_lot("INSERT INTO avis (conseil, agent, marche, ts, score, confiance, atr) VALUES (?,?,?,?,?,?,?)",
                    [(conseil + i, agent, marche, ts + i * 60, s, confiance or 20 + i % 60, atr) for i, s in enumerate(scores)])


def test_defauts_mesures_sans_attendre_de_resultat(base):  # noqa: F811
    poser_avis(base, "news", [8, -5, 12] * 12)
    d = apprentissage.defauts(base, "news", T0 + 9999)
    assert len(d) == 1 and "minuscules" in d[0]
    poser_avis(base, "monde", [30] * 40, confiance=50)
    assert len(apprentissage.defauts(base, "monde", T0 + 9999)) == 2                     # toujours le même sens, confiance figée
    poser_avis(base, "historien", [20, -22, 25] * 12)
    assert "collés au minimum" in apprentissage.defauts(base, "historien", T0 + 9999)[0]
    poser_avis(base, "banques", [30, -30, 0, 45] * 12)
    assert apprentissage.defauts(base, "banques", T0 + 9999) == []
    for agent, r, mot in (("suiveuse", {"propositions": [{"conviction": 57, "stop_atr": 2}] * 2}, "conviction figée"),
                          ("juge_moment", {"1": {"garder": True, "proba_succes": 40 }}, "toujours oui")):
        for i in range(12):
            base.ecrire("INSERT INTO rapports (conseil, agent, ts, contenu) VALUES (?,?,?,?)", i, agent, T0, json.dumps(r))
        assert mot in apprentissage.defauts(base, agent, T0 + 9999)[0]


def test_coach_corrige_un_defaut_tout_de_suite(base, reglages, monkeypatch):  # noqa: F811
    monkeypatch.setattr(apprentissage, "maintenant", lambda: T0 + 9999)
    monkeypatch.setattr(coach, "maintenant", lambda: T0 + 9999)
    poser_avis(base, "news", [8, -5, 12] * 12)
    apprentissage.ouvrir_duel(base, "news", "vieille idée", "r")
    t = coach.appliquer(base, arene.Arene(base, reglages), [changement("news", "Ose 20 quand tu as un fait.")])
    assert t[0]["applique"] and "défaut" in t[0]["motif"] and agents.consigne(base, "news") == (1, "Ose 20 quand tu as un fait.")
    assert apprentissage.defauts(base, "news", T0 + 9999) == []                             # on repart à neuf avec la nouvelle consigne
    assert base.un("SELECT etat FROM duels")["etat"] == "abandonné"


def poser_duel(base, jours, neuf, ancien, pente=1.0):  # noqa: F811
    """Un marché qui monte toujours, deux consignes qui donnent leur avis quatre fois par jour."""
    n = (jours + 3) * 288
    c = 100 + pente * np.arange(n) / 288 + np.random.default_rng(1).normal(0, 0.05, n)
    poser_bougies(base, pd.DataFrame({"o": c, "h": c + .1, "l": c - .1, "c": c}, index=T0 + 300 * np.arange(n)), "BTC")
    d = base.ecrire("INSERT INTO duels (agent, ts, texte, raison) VALUES ('news',?,'neuf','r')", T0)
    for i in range(jours * 6):
        for agent, s in (("news", ancien), (f"news~{d}", neuf)):
            poser_avis(base, agent, [s + i % 7], conseil=i, ts=T0 + i * 14400, marche="BTC", atr=1.0)
    return T0 + (jours + 2) * 86400


@pytest.mark.parametrize("neuf,ancien,etat,version", [(50, -50, "gagné", 1), (-50, 50, "perdu", 0)])
def test_duel_juge_par_le_code(base, neuf, ancien, etat, version):  # noqa: F811
    fin, m = poser_duel(base, 12, neuf, ancien), apprentissage.Mesure(base)
    s = apprentissage.score_duel(m, apprentissage.duels(base)[0], fin)
    assert s["paires"] >= 60 and np.sign(s["avantage"]) == (1 if neuf > 0 else -1) and abs(s["avantage"]) == pytest.approx(1.0, abs=0.15)
    import essaim.apprentissage as a
    vrai, a.maintenant = a.maintenant, lambda: fin
    try:
        faits = coach.conclure_duels(base, m)
    finally:
        a.maintenant = vrai
    assert len(faits) == 1 and base.un("SELECT etat FROM duels")["etat"] == etat and agents.consigne(base, "news")[0] == version


def test_duel_pas_juge_trop_tot(base):  # noqa: F811
    fin = poser_duel(base, 3, 50, -50)
    assert apprentissage.juger_duels(base, apprentissage.Mesure(base), fin) == []


def test_poids_prudents():
    assert apprentissage.poids({"nets": 0, "justes": 0.0}) == 1.0
    assert 1.0 < apprentissage.poids({"nets": 10, "justes": 1.0}) < apprentissage.poids({"nets": 300, "justes": 0.7}) <= 1.5
    assert apprentissage.poids({"nets": 500, "justes": 0.2}) == 0.5


def test_consensus_prend_l_avis_d_apres_debat():
    avis = lambda s, c=100: {"avis": [{"marche": "OR", "score": s, "confiance": c}]}  # noqa: E731
    r = {"news": avis(-30), "sp_metaux": avis(-60), "sp_metaux+": avis(60), "monde": avis(0)}
    c = apprentissage.consensus(r, {}, ["OR", "BTC"])
    assert c == {"OR": {"valeur": 30.0, "accord": 0.6, "voix": 2}}                     # (60 x 2 - 30) / 3 ; un score nul ne pèse pas
    assert apprentissage.consensus(r, {"news": 1.5}, ["OR"])["OR"]["valeur"] < 30


def test_autopsie_et_lecons(orchestre, monkeypatch):  # noqa: F811
    b = orchestre.base
    b.ecrire("UPDATE evenements SET ts=ts")
    poser_trade(b, ts=T0 - 7200, expire=T0 - 1800)
    poser_bougies(b, serie(*[(100, 103, 98, 101)] * 26, debut=T0 - 7500), "OR")
    monkeypatch.setattr(arene, "maintenant", lambda: T0)
    orchestre.claude = FauxClaude(b, PARI)
    assert orchestre.autopsier() == 1 and orchestre.autopsier() == 0                         # jamais deux fois le même pari
    assert b.un("SELECT cause FROM autopsies")["cause"] == "hasard" and "rien à changer" in apprentissage.lecons(b)
    dossier = next(m for a, _, m in orchestre.claude.recus if a == "legiste")
    assert "meilleur_moment_r" in dossier


def test_revue_complete(orchestre, monkeypatch):  # noqa: F811
    b = orchestre.base
    orchestre.claude = FauxClaude(b, PARI)
    for m in (arene, coach, apprentissage):
        monkeypatch.setattr(m, "maintenant", lambda: T0)
    orchestre.conseil("test")
    poser_trade(b, ts=T0 - 7200, expire=T0 - 1800, genre="fantome", refus="jury : 0 voix")
    poser_bougies(b, serie(*[(100, 103, 98, 101)] * 26, debut=T0 - 7500), "OR")
    r = coach.revue(orchestre.claude, arene.Arene(b, orchestre.reglages), orchestre.mesure)
    assert r["changements"][0]["applique"] and "duel" in r["changements"][0]["motif"]
    assert coach.cahier(b) == "Ne pas entrer au plus bas (2 cas)." and b.un("SELECT agent FROM duels")["agent"] == "sp_metaux"
    orchestre.claude.recus.clear()
    orchestre.claude.p = prop(marche="OR", sens="vente", j_ai_tort_si="x")
    b.ecrire("DELETE FROM trades")
    orchestre.conseil("test")
    assert "Ne pas entrer au plus bas" in next(m for a, _, m in orchestre.claude.recus if a == "suiveuse")


def test_creneaux_de_la_coach(orchestre):  # noqa: F811
    paris = lambda h: int(pd.Timestamp(f"2026-12-18 {h}", tz="Europe/Paris").timestamp())  # noqa: E731
    assert orchestre.creneau_coach(paris("09:00")) is None
    assert orchestre.creneau_coach(paris("14:00")) == "2026-12-18 13:00"
    orchestre.base.fixer_meta("coach_creneau", "2026-12-18 13:00")
    assert orchestre.creneau_coach(paris("21:00")) is None and orchestre.creneau_coach(paris("22:30")) == "2026-12-18 22:15"


# --- Claude -------------------------------------------------------------------------------------------------------
def test_deconnexion_puis_reprise_automatique(base, reglages):  # noqa: F811
    c = claude.Claude(base, reglages)
    c.exe = "claude"
    for _ in range(5):
        c._echec("Failed to authenticate: OAuth session expired and could not be refreshed")
    assert "/login" in c.empechement() and c.pause_jusqua() - temps.maintenant() <= claude.PAUSE_CONNEXION
    assert base.un("SELECT COUNT(*) AS n FROM journal")["n"] == 1                                  # noté une seule fois


def test_deuxieme_essai_mais_pas_contre_un_quota(base, reglages, monkeypatch):  # noqa: F811
    c, essais = claude.Claude(base, reglages), []
    c.exe = "claude"
    monkeypatch.setattr(c, "_appeler", lambda *a: essais.append(1) or (_ for _ in ()).throw(claude.ClaudeIndisponible(panne)))
    for panne, n in (("réponse sans JSON", 2), ("You've hit your limit", 1)):
        essais.clear()
        with pytest.raises(claude.ClaudeIndisponible):
            c.demander("news", "", "", {}, essais=2)
        assert len(essais) == n


def test_modele_par_etage(reglages):  # noqa: F811
    assert (reglages.modele("news"), reglages.modele("news~3"), reglages.modele("sp_crypto"), reglages.modele("juge_moment"),
            reglages.modele("sentinelle"), reglages.modele("legiste"), reglages.modele("analyste")) == (
        "sonnet", "sonnet", "sonnet", "opus", "haiku", "sonnet", "opus")


# --- saisons ----------------------------------------------------------------------------------------------------------
def test_une_base_par_saison():
    brut = charger().brut
    nom = lambda n: Reglages(brut | {"general": brut["general"] | {"saison": n}}).chemin_base.name  # noqa: E731
    assert [nom(1), nom(2), nom(3)] == ["essaim.db", "saison2.db", "saison3.db"] and charger().saison == 2


def test_les_derniers_paris_de_la_saison_1_vont_au_bout(tmp_path, base, reglages, monkeypatch):  # noqa: F811
    vieille, demandes = Base(tmp_path / "essaim.db"), []
    vieille.fixer_meta("depart", T0 - 86400)
    poser_trade(vieille, ts=T0)
    poser_trade(vieille, ts=T0 - 7200, expire=T0 - 1800)
    poser_bougies(vieille, serie(*[(100, 103, 98, 101)] * 30, debut=T0 - 7500), "OR")
    monkeypatch.setattr(prix, "mettre_a_jour", lambda b, codes=None: demandes.append((b, codes)))
    monkeypatch.setattr(arene, "maintenant", lambda: T0 + 1800)
    o = module.Orchestre(base, reglages, archive=vieille)
    avant = vieille.lire("SELECT * FROM trades")
    o.suivre_archive()
    a = base.meta("archive")
    assert (a["paris"], a["ouverts"], a["finis"]) == (2, 1, 1) and demandes == [(vieille, ["OR"])]
    assert vieille.lire("SELECT * FROM trades") == avant and base.un("SELECT COUNT(*) AS n FROM trades")["n"] == 0


def test_sources_par_theme():
    pour = lambda a: sources.sources_du_theme(set(agents.AGENTS[a].themes))  # noqa: E731
    for a in agents.AGENTS.values():
        if a.themes:
            assert len(pour(a.code)) >= 2, a.code
            re.compile(a.mots)


def test_reponse_nettoyee():
    s = agents.SCHEMAS["technicien"]
    avis = {"marche": "OR", "score": 250, "confiance": 50, "pourquoi": "p"}
    r = agents.nettoyer(s, {"synthese": "s", "avis": [avis, avis | {"marche": "LUNE"}, "n'importe quoi"], "autre": 1})
    assert r == {"synthese": "s", "avis": [avis | {"score": 100}]}
    for faux in ({"avis": []}, {"synthese": 3, "avis": []}, []):
        with pytest.raises(ValueError):
            agents.nettoyer(s, faux)


def test_agent_sans_tiret_long():
    textes = agents.REGLES + coach.ROLE + "".join(a.role for a in agents.AGENTS.values())
    assert "\u2014" not in textes and "\u2013" not in textes
