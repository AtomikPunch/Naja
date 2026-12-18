"""Catalogue du laboratoire : les façons d'entrer et les filtres, avec leurs réglages.

Chaque entrée rend des couples (instant de décision, sens). Une décision n'utilise que ce qui était connu à cet
instant : bougies terminées, annonces déjà publiées, clôtures étrangères déjà faites.
`D` est le dossier du marché (voir backtest.Dossier), `u` ses bougies dans l'unité de temps choisie.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import historique as H


# --- réglages -------------------------------------------------------------------------------------------
def N(cle, nom, defaut, mini, maxi, pas=1, aide=""):
    return {"cle": cle, "nom": nom, "genre": "nombre", "defaut": defaut, "min": mini, "max": maxi, "pas": pas, "aide": aide}


def C(cle, nom, defaut, options, aide=""):
    return {"cle": cle, "nom": nom, "genre": "choix", "defaut": defaut, "options": options, "aide": aide}


def J(cle, nom, defaut, aide=""):
    return {"cle": cle, "nom": nom, "genre": "jours", "defaut": defaut, "aide": aide}


ENTREES: dict[str, dict] = {}
FILTRES: dict[str, dict] = {}
COURTES = ("15m", "30m", "1h")
TOUTES = ("15m", "30m", "1h", "4h", "1j")


def entree(cle, nom, famille, aide, *reglages, uts=TOUTES, essais=()):
    def deco(f):
        ENTREES[cle] = {"cle": cle, "nom": nom, "famille": famille, "aide": aide, "reglages": list(reglages), "uts": uts,
                        "essais": [{}, *essais], "f": f}
        return f
    return deco


def filtre(cle, nom, aide, *reglages):
    def deco(f):
        FILTRES[cle] = {"cle": cle, "nom": nom, "aide": aide, "reglages": list(reglages), "f": f}
        return f
    return deco


# --- calculs communs --------------------------------------------------------------------------------------
def S(x):
    return pd.Series(x)


def moyenne(x, n, genre="simple"):
    r = S(x).ewm(span=n, adjust=False, min_periods=n) if genre == "expo" else S(x).rolling(n)
    return r.mean().to_numpy()


def avant(x, n=1):
    y = np.full(len(x), np.nan)
    if len(x) > n:
        y[n:] = x[:-n]
    return y


def plus_haut(x, n):
    return S(x).rolling(n).max().to_numpy()


def plus_bas(x, n):
    return S(x).rolling(n).min().to_numpy()


def atr(u, n=14):
    def f():
        p = np.r_[u.o[:1], u.c[:-1]]
        tr = np.maximum(u.h, p) - np.minimum(u.l, p)
        return S(tr).rolling(n).mean().to_numpy()
    return u.garder(("atr", n), f)


def rsi(u, n):
    def f():
        d = np.diff(u.c, prepend=u.c[:1])
        h = S(np.maximum(d, 0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean().to_numpy()
        b = S(np.maximum(-d, 0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean().to_numpy()
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(h + b > 0, 100 * h / (h + b), 50.0)
    return u.garder(("rsi", n), f)


def adx(u, n=14):
    def f():
        dh, db = np.diff(u.h, prepend=u.h[:1]), -np.diff(u.l, prepend=u.l[:1])
        p, m = np.where((dh > db) & (dh > 0), dh, 0.0), np.where((db > dh) & (db > 0), db, 0.0)
        lisse = lambda x: S(x).ewm(alpha=1 / n, adjust=False, min_periods=n).mean().to_numpy()  # noqa: E731
        q = np.r_[u.o[:1], u.c[:-1]]
        t = lisse(np.maximum(u.h, q) - np.minimum(u.l, q))
        with np.errstate(invalid="ignore", divide="ignore"):
            a, b = lisse(p) / t, lisse(m) / t
            return lisse(np.nan_to_num(100 * np.abs(a - b) / (a + b)))
    return u.garder(("adx", n), f)


def croise(a, b):
    """+1 quand a passe au-dessus de b, -1 quand il passe en dessous."""
    b = np.broadcast_to(b, a.shape)
    with np.errstate(invalid="ignore"):
        h = (a > b) & (avant(a) <= avant(b))
        d = (a < b) & (avant(a) >= avant(b))
    return h.astype(int) - d.astype(int)


def rendre(u, s):
    """Signal par bougie vers (instant, sens) : la décision se prend à la fin de la bougie."""
    s = np.asarray(s)
    i = np.flatnonzero(s)
    return u.fin[i], s[i].astype(int)


def pivots(u, k):
    """Sommets et creux : plus haut (ou plus bas) que les k bougies de chaque côté. Connus k bougies plus tard.
    Rend (position, position où on le sait, prix, +1 sommet / -1 creux), triés par date de connaissance."""
    def f():
        w = 2 * k + 1
        ph = S(u.h).rolling(w).max().shift(-k).to_numpy()
        pb = S(u.l).rolling(w).min().shift(-k).to_numpy()
        i, j = np.flatnonzero(u.h == ph), np.flatnonzero(u.l == pb)
        pos = np.r_[i, j]
        o = np.argsort(pos, kind="stable")
        return pos[o], pos[o] + k, np.r_[u.h[i], u.l[j]][o], np.r_[np.ones(len(i), int), -np.ones(len(j), int)][o]
    return u.garder(("pivots", k), f)


def premier_retour(u, depart, niveau, limite, sens, memoire):
    """Pour chaque zone, la première bougie après `depart` qui revient toucher `niveau`, si elle clôture du bon
    côté de `limite`. Rend un signal par bougie."""
    s = np.zeros(len(u), int)
    for a in range(0, len(depart), 20000):
        d, v, lim, q = depart[a:a + 20000], niveau[a:a + 20000], limite[a:a + 20000], sens[a:a + 20000]
        j = d[:, None] + np.arange(1, memoire + 1)
        ok = j < len(u)
        j = np.minimum(j, len(u) - 1)
        touche = np.where(q[:, None] > 0, u.l[j] <= v[:, None], u.h[j] >= v[:, None]) & ok
        vu = touche.any(1)
        k = j[np.arange(len(d)), touche.argmax(1)]
        bon = vu & (q * (u.c[k] - lim) > 0)
        s[k[bon]] = q[bon]
    return s


SUIVRE = {"suivre": "Suivre le mouvement", "contrer": "Parier sur le retour"}
DIRECTION = {"acheter": "Toujours acheter", "vendre": "Toujours vendre", "suivre": "Suivre le mouvement juste avant",
             "contrer": "Aller contre le mouvement juste avant"}
ACHAT_VENTE = {"acheter": "Acheter", "vendre": "Vendre"}


# === TECHNIQUE ===============================================================================================
@entree("moyennes", "Croisement de deux moyennes", "Tendance",
        "Achète quand la moyenne rapide passe au-dessus de la lente, vend quand elle repasse en dessous.",
        N("rapide", "Moyenne rapide", 20, 2, 200), N("lente", "Moyenne lente", 50, 5, 500),
        C("genre", "Type de moyenne", "simple", {"simple": "Simple", "expo": "Exponentielle (réagit plus vite)"}),
        essais=({"rapide": 10, "lente": 30, "genre": "expo"}, {"rapide": 50, "lente": 200}))
def _moyennes(D, u, p):
    return rendre(u, croise(moyenne(u.c, p["rapide"], p["genre"]), moyenne(u.c, p["lente"], p["genre"])))


@entree("prix_moyenne", "Prix qui traverse sa moyenne", "Tendance", "Suit le prix quand il passe d'un côté à l'autre de sa moyenne.",
        N("n", "Longueur de la moyenne", 100, 5, 500), essais=({"n": 200},))
def _prix_moyenne(D, u, p):
    return rendre(u, croise(u.c, moyenne(u.c, p["n"])))


@entree("canal", "Cassure du plus haut ou du plus bas", "Tendance",
        "Achète quand le prix clôture au-dessus du plus haut des N dernières bougies, vend sous le plus bas (canal de Donchian).",
        N("n", "Nombre de bougies", 20, 5, 400), C("mode", "Que faire", "suivre", SUIVRE),
        essais=({"n": 55}, {"n": 20, "mode": "contrer"}))
def _canal(D, u, p):
    s = croise(u.c, avant(plus_haut(u.h, p["n"]))).clip(0) + croise(u.c, avant(plus_bas(u.l, p["n"]))).clip(None, 0)
    return rendre(u, s if p["mode"] == "suivre" else -s)


@entree("supertrend", "Supertrend", "Tendance", "Une ligne suit le prix à distance. Quand le prix la traverse, la tendance a changé.",
        N("n", "Longueur de l'ATR", 10, 5, 100), N("k", "Distance en ATR", 3, 1, 10, .5), essais=({"n": 14, "k": 5},))
def _supertrend(D, u, p):
    def f():
        a, m = atr(u, p["n"]) * p["k"], (u.h + u.l) / 2
        haut, bas, c = (m + a).tolist(), (m - a).tolist(), u.c.tolist()
        s, sens, ligne_h, ligne_b = [0] * len(c), 0, float("inf"), float("-inf")
        for i in range(len(c)):
            if haut[i] != haut[i]:
                continue
            ligne_h = haut[i] if i == 0 or haut[i] < ligne_h or c[i - 1] > ligne_h else ligne_h
            ligne_b = bas[i] if i == 0 or bas[i] > ligne_b or c[i - 1] < ligne_b else ligne_b
            neuf = sens
            if sens <= 0 and c[i] > ligne_h:
                neuf = 1
            elif sens >= 0 and c[i] < ligne_b:
                neuf = -1
            if neuf != sens:
                s[i], sens = neuf if sens else 0, neuf
        return np.array(s)
    return rendre(u, u.garder(("supertrend", p["n"], p["k"]), f))


@entree("ichimoku", "Ichimoku", "Tendance", "Croisement des lignes Tenkan et Kijun, seulement si le prix est du bon côté du nuage.",
        N("court", "Tenkan", 9, 3, 60), N("moyen", "Kijun", 26, 5, 120), N("long", "Nuage", 52, 10, 250))
def _ichimoku(D, u, p):
    mi = lambda n: (plus_haut(u.h, n) + plus_bas(u.l, n)) / 2  # noqa: E731
    t, k = mi(p["court"]), mi(p["moyen"])
    a, b = avant((t + k) / 2, p["moyen"]), avant(mi(p["long"]), p["moyen"])
    s = croise(t, k)
    with np.errstate(invalid="ignore"):
        return rendre(u, np.where((s > 0) & (u.c > np.maximum(a, b)), 1, np.where((s < 0) & (u.c < np.minimum(a, b)), -1, 0)))


@entree("macd", "MACD", "Élan", "Croisement du MACD et de sa ligne de signal.",
        N("rapide", "Rapide", 12, 2, 100), N("lente", "Lente", 26, 5, 200), N("signal", "Signal", 9, 2, 50))
def _macd(D, u, p):
    m = moyenne(u.c, p["rapide"], "expo") - moyenne(u.c, p["lente"], "expo")
    return rendre(u, croise(m, S(m).ewm(span=p["signal"], adjust=False).mean().to_numpy()))


@entree("elan", "Élan (gros mouvement récent)", "Élan",
        "Mesure le mouvement des N dernières bougies. S'il est fort, on le suit ou on parie sur le retour.",
        N("n", "Nombre de bougies", 20, 2, 300), N("seuil", "Force demandée", 1.5, .25, 6, .25, "1 = mouvement habituel sur cette durée"),
        C("mode", "Que faire", "suivre", SUIVRE), essais=({"mode": "contrer"}, {"n": 100}))
def _elan(D, u, p):
    with np.errstate(invalid="ignore", divide="ignore"):
        z = (u.c - avant(u.c, p["n"])) / (atr(u, 50) * np.sqrt(p["n"]) * .7)
    s = croise(z, p["seuil"]).clip(0) + croise(z, -p["seuil"]).clip(None, 0)
    return rendre(u, s if p["mode"] == "suivre" else -s)


@entree("grosse_bougie", "Grosse bougie", "Élan", "Une bougie bien plus grande que d'habitude vient de se former.",
        N("k", "Taille en ATR", 2, .5, 8, .25), C("mode", "Que faire", "suivre", SUIVRE), essais=({"mode": "contrer"},))
def _grosse(D, u, p):
    with np.errstate(invalid="ignore"):
        s = np.sign(u.c - u.o) * (np.abs(u.c - u.o) > p["k"] * avant(atr(u)))
    return rendre(u, np.nan_to_num(s) * (1 if p["mode"] == "suivre" else -1))


@entree("bollinger", "Bandes de Bollinger", "Retour à la moyenne",
        "Deux bandes encadrent le prix. On joue le retour à l'intérieur, ou la sortie de la bande.",
        N("n", "Longueur", 20, 5, 300), N("k", "Largeur (écarts types)", 2, .5, 5, .25),
        C("mode", "Que faire", "contrer", {"contrer": "Jouer le retour dans la bande", "suivre": "Suivre la sortie de la bande"}),
        essais=({"mode": "suivre"}, {"n": 50, "k": 2.5}))
def _bollinger(D, u, p):
    m, e = moyenne(u.c, p["n"]), S(u.c).rolling(p["n"]).std().to_numpy() * p["k"]
    haut, bas = croise(u.c, m + e), croise(u.c, m - e)
    return rendre(u, bas.clip(0) + haut.clip(None, 0) if p["mode"] == "contrer" else haut.clip(0) + bas.clip(None, 0))


@entree("compression", "Réveil après un calme (squeeze)", "Retour à la moyenne",
        "Les bandes de Bollinger se sont resserrées : le marché dort. On suit la première sortie de bande.",
        N("n", "Longueur", 20, 5, 200), N("k", "Largeur (écarts types)", 2, .5, 4, .25),
        N("calme", "Calme : parmi les X % les plus serrées", 20, 2, 60), N("memoire", "Comparé aux N dernières bougies", 200, 50, 1000, 10))
def _compression(D, u, p):
    m, e = moyenne(u.c, p["n"]), S(u.c).rolling(p["n"]).std().to_numpy() * p["k"]
    calme = avant(H.rang(e / m, p["memoire"])) <= p["calme"]
    return rendre(u, (croise(u.c, m + e).clip(0) + croise(u.c, m - e).clip(None, 0)) * calme)


@entree("rsi", "RSI (trop acheté, trop vendu)", "Retour à la moyenne",
        "Le RSI va de 0 à 100. En bas, le marché a beaucoup baissé ; en haut, il a beaucoup monté.",
        N("n", "Longueur", 14, 2, 100), N("bas", "Seuil bas", 30, 2, 50), N("haut", "Seuil haut", 70, 50, 98),
        C("mode", "Que faire", "contrer", {"contrer": "Acheter la sortie du bas, vendre la sortie du haut",
                                          "suivre": "Acheter l'entrée en haut, vendre l'entrée en bas"}),
        essais=({"n": 2, "bas": 10, "haut": 90}, {"mode": "suivre"}))
def _rsi(D, u, p):
    r = rsi(u, p["n"])
    b, h = croise(r, p["bas"]), croise(r, p["haut"])
    return rendre(u, b.clip(0) + h.clip(None, 0) if p["mode"] == "contrer" else h.clip(0) + b.clip(None, 0))


@entree("stochastique", "Stochastique", "Retour à la moyenne", "Place du prix dans sa fourchette récente, avec croisement en zone extrême.",
        N("n", "Longueur", 14, 3, 200), N("lissage", "Lissage", 3, 1, 20), N("bas", "Zone basse", 20, 2, 45), N("haut", "Zone haute", 80, 55, 98))
def _stochastique(D, u, p):
    b = plus_bas(u.l, p["n"])
    with np.errstate(invalid="ignore", divide="ignore"):
        k = moyenne(100 * (u.c - b) / (plus_haut(u.h, p["n"]) - b), p["lissage"])
        d = moyenne(k, 3)
        s = croise(k, d)
        return rendre(u, np.where((s > 0) & (d < p["bas"]), 1, np.where((s < 0) & (d > p["haut"]), -1, 0)))


@entree("divergence", "Divergence du RSI", "Retour à la moyenne",
        "Le prix fait un creux plus bas mais le RSI non : la baisse s'essouffle. L'inverse pour les sommets.",
        N("aile", "Taille des creux et sommets", 5, 2, 30, 1, "Bougies de chaque côté. Le creux n'est connu qu'après."),
        N("n", "Longueur du RSI", 14, 3, 50), N("ecart", "Écart de RSI demandé", 3, 0, 30))
def _divergence(D, u, p):
    i, k, prix, g = pivots(u, p["aile"])
    r, s = rsi(u, p["n"]), np.zeros(len(u), int)
    for sens in (1, -1):                           # 1 : creux, donc achat
        m = g == -sens
        a, v, kk = i[m], prix[m], k[m]
        if len(a) > 1:
            with np.errstate(invalid="ignore"):
                bon = (sens * (v[1:] - v[:-1]) < 0) & (sens * (r[a[1:]] - r[a[:-1]]) > p["ecart"]) & (a[1:] - a[:-1] < 12 * p["aile"])
            q = kk[1:][bon]
            s[q[q < len(u)]] += sens
    return rendre(u, np.sign(s))


@entree("support", "Support et résistance", "Structure du prix",
        "Repère les niveaux où le prix a déjà fait demi-tour, puis joue le rebond ou la cassure.",
        N("aile", "Taille des creux et sommets", 5, 2, 30, 1, "Bougies de chaque côté. Plus grand = niveaux plus importants."),
        N("touches", "Touches minimum", 2, 1, 6), N("tolerance", "Épaisseur du niveau (ATR)", .3, .05, 2, .05),
        N("memoire", "Mémoire en bougies", 200, 30, 2000, 10),
        C("mode", "Que faire", "rebond", {"rebond": "Jouer le rebond sur le niveau", "cassure": "Jouer la cassure du niveau"}),
        essais=({"mode": "cassure"}, {"touches": 3, "memoire": 400}))
def _support(D, u, p):
    _, k, v, _ = pivots(u, p["aile"])
    s, a = np.zeros(len(u), int), atr(u)
    ok = k < len(u)
    k, v = k[ok], v[ok]
    if len(k) < 3:
        return rendre(u, s)
    tol, vus = p["tolerance"] * a[k], np.ones(len(k), int)
    for r in range(1, min(40, len(k) - 1)):         # combien de fois ce niveau avait déjà servi
        with np.errstate(invalid="ignore"):
            vus[r:] += (np.abs(v[r:] - v[:-r]) <= tol[r:]) & (k[r:] - k[:-r] <= p["memoire"])
    bon = vus >= p["touches"]
    k, v = k[bon], v[bon]
    if not len(k):
        return rendre(u, s)
    t = np.arange(len(u))
    e, cp, marge = np.searchsorted(k, t, "right"), avant(u.c), p["tolerance"] * a
    achat, vente = np.zeros(len(u), bool), np.zeros(len(u), bool)
    for r in range(1, 13):                          # les 12 derniers niveaux connus
        q = np.maximum(e - r, 0)
        L = np.where((e - r >= 0) & (t - k[q] <= p["memoire"]), v[q], np.nan)
        with np.errstate(invalid="ignore"):
            if p["mode"] == "rebond":
                achat |= (cp > L + marge) & (u.l <= L + marge) & (u.c > L) & (u.c > u.o)
                vente |= (cp < L - marge) & (u.h >= L - marge) & (u.c < L) & (u.c < u.o)
            else:
                achat |= (cp <= L + marge) & (u.c > L + marge)
                vente |= (cp >= L - marge) & (u.c < L - marge)
    return rendre(u, achat.astype(int) - vente.astype(int))


@entree("liquidite", "Chasse aux stops (liquidity sweep)", "Structure du prix",
        "Le prix dépasse un ancien plus bas, déclenche les stops, puis revient aussitôt. On joue le retour.",
        N("n", "Ancien plus haut ou bas sur N bougies", 20, 5, 300), essais=({"n": 50},))
def _liquidite(D, u, p):
    b, h = avant(plus_bas(u.l, p["n"])), avant(plus_haut(u.h, p["n"]))
    with np.errstate(invalid="ignore"):
        return rendre(u, ((u.l < b) & (u.c > b)).astype(int) - ((u.h > h) & (u.c < h)).astype(int))


@entree("fvg", "Trou de prix (Fair Value Gap)", "Structure du prix",
        "Trois bougies laissent un vide derrière un mouvement rapide. On entre quand le prix revient dans ce vide.",
        N("taille", "Taille minimum du trou (ATR)", .5, .1, 4, .1), N("memoire", "Valable pendant N bougies", 30, 3, 300))
def _fvg(D, u, p):
    a, h2, b2 = avant(atr(u)), avant(u.h, 2), avant(u.l, 2)
    with np.errstate(invalid="ignore"):
        i, j = np.flatnonzero(u.l - h2 > p["taille"] * a), np.flatnonzero(b2 - u.h > p["taille"] * a)
    d = np.r_[i, j]
    return rendre(u, premier_retour(u, d, np.r_[u.l[i], u.h[j]], np.r_[h2[i], b2[j]],
                                    np.r_[np.ones(len(i), int), -np.ones(len(j), int)], p["memoire"]))


@entree("fibonacci", "Repli de Fibonacci", "Structure du prix",
        "Après une jambe de hausse, attend un repli d'une partie du chemin pour acheter. L'inverse à la baisse.",
        N("aile", "Taille des creux et sommets", 5, 2, 30), N("repli", "Repli attendu (%)", 61.8, 20, 90, .1),
        N("ampleur", "Jambe minimum (ATR)", 3, 1, 20, .5), N("memoire", "Valable pendant N bougies", 50, 5, 300))
def _fibonacci(D, u, p):
    i, k, v, g = pivots(u, p["aile"])
    if len(k) < 3:
        return rendre(u, np.zeros(len(u), int))
    a = atr(u)
    ok = (g[1:] != g[:-1]) & (k[1:] < len(u))
    fin, sens, jambe = k[1:][ok], g[1:][ok], (v[1:] - v[:-1])[ok]
    sommet, pied = v[1:][ok], v[:-1][ok]
    with np.errstate(invalid="ignore"):
        bon = (sens * jambe > p["ampleur"] * a[fin]) & (sens * (u.c[fin] - (sommet - jambe * p["repli"] / 100)) > 0)
    return rendre(u, premier_retour(u, fin[bon], (sommet - jambe * p["repli"] / 100)[bon], pied[bon], sens[bon], p["memoire"]))


@entree("bougies", "Figures de bougies", "Structure du prix", "Formes classiques de retournement, seulement après un mouvement dans l'autre sens.",
        C("figure", "Figure", "englobante", {"englobante": "Bougie englobante", "marteau": "Marteau et étoile filante (pin bar)",
                                             "trois": "Trois bougies de suite (on suit)"}),
        N("contexte", "Mouvement avant, sur N bougies", 10, 2, 100), essais=({"figure": "marteau"}, {"figure": "trois"}))
def _bougies(D, u, p):
    o1, c1, corps, taille = avant(u.o), avant(u.c), u.c - u.o, u.h - u.l
    pente = avant(u.c) - avant(u.c, p["contexte"] + 1)
    with np.errstate(invalid="ignore"):
        if p["figure"] == "trois":
            q = np.sign(corps)
            s = np.where((q == avant(q)) & (q == avant(q, 2)) & (q != avant(q, 3)), q, 0)
            return rendre(u, np.nan_to_num(s))
        if p["figure"] == "englobante":
            h = (c1 < o1) & (u.c > o1) & (u.o <= c1)
            b = (c1 > o1) & (u.c < o1) & (u.o >= c1)
        else:
            h = (np.minimum(u.o, u.c) - u.l > .6 * taille) & (np.abs(corps) < .3 * taille) & (taille > .8 * atr(u))
            b = (u.h - np.maximum(u.o, u.c) > .6 * taille) & (np.abs(corps) < .3 * taille) & (taille > .8 * atr(u))
        return rendre(u, (h & (pente < 0)).astype(int) - (b & (pente > 0)).astype(int))


# === SÉANCES ET HEURES =========================================================================================
PLACES = {"tokyo": ("Tokyo", "tokyo", 9, 15), "shanghai": ("Chine (Shanghai)", "shanghai", 9.5, 15),
          "hong_kong": ("Hong Kong", "hong_kong", 9.5, 16), "francfort": ("Francfort", "francfort", 9, 17.5),
          "londres": ("Londres", "londres", 8, 16.5), "new_york": ("New York (bourse)", "new_york", 9.5, 16)}
NOMS_PLACES = {k: v[0] for k, v in PLACES.items()}


def a_heure_fixe(D, zone, heure, jours=(0, 1, 2, 3, 4)):
    """Tous les instants de la période où l'horloge de cette zone montre `heure`."""
    a, z = D.s.locale(zone)[[0, -1]] // 86400
    j = np.arange(a, z + 1)
    j = j[np.isin((j + 3) % 7, jours)]
    t = H.en_utc(j * 86400 + int(heure * 3600), H.ZONES[zone])
    return t[(t > D.s.ts[0]) & (t <= D.s.ts[-1])]


def selon_direction(D, u, t, p):
    if p["sens"] in ("acheter", "vendre"):
        return t, np.full(len(t), 1 if p["sens"] == "acheter" else -1)
    m = D.prix_a(t) - D.prix_a(t - int(p["mesure"] * 3600))
    with np.errstate(invalid="ignore"):
        s = np.where(np.abs(m) >= p["minimum"] * D.atr_a(t), np.sign(m), 0)
    s = np.nan_to_num(s).astype(int) * (1 if p["sens"] == "suivre" else -1)
    return t[s != 0], s[s != 0]


_MESURE = (C("sens", "Sens du pari", "suivre", DIRECTION), N("mesure", "Mouvement mesuré sur (heures)", 3, .25, 48, .25),
           N("minimum", "Mouvement minimum (ATR)", .5, 0, 10, .25))


@entree("seance", "Ouverture ou fermeture d'une place", "Séances et heures",
        "Entre à un moment précis de la journée mondiale : ouverture de la Chine, de Londres, de New York, etc.",
        C("place", "Place", "shanghai", NOMS_PLACES), C("moment", "Moment", "ouverture", {"ouverture": "Ouverture", "fermeture": "Fermeture"}),
        N("decalage", "Décalage en minutes", 0, -240, 480, 5, "60 = une heure après"), *_MESURE, uts=COURTES,
        essais=({"place": "londres"}, {"place": "new_york"}, {"place": "shanghai", "moment": "fermeture"}, {"place": "tokyo"},
                {"place": "new_york", "moment": "fermeture"}, {"place": "shanghai", "sens": "contrer"},
                {"place": "londres", "sens": "contrer"}, {"place": "new_york", "sens": "contrer"}))
def _seance(D, u, p):
    _, zone, a, z = PLACES[p["place"]]
    t = a_heure_fixe(D, zone, a if p["moment"] == "ouverture" else z) + int(p["decalage"] * 60)
    return selon_direction(D, u, t, p)


@entree("heure", "Heure fixe (Paris)", "Séances et heures", "Entre tous les jours à la même heure de Paris.",
        N("heure", "Heure", 9, 0, 23.75, .25), *_MESURE, uts=COURTES)
def _heure(D, u, p):
    return selon_direction(D, u, a_heure_fixe(D, "paris", p["heure"], range(7) if D.s.m.famille == "crypto" else range(5)), p)


@entree("fourchette", "Cassure de la fourchette du matin", "Séances et heures",
        "Note le plus haut et le plus bas d'une plage horaire (par exemple la nuit asiatique), puis joue la première sortie.",
        C("place", "Horloge de", "londres", {**NOMS_PLACES}), N("debut", "Début de la plage (heure locale)", 0, 0, 23.5, .5),
        N("duree", "Durée de la plage (heures)", 8, .5, 14, .5), N("fenetre", "On guette la cassure pendant (heures)", 4, .5, 12, .5),
        C("mode", "Que faire", "suivre", {"suivre": "Suivre la cassure", "contrer": "Parier sur une fausse cassure"}), uts=COURTES,
        essais=({"place": "new_york", "debut": 9.5, "duree": 1, "fenetre": 4}, {"mode": "contrer"}, {"place": "shanghai", "debut": 9.5, "duree": 2}))
def _fourchette(D, u, p):
    loc = H.heures_locales(u.ts, H.ZONES[PLACES[p["place"]][1]]) - int(p["debut"] * 3600)
    jour, sec = loc // 86400, loc % 86400
    dedans = sec + u.secondes <= p["duree"] * 3600
    guet = (sec >= p["duree"] * 3600) & (sec < (p["duree"] + p["fenetre"]) * 3600)
    x = pd.DataFrame({"j": jour[dedans], "h": u.h[dedans], "l": u.l[dedans]}).groupby("j").agg(h=("h", "max"), l=("l", "min"))
    i = np.flatnonzero(guet)
    h, l = x["h"].reindex(jour[i]).to_numpy(), x["l"].reindex(jour[i]).to_numpy()
    with np.errstate(invalid="ignore"):
        q = (u.c[i] > h).astype(int) - (u.c[i] < l).astype(int)
    i, q = i[q != 0], q[q != 0]
    premier = np.r_[True, jour[i][1:] != jour[i][:-1]] if len(i) else np.array([], bool)
    s = np.zeros(len(u), int)
    s[i[premier]] = q[premier] * (1 if p["mode"] == "suivre" else -1)
    return rendre(u, s)


@entree("calendrier", "Jour de la semaine, fin de mois", "Séances et heures", "Entre à une date fixe du calendrier, à minuit heure de Paris.",
        C("moment", "Quand", "fin_mois", {"lundi": "Chaque lundi", "mardi": "Chaque mardi", "mercredi": "Chaque mercredi", "jeudi": "Chaque jeudi",
                                          "vendredi": "Chaque vendredi", "fin_mois": "Dernier jour ouvré du mois", "debut_mois": "Premier jour ouvré du mois"}),
        C("sens", "Sens", "acheter", ACHAT_VENTE), essais=({"moment": "lundi"}, {"moment": "vendredi"}, {"moment": "debut_mois"}))
def _calendrier(D, u, p):
    t = a_heure_fixe(D, "paris", 0)
    j = pd.DatetimeIndex(pd.to_datetime(H.heures_locales(t, "Europe/Paris"), unit="s"))
    noms = ("lundi", "mardi", "mercredi", "jeudi", "vendredi")
    if p["moment"] in noms:
        bon = np.asarray(j.weekday == noms.index(p["moment"]))
    else:
        ouvre = pd.offsets.BMonthEnd() if p["moment"] == "fin_mois" else pd.offsets.BMonthBegin()
        bon = np.array([ouvre.is_on_offset(x) for x in j], bool)
    t = t[bon]
    return t, np.full(len(t), 1 if p["sens"] == "acheter" else -1)


# === FONDAMENTAL ET HUMEUR ========================================================================================
@entree("annonce", "Annonce économique", "Fondamental",
        "Attend quelques minutes après une annonce, puis suit ou contre la réaction, ou joue la surprise (résultat contre prévision).",
        C("cle", "Annonce", "emploi_us", H.ANNONCES), N("attente", "Attente après l'annonce (minutes)", 15, 5, 480, 5),
        C("mode", "Que faire", "suivre", {"suivre": "Suivre la réaction du prix", "contrer": "Aller contre la réaction",
                                          "surprise_achat": "Chiffre plus haut que prévu : acheter", "surprise_vente": "Chiffre plus haut que prévu : vendre"},
          "Les deux derniers s'arrêtent en avril 2025 : pas de résultat gratuit après."),
        N("minimum", "Force minimum", .5, 0, 6, .25, "Réaction en ATR, ou surprise en écarts types"), uts=COURTES,
        essais=({"mode": "contrer"}, *({"cle": k, "mode": m} for k in ("cpi_us", "fed", "bce", "ventes_us", "ism_services", "pmi_chine")
                                       for m in ("suivre", "contrer")),
                *({"cle": k, "mode": m} for k in ("emploi_us", "cpi_us") for m in ("surprise_achat", "surprise_vente"))))
def _annonce(D, u, p):
    d = H.annonces(p["cle"])
    d = d[(d["ts"] > D.s.ts[0]) & (d["ts"] + p["attente"] * 60 <= D.s.ts[-1])]
    e = d["ts"].to_numpy("int64")
    t = e + int(p["attente"] * 60)
    with np.errstate(invalid="ignore"):
        if p["mode"].startswith("surprise"):
            x = d["surprise"].to_numpy(float)
            s = np.where(np.abs(x) >= max(p["minimum"], 1e-9), np.sign(x), 0) * (1 if p["mode"] == "surprise_achat" else -1)
        else:
            m = D.prix_a(t) - D.prix_a(e)
            s = np.where(np.abs(m) >= p["minimum"] * D.atr_a(e), np.sign(m), 0) * (1 if p["mode"] == "suivre" else -1)
    s = np.nan_to_num(s).astype(int)
    return t[s != 0], s[s != 0]


RELATION = {"meme": "Ce marché suit dans le même sens", "inverse": "Ce marché part dans l'autre sens"}
NOMS_EXTERNES = {k: v[0] for k, v in H.EXTERNES.items()}


def elan_externe(serie, jours):
    """Variation sur N jours d'un marché étranger, en écarts types habituels, et l'instant où on la connaît."""
    t, v = H.externe(serie)
    x = S(v).diff(jours) if serie == "taux10" else S(np.log(np.maximum(v, 1e-9))).diff(jours)
    return t, (x / x.rolling(250, min_periods=60).std().shift(1)).to_numpy()


@entree("autre_marche", "Un autre marché donne le signal", "Fondamental",
        "Quand la Chine, le dollar, les taux, le pétrole ou la bourse US bougent fort, on entre dès que leur séance est finie.",
        C("serie", "Marché observé", "shanghai", NOMS_EXTERNES), N("jours", "Mouvement sur (jours)", 1, 1, 120),
        N("seuil", "Force minimum", 1, .25, 5, .25, "1 = mouvement déjà peu courant, 2 = rare"), C("relation", "Relation", "meme", RELATION),
        essais=tuple({"serie": s, "relation": r} for s in NOMS_EXTERNES for r in RELATION if (s, r) != ("shanghai", "meme")))
def _autre_marche(D, u, p):
    t, z = elan_externe(p["serie"], p["jours"])
    with np.errstate(invalid="ignore"):
        s = np.where(np.abs(z) >= p["seuil"], np.sign(z), 0)
    s = np.nan_to_num(s).astype(int) * (1 if p["relation"] == "meme" else -1)
    return t[s != 0], s[s != 0]


@entree("peur", "Peur et avidité", "Fondamental",
        "Quand la peur devient extrême, on achète contre la foule (ou on la suit). Quand elle disparaît, l'inverse.",
        C("serie", "Indicateur de peur", "vix", H.PEURS), N("seuil", "Extrême : au-dessus de X %", 90, 55, 99, 1, "90 = plus de peur que 90 % des jours récents"),
        N("memoire", "Comparé aux N derniers jours", 250, 60, 1000, 10),
        C("mode", "Que faire", "contrer", {"contrer": "Acheter la peur, vendre l'euphorie", "suivre": "Vendre la peur, acheter l'euphorie"}),
        essais=({"mode": "suivre"}, {"serie": "crypto"}, {"serie": "crypto", "mode": "suivre"}))
def _peur(D, u, p):
    t, v = H.peur(p["serie"])
    r = H.rang(v, p["memoire"])
    s = croise(r, p["seuil"]).clip(0) + croise(r, 100 - p["seuil"]).clip(None, 0)
    i = np.flatnonzero(s)
    return t[i], s[i] * (1 if p["mode"] == "contrer" else -1)


@entree("fonds", "Positions des grands fonds (COT)", "Fondamental",
        "Chaque semaine, les États-Unis publient les paris des grands spéculateurs. On réagit quand ils sont à un extrême.",
        N("seuil", "Extrême : au-dessus de X %", 90, 55, 99), N("memoire", "Comparé aux N dernières semaines", 156, 26, 500),
        C("mode", "Que faire", "contrer", {"contrer": "Aller contre les fonds", "suivre": "Suivre les fonds"}), essais=({"mode": "suivre"},))
def _fonds(D, u, p):
    t, v = H.fonds(D.s.code)
    if len(v) < 60:
        return np.array([], "int64"), np.array([], int)
    r = H.rang(v, p["memoire"])
    s = croise(r, p["seuil"]).clip(0) + croise(r, 100 - p["seuil"]).clip(None, 0)
    i = np.flatnonzero(s)
    return t[i], s[i] * (1 if p["mode"] == "suivre" else -1)


@entree("hasard", "Pile ou face (témoin)", "Témoin", "Entre au hasard. Sert à voir à quoi ressemble une stratégie sans aucune valeur.",
        N("frequence", "Une entrée toutes les N bougies", 30, 2, 500), N("tirage", "Numéro du tirage", 1, 1, 999), essais=({"tirage": 2}, {"tirage": 3}))
def _hasard(D, u, p):
    g = np.random.default_rng(p["tirage"])
    n = len(u)
    return rendre(u, np.where(g.random(n) < 1 / p["frequence"], g.choice([-1, 1], n), 0))


# === FILTRES : rendent vrai quand le pari est autorisé =============================================================
@filtre("tendance", "Grande tendance", "Compare le prix à sa moyenne en jours.", N("jours", "Moyenne sur (jours)", 50, 5, 300),
        C("mode", "N'accepter que", "avec", {"avec": "Les paris dans le sens de la tendance", "contre": "Les paris contre la tendance"}))
def _f_tendance(D, u, t, s, p):
    j = D.s.unites(86400)
    m = H.au_moment(j.fin, moyenne(j.c, p["jours"]), t)
    with np.errstate(invalid="ignore"):
        return s * np.sign(D.prix_a(t) - m) == (1 if p["mode"] == "avec" else -1)


@filtre("adx", "Force de la tendance (ADX)", "Sous 20 le marché tourne en rond, au-dessus de 25 il a une direction.",
        N("mini", "Minimum", 20, 0, 90), N("maxi", "Maximum", 100, 5, 100))
def _f_adx(D, u, t, s, p):
    x = H.au_moment(u.fin, adx(u), t)
    with np.errstate(invalid="ignore"):
        return (x >= p["mini"]) & (x <= p["maxi"])


@filtre("volatilite", "Agitation du marché", "Place de l'agitation actuelle parmi les 500 dernières bougies, de 0 (calme) à 100.",
        N("mini", "Minimum", 0, 0, 95), N("maxi", "Maximum", 100, 5, 100))
def _f_volatilite(D, u, t, s, p):
    x = H.au_moment(u.fin, u.garder("rang_atr", lambda: H.rang(atr(u), 500)), t)
    with np.errstate(invalid="ignore"):
        return (x >= p["mini"]) & (x <= p["maxi"])


@filtre("heures", "Heures autorisées", "Heure de Paris au moment de l'entrée.", N("de", "De", 8, 0, 24, .5), N("a", "À", 22, 0, 24, .5))
def _f_heures(D, u, t, s, p):
    h = H.heures_locales(t, "Europe/Paris") % 86400 / 3600
    return (h >= p["de"]) & (h < p["a"]) if p["de"] <= p["a"] else (h >= p["de"]) | (h < p["a"])


@filtre("jours", "Jours autorisés", "Jour de la semaine à Paris.", J("jours", "Jours", [0, 1, 2, 3, 4]))
def _f_jours(D, u, t, s, p):
    return np.isin((H.heures_locales(t, "Europe/Paris") // 86400 + 3) % 7, p["jours"])


@filtre("annonces", "Grosses annonces", "Emploi et inflation US, Fed, BCE, Banque d'Angleterre. Leurs dates sont connues à l'avance.",
        C("mode", "Entrer", "eviter", {"eviter": "Jamais près d'une annonce", "seulement": "Seulement près d'une annonce"}),
        N("heures", "Près = à moins de (heures)", 2, .5, 48, .5))
def _f_annonces(D, u, t, s, p):
    e = np.sort(H.annonces()[H.annonces()["cle"].isin(H.MAJEURES)]["ts"].to_numpy("int64"))
    if not len(e):
        return np.ones(len(t), bool)
    i = np.searchsorted(e, t)
    d = np.minimum(np.abs(t - e[np.maximum(i - 1, 0)]), np.abs(e[np.minimum(i, len(e) - 1)] - t))
    return (d <= p["heures"] * 3600) == (p["mode"] == "seulement")


@filtre("vix", "Niveau de peur (VIX)", "Le VIX vaut environ 12 à 15 en temps calme, plus de 30 en panique.", N("mini", "Minimum", 0, 0, 80), N("maxi", "Maximum", 25, 5, 100))
def _f_vix(D, u, t, s, p):
    x = H.au_moment(*H.externe("vix"), t)
    with np.errstate(invalid="ignore"):
        return (x >= p["mini"]) & (x <= p["maxi"])


@filtre("contexte", "D'accord avec un autre marché", "Le pari doit aller dans le sens indiqué par le dollar, les taux, la Chine, etc.",
        C("serie", "Marché observé", "dollar", NOMS_EXTERNES), N("jours", "Mouvement sur (jours)", 5, 1, 120), C("relation", "Relation", "inverse", RELATION))
def _f_contexte(D, u, t, s, p):
    x = H.au_moment(*elan_externe(p["serie"], p["jours"]), t)
    return np.nan_to_num(np.sign(x)) * (1 if p["relation"] == "meme" else -1) == s


@filtre("rsi", "Pas d'achat trop haut", "Refuse d'acheter si le RSI est déjà haut, et de vendre s'il est déjà bas.",
        N("n", "Longueur du RSI", 14, 2, 100), N("maxi", "RSI maximum pour acheter", 60, 10, 95, 1, "Pour vendre, c'est 100 moins ce nombre"))
def _f_rsi(D, u, t, s, p):
    x = H.au_moment(u.fin, rsi(u, p["n"]), t)
    with np.errstate(invalid="ignore"):
        return np.where(s > 0, x <= p["maxi"], x >= 100 - p["maxi"])
