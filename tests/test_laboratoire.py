"""Laboratoire : compte des essais, coffre, idées de l'IA, entraînement. Base temporaire, marché inventé, Claude simulé."""
import json
import math

import numpy as np
import pytest

from essaim import backtest as B
from essaim import historique as H, laboratoire as L
from essaim.base import Base
from essaim.config import charger as reglages
from test_labo import contexte, fabriquer  # noqa: F401  (contexte : baromètres inventés, utilisés par tous les tests)

HASARD = {"marche": "EURUSD", "ut": "1h", "entree": {"type": "hasard", "p": {"frequence": 10}}}
AVIS = {"resume": "r", "verdict": "essayer_en_fictif", "points_forts": [], "faiblesses": [], "logique": "l", "reponse": ""}


@pytest.fixture
def labo(tmp_path, monkeypatch):
    s = fabriquer(jours=900, depart=B.COFFRE - 700 * 86400)
    monkeypatch.setattr(H, "charger", lambda code, base=None: s)
    monkeypatch.setattr(H, "pret", lambda: ["EURUSD"])
    B._dossiers.clear()
    l = L.Laboratoire(Base(tmp_path / "e.db"), reglages(), tmp_path / "labo.db")
    yield l
    B._dossiers.clear()


def faire(labo, action, x=None, ecriture=True):
    code, r = L.repondre(labo, action, x or {}, ecriture)
    json.dumps(r, allow_nan=False)                   # tout doit partir en JSON strict
    return code, r


def test_les_essais_sont_comptes_une_fois(labo):
    assert faire(labo, "tester", {"config": HASARD})[1]["essais"] == 1
    assert faire(labo, "tester", {"config": HASARD})[1]["essais"] == 1       # le même réglage n'est pas un nouvel essai
    assert faire(labo, "tester", {"config": HASARD | {"capital": 500}})[1]["essais"] == 1
    assert faire(labo, "tester", {"config": HASARD | {"sens": "achat"}})[1]["essais"] == 2
    code, m = faire(labo, "carte", {"config": HASARD, "x": "sortie.stop", "y": "sortie.objectif"})
    assert code == 200 and len(m["cases"]) == len(m["x"]["valeurs"]) * len(m["y"]["valeurs"])
    assert m["essais"] == 1 + len(m["cases"])                                # le réglage de départ est déjà compté
    assert len(faire(labo, "essais", ecriture=False)[1]["lignes"]) == 2


def test_le_balayage_ne_penalise_que_ses_propres_strategies(labo):
    c = B.valider(HASARD)
    rsi = B.valider(HASARD | {"entree": {"type": "rsi", "p": {}}})
    for k in range(1, 9):
        e = B.valider(HASARD | {"sortie": {"stop": k}})
        labo.noter(e, {"n": 50, "moyenne": 0., "t": 0.}, False, balai=True)
    labo.noter(rsi, {"n": 50, "moyenne": 0., "t": 0.}, False, balai=True)
    neuve = B.valider(HASARD | {"sortie": {"stop": 1.23}})
    assert labo.nombre(B.empreinte(neuve)) == 0
    assert labo.nombre(B.empreinte(rsi)) == 8
    labo.noter(c, {"n": 50, "moyenne": 0., "t": 0.}, True)
    assert labo.nombre(B.empreinte(neuve)) == 1


def test_le_coffre_demande_un_test_et_compte_les_examens(labo):
    code, r = faire(labo, "examen", {"config": HASARD})
    assert code == 400 and "test normal" in r["erreur"]
    for rang, sens in enumerate(("deux", "achat"), 1):
        c = HASARD | {"sens": sens}
        faire(labo, "tester", {"config": c})
        code, e = faire(labo, "examen", {"config": c})
        assert code == 200 and e["rang"] == rang and e["debut"] >= B.COFFRE
        assert faire(labo, "tester", {"config": c})[1]["examen"]["rang"] == rang
    assert faire(labo, "essais", ecriture=False)[1]["examens"] == 2


def test_demandes_refusees(labo):
    for action, x in (("tester", {}), ("tester", {"config": {"marche": "OR"}}), ("tester", {"config": []}), ("carte", {"config": HASARD, "x": "a.b", "y": None}),
                      ("extrait", {"marche": "EURUSD", "ut": "1h", "ts": "0", "fin": 3}), ("balayer", {"marches": ["EURUSD"], "uts": []}), ("etudes", {}),
                      ("decider", {"id": 12}), ("avis", {"config": HASARD}), ("avis_decisions", {})):
        code, r = faire(labo, action, x)
        assert code == 400 and len(r["erreur"]) > 10, action
    assert faire(labo, "tester", {}, ecriture=False)[0] == 404               # une lecture ne peut rien lancer
    assert faire(labo, "_balayer")[0] == faire(labo, "memoire")[0] == 404


@pytest.mark.parametrize("changements,attendu", [
    ([("entree.p.n", "20")], lambda c: c["entree"]["p"]["n"] == 20),
    ([("sortie.objectif", "0"), ("sortie.suiveur", "3")], lambda c: c["sortie"]["suiveur"] == 3),
    ([("entree.type", '"macd"')], lambda c: c["entree"]["type"] == "macd"),
    ([("filtres.tendance", '{"jours": 200}')], lambda c: c["filtres"]["tendance"]["jours"] == 200),
    ([("filtres.heures.de", "9")], lambda c: c["filtres"]["heures"]["de"] == 9),
    ([("ut", '"4h"'), ("marche", '"BTC"')], lambda c: (c["ut"], c["marche"]) == ("4h", "BTC")),
    ([], None), ([("entree.p.n", "14")], None), ([("entree.p.n", "1000000")], None), ([("entree.p.magie", "3")], None), ([("risque", "50")], None),
    ([("capital", "1")], None), ([("frais", "0")], None), ([("ut", "4h")], None), ([("filtres", "{}")], None), ([("", "1")], None)])
def test_les_idees_de_l_ia_sont_verifiees(changements, attendu):
    c = B.valider(HASARD | {"entree": {"type": "rsi", "p": {}}})
    e = L.appliquer(c, [{"reglage": a, "valeur": b} for a, b in changements])
    assert (e is None) if attendu is None else attendu(e)


def test_l_ia_ne_peut_pas_valider_une_strategie_refusee(labo, monkeypatch):
    recu = {}
    monkeypatch.setattr(labo.claude, "demander", lambda agent, systeme, message, schema, delai=0: recu.update(json.loads(message)) or
                        AVIS | {"idees": [{"titre": "a", "pourquoi": "b", "changements": [{"reglage": "ut", "valeur": '"4h"'}]}]})
    faire(labo, "tester", {"config": HASARD})
    code, a = faire(labo, "avis", {"config": HASARD, "note": "n" * 9000})
    assert code == 200 and a["verdict"] == "retravailler" and a["idees"][0]["config"]["ut"] == "4h"
    assert len(recu["idee_de_l_utilisateur"]) == 1200 and recu["examen_2023_a_aujourd_hui"] == "pas encore passé"
    assert faire(labo, "tester", {"config": HASARD})[1]["avis"]["resume"] == "r"


def test_entrainement(labo):
    code, m = faire(labo, "tirer", {"marche": "EURUSD"})
    assert code == 200 and "instant" not in m and "20" + "2" not in json.dumps(m["contexte"]["jour"])
    t = labo.memoire.un("SELECT instant FROM rejeux WHERE id=?", m["id"])["instant"]
    assert m["heures"][-1][4] == m["jours"][-1][4] == 100                    # prix ramenés à 100, dernière bougie connue
    assert not any(a["resultat"] for a in m["contexte"]["annonces"] if a["dans_h"] > 0)
    code, d = faire(labo, "decider", {"id": m["id"], "sens": 1, "duree": 24, "raison": "essai"})
    assert code == 200 and d["r"] == d["achat"] and d["bilan"]["n"] == 1
    assert d["bilan"]["talent"] == pytest.approx((d["achat"] - d["vente"]) / 2)
    assert faire(labo, "decider", {"id": m["id"], "sens": -1, "duree": 24})[0] == 400       # on ne rejoue pas après avoir vu
    assert faire(labo, "decider", {"id": m["id"], "sens": 5, "duree": 24})[0] == 400
    assert d["suite"][0][1] == pytest.approx(100, abs=.2) and d["date"] == L.texte(t, fmt="%d/%m/%Y à %H h %M")


def test_dessin_coupe_au_milieu_d_une_heure():
    """20 h 30 : la bougie de 20 h est coupée en deux, rien ne manque et rien du futur ne passe."""
    s = fabriquer("BTC", 30)
    t = int(s.ts[5000]) // 3600 * 3600 + 1800
    i = int(np.searchsorted(s.ts, t))
    a, z = L.dessin(s.jusqua(t), t - 6 * 3600, t, 3600, 1), L.dessin(s, t, t + 6 * 3600, 3600, 1)
    assert len(a) == len(z) == 7
    assert a[-1][1:] == pytest.approx([s.o[i - 6], s.h[i - 6:i].max(), s.l[i - 6:i].min(), s.c[i - 1]], abs=1e-3)
    assert z[0][1:] == pytest.approx([s.o[i], s.h[i:i + 6].max(), s.l[i:i + 6].min(), s.c[i + 5]], abs=1e-3)
    assert L.dessin(s.jusqua(t), t, t + 3600, 3600, 1) == []


def test_entrainement_au_hasard_sans_talent(labo):
    g = np.random.default_rng(4)
    for _ in range(60):
        m = faire(labo, "tirer", {})[1]
        assert faire(labo, "decider", {"id": m["id"], "sens": int(g.choice([-1, 1])), "duree": int(g.choice([4, 24, 72]))})[0] == 200
    b = faire(labo, "bilan", ecriture=False)[1]
    assert b["n"] == 60 and abs(b["t"]) < 3.5 and sum(d["n"] for d in b["details"] if d["groupe"] == "Sens") == 60


def test_balayage_complet(labo, monkeypatch):
    """Toutes les stratégies passent, le témoin « hasard » n'entre pas dans le classement."""
    labo._stop, labo.balai = False, {"etat": "en cours", "fait": 0, "total": 0, "debut": 0, "lignes": []}
    lot = [("EURUSD", "1h", e["cle"], e["essais"][0], "standard") for e in L.S.ENTREES.values() if "1h" in e["uts"]]
    labo._balayer(lot)
    code, r = faire(labo, "avancement", ecriture=False)
    assert r["etat"] == "fini" and r["fait"] == len(lot) and sum(r["histo"]) == r["juges"] > 10
    assert not any(q["config"]["entree"]["type"] == "hasard" for q in r["meilleures"])
    assert all(math.isfinite(q["t"]) for q in r["meilleures"])
    labo.balai = {"etat": "repos"}
    assert faire(labo, "avancement", ecriture=False)[1]["juges"] == r["juges"]             # gardé après un redémarrage
