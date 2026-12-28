"""Collecteurs : réseaux sociaux, news, calendrier économique, baromètres de marché.

Uniquement des sources ouvertes, lues poliment (cadence lente, pas de contournement de blocage).
Reddit et StockTwits refusent les robots (testé le 15/12/2026) : ils ne sont donc pas lus.
Les textes récoltés sont des DONNÉES non fiables : ils vont aux agents lecteurs, qui n'ont aucun outil.
"""
from __future__ import annotations

import calendar
import hashlib
import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import feedparser
import requests

from .base import Base
from .temps import maintenant

ENTETES = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) lecteur-rss/1.0"}
_BALISES = re.compile(r"<[^>]+>")
_ESPACES = re.compile(r"\s+")

def _google(q: str) -> str:
    return f"https://news.google.com/rss/search?q={q}+when:1d&hl=en-US&gl=US&ceid=US:en"


def _cnbc(n: int) -> str:
    return f"https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id={n}"


# Chaque fil porte un ou plusieurs thèmes : un agent ne lit que ce qui le concerne. Testés le 18/12/2026.
# Yahoo Finance, CoinDesk et The Guardian refusent les robots : ils ne sont pas lus.
_FILS = {
    "InvestingLive": ("general forex", "https://investinglive.com/feed/"),
    "FXStreet": ("general forex", "https://www.fxstreet.com/rss/news"),
    "ActionForex": ("forex", "https://www.actionforex.com/feed/"),
    "Investing forex": ("forex", "https://www.investing.com/rss/news_1.rss"),
    "CNBC marchés": ("general indices", _cnbc(20910258)),
    "CNBC une": ("general", _cnbc(100003114)),
    "CNBC monde": ("general monde", _cnbc(100727362)),
    "CNBC énergie": ("energie", _cnbc(19836768)),
    "MarketWatch": ("general indices", "https://feeds.content.dowjones.io/public/rss/mw_topstories"),
    "MarketWatch direct": ("general indices", "https://feeds.content.dowjones.io/public/rss/mw_realtimeheadlines"),
    "WSJ marchés": ("general indices", "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain"),
    "WSJ monde": ("monde", "https://feeds.content.dowjones.io/public/rss/RSSWorldNews"),
    "FT marchés": ("general indices", "https://www.ft.com/markets?format=rss"),
    "NYT économie": ("general", "https://rss.nytimes.com/services/xml/rss/nyt/Business.xml"),
    "BBC économie": ("general", "https://feeds.bbci.co.uk/news/business/rss.xml"),
    "BBC monde": ("monde", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    "Al Jazeera": ("monde", "https://www.aljazeera.com/xml/rss/all.xml"),
    "Les Échos marchés": ("indices", "https://services.lesechos.fr/rss/les-echos-finance-marches.xml"),
    "Nasdaq.com": ("indices actions", "https://www.nasdaq.com/feed/rssoutbound?category=Markets"),
    "Seeking Alpha": ("actions", "https://seekingalpha.com/market_currents.xml"),
    "ZeroHedge": ("general", "https://feeds.feedburner.com/zerohedge/feed"),
    "Investing indices": ("indices", "https://www.investing.com/rss/news_25.rss"),
    "Investing économie": ("general banques", "https://www.investing.com/rss/news_14.rss"),
    "Investing banques centrales": ("banques", "https://www.investing.com/rss/news_95.rss"),
    "Investing matières": ("metaux energie", "https://www.investing.com/rss/news_11.rss"),
    "Investing cryptos": ("crypto", "https://www.investing.com/rss/news_301.rss"),
    "Réserve fédérale": ("banques", "https://www.federalreserve.gov/feeds/press_all.xml"),
    "Discours de la Fed": ("banques", "https://www.federalreserve.gov/feeds/speeches.xml"),
    "BCE": ("banques", "https://www.ecb.europa.eu/rss/press.html"),
    "Banque d'Angleterre": ("banques", "https://www.bankofengland.co.uk/rss/news"),
    "Banque du Japon": ("banques", "https://www.boj.or.jp/en/rss/whatsnew.xml"),
    "Banque du Canada": ("banques", "https://www.bankofcanada.ca/content_type/press-releases/feed/"),
    "Banque de Suisse": ("banques", "https://www.snb.ch/public/en/rss/pressrel"),
    "Banque d'Australie": ("banques", "https://www.rba.gov.au/rss/rss-cb-media-releases.xml"),
    "Banque de Nouvelle-Zélande": ("banques", "https://www.rbnz.govt.nz/feeds/news"),
    "Statistiques US (BLS)": ("banques", "https://www.bls.gov/feed/bls_latest.rss"),
    "Statistiques US (BEA)": ("banques", "https://apps.bea.gov/rss/rss.xml"),
    "Maison Blanche": ("monde", "https://www.whitehouse.gov/news/feed/"),
    "Messages de Trump": ("monde general", "https://trumpstruth.org/feed"),
    "EIA énergie": ("energie", "https://www.eia.gov/rss/todayinenergy.xml"),
    "EIA communiqués": ("energie", "https://www.eia.gov/rss/press_rss.xml"),
    "OilPrice": ("energie", "https://oilprice.com/rss/main"),
    "Rigzone": ("energie", "https://www.rigzone.com/news/rss/rigzone_latest.aspx"),
    "Mining.com": ("metaux", "https://www.mining.com/feed/"),
    "Cointelegraph": ("crypto", "https://cointelegraph.com/rss"),
    "Decrypt": ("crypto", "https://decrypt.co/feed"),
    "The Block": ("crypto", "https://www.theblock.co/rss.xml"),
    "Bitcoin Magazine": ("crypto", "https://bitcoinmagazine.com/feed"),
    "Google or": ("metaux", _google("gold+price")),
    "Google argent et platine": ("metaux", _google("silver+price+OR+platinum+price")),
    "Google cuivre": ("metaux", _google("copper+price")),
    "Google pétrole": ("energie", _google("crude+oil+price")),
    "Google gaz": ("energie", _google("natural+gas+price")),
    "Google dollar": ("forex", _google("dollar+forex")),
    "Google yen": ("forex pacifique", _google("yen+bank+of+japan")),
    "Google Australie, Canada": ("forex pacifique", _google("australian+dollar+OR+canadian+dollar+OR+new+zealand+dollar")),
    "Google S&P 500": ("indices", _google("S%26P+500")),
    "Google Nasdaq": ("indices actions", _google("nasdaq+stocks")),
    "Google DAX, CAC": ("indices", _google("DAX+index+OR+CAC+40+OR+european+stocks")),
    "Google Nikkei": ("indices pacifique", _google("nikkei+index")),
    "Google géants tech": ("actions", _google("nvidia+OR+tesla+OR+apple+OR+microsoft+OR+amazon+OR+meta+stock")),
    "Google Fed": ("banques", _google("federal+reserve+rates")),
    "Google géopolitique": ("monde", _google("sanctions+OR+tariffs+OR+ceasefire+OR+missile")),
}
NEWS = {nom: url for nom, (_, url) in _FILS.items()}
THEMES = {nom: frozenset(t.split()) for nom, (t, _) in _FILS.items()}
BLUESKY = ["bitcoin", "ethereum", "solana", "xrp", "gold price", "silver price", "copper price", "crude oil", "natural gas price",
           "nasdaq", "s&p 500", "stock market", "nvidia stock", "tesla stock", "nikkei", "dax", "eurusd", "usdjpy", "forex",
           "fomc"]
MASTODON = ["bitcoin", "ethereum", "gold", "stocks", "forex", "nasdaq", "oil", "economy"]


def sources_du_theme(themes: set[str]) -> list[str]:
    return [nom for nom, t in THEMES.items() if t & themes]


MOTS_BIZ = re.compile(r"\b(btc|bitcoin|eth|ethereum|gold|silver|nasdaq|qqq|nvda|stocks?|fed|fomc|dollar|usd|"
                      r"euro|yen|jpy|crash|bull|bear|rate)\b", re.I)


def propre(s: str | None, n: int) -> str:
    s = html.unescape(_BALISES.sub(" ", html.unescape((s or "")[:20000])))
    return _ESPACES.sub(" ", "".join(ch for ch in s if ch.isprintable() or ch.isspace())).strip()[:n]


def _id(*morceaux: str) -> str:
    return hashlib.sha1("|".join(morceaux).encode("utf-8")).hexdigest()[:20]


def _get(url: str, **kw) -> requests.Response:
    r = requests.get(url, headers=ENTETES, timeout=20, **kw)
    r.raise_for_status()
    return r


def _iso(s: str | None) -> int | None:
    try:
        return int(datetime.fromisoformat((s or "").replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


# Chaque lecteur rend une liste de (source, publie, titre, corps, poids)
def _rss(source: str, url: str) -> list[tuple]:
    lot = []
    for e in feedparser.parse(_get(url).content).entries[:60]:
        d = e.get("published_parsed") or e.get("updated_parsed")
        lot.append((source, calendar.timegm(d) if d else maintenant(), propre(e.get("title"), 220),
                    propre(e.get("summary"), 320), 1.0))
    return lot


def _bluesky(q: str) -> list[tuple]:
    d = _get("https://api.bsky.app/xrpc/app.bsky.feed.searchPosts",
             params={"q": q, "limit": 40, "sort": "latest"}).json()
    lot = []
    for p in d.get("posts", []):
        poids = 1 + p.get("likeCount", 0) + 2 * p.get("repostCount", 0) + p.get("replyCount", 0)
        lot.append((f"Bluesky « {q} »", _iso(p["record"].get("createdAt")) or maintenant(),
                    propre(p["record"].get("text"), 280), "", float(poids)))
    return lot


def _mastodon(tag: str) -> list[tuple]:
    d = _get(f"https://mastodon.social/api/v1/timelines/tag/{tag}", params={"limit": 40}).json()
    return [(f"Mastodon #{tag}", _iso(p.get("created_at")) or maintenant(), propre(p.get("content"), 280), "",
             float(1 + p.get("favourites_count", 0) + 2 * p.get("reblogs_count", 0))) for p in d]


def _biz() -> list[tuple]:
    lot = []
    for page in _get("https://a.4cdn.org/biz/catalog.json").json():
        for f in page["threads"]:
            t = propre(f"{f.get('sub', '')} {f.get('com', '')}", 280)
            if not f.get("sticky") and MOTS_BIZ.search(t):
                lot.append(("4chan /biz/", int(f["time"]), t, "", float(1 + f.get("replies", 0))))
    return lot


def _ranger(base: Base, genre: str, taches: dict) -> dict[str, int | str]:
    """Exécute les lecteurs en parallèle. Une source en panne n'arrête jamais les autres."""
    bilan: dict[str, int | str] = {}
    instant = maintenant()

    def essai(kv):
        try:
            return kv[0], kv[1]()
        except Exception as e:  # noqa: BLE001
            return kv[0], f"{type(e).__name__} {getattr(getattr(e, 'response', None), 'status_code', '')}".strip()

    with ThreadPoolExecutor(10) as ex:
        for nom, lot in ex.map(essai, taches.items()):
            if isinstance(lot, str):
                bilan[nom] = lot
                continue
            lignes = []
            for source, publie, titre, corps, poids in lot:
                publie = min(int(publie), instant)
                if len(titre) < 12 or instant - publie > 2 * 86400:
                    continue
                lignes.append((_id(genre, titre.lower()), genre, source, publie, instant, titre, corps, poids))
            avant = base.un("SELECT COUNT(*) AS n FROM textes WHERE genre=?", genre)["n"]
            base.ecrire_lot("INSERT OR IGNORE INTO textes VALUES (?,?,?,?,?,?,?,?)", lignes)
            bilan[nom] = base.un("SELECT COUNT(*) AS n FROM textes WHERE genre=?", genre)["n"] - avant
    base.fixer_meta(f"sources_{genre}", {"ts": instant, "bilan": bilan})
    return bilan


def collecter_news(base: Base) -> dict:
    return _ranger(base, "news", {n: (lambda n=n, u=u: _rss(n, u)) for n, u in NEWS.items()})


def collecter_social(base: Base) -> dict:
    t = {f"Bluesky {q}": (lambda q=q: _bluesky(q)) for q in BLUESKY}
    t |= {f"Mastodon {q}": (lambda q=q: _mastodon(q)) for q in MASTODON}
    t["4chan biz"] = _biz
    return _ranger(base, "social", t)


# --- calendrier ------------------------------------------------------------------------------------
def collecter_calendrier(base: Base) -> int:
    """Annonces de la semaine (ForexFactory). Le flux donne la prévision et le chiffre précédent, jamais
    le résultat : les agents doivent le chercher dans les news."""
    d = _get("https://nfs.faireconomy.media/ff_calendar_thisweek.json").json()
    lignes = []
    for e in d:
        ts = _iso(e.get("date"))
        if ts is None:
            continue
        titre, devise = propre(e.get("title"), 120), propre(e.get("country"), 8)
        lignes.append((_id(titre, devise, str(ts)), ts, devise, titre, e.get("impact", ""),
                       propre(e.get("forecast"), 30), propre(e.get("previous"), 30)))
    if lignes:
        debut, fin = min(x[1] for x in lignes), max(x[1] for x in lignes)
        with base.cx as c:      # une annonce déplacée ne doit pas rester à son ancienne heure
            c.execute("DELETE FROM evenements WHERE ts BETWEEN ? AND ? AND id NOT LIKE 'resultats %'", (debut, fin))
            c.executemany("INSERT OR REPLACE INTO evenements VALUES (?,?,?,?,?,?,?)", lignes)
    base.fixer_meta("sources_calendrier", {"ts": maintenant(), "bilan": {"ForexFactory": len(lignes)}})
    return len(lignes)


def calendrier_a_jour(base: Base, instant: int) -> bool:
    """Vrai si le calendrier a été relu depuis moins d'un jour et couvre bien la période en cours."""
    vu = (base.meta("sources_calendrier") or {}).get("ts", 0)
    n = base.un("SELECT COUNT(*) AS n FROM evenements WHERE ts BETWEEN ? AND ? AND id NOT LIKE 'resultats %'",
                instant - 4 * 86400, instant + 4 * 86400)["n"]
    return instant - vu < 86400 and n > 0


# --- baromètres ------------------------------------------------------------------------------------
def collecter_barometres(base: Base) -> dict:
    import yfinance as yf
    ts, bilan = maintenant(), {}

    def poser(nom: str, valeur: float, detail: str = "") -> None:
        base.ecrire("INSERT OR REPLACE INTO barometres VALUES (?,?,?,?)", nom, ts, float(valeur), detail)
        bilan[nom] = round(float(valeur), 3)

    def essayer(nom, f):
        try:
            f()
        except Exception as e:  # noqa: BLE001
            bilan[nom] = type(e).__name__

    def cnn():
        d = _get("https://production.dataviz.cnn.io/index/fearandgreed/graphdata").json()["fear_and_greed"]
        poser("Peur et avidité actions (CNN, 0 à 100)", d["score"], d["rating"])

    def crypto():
        d = _get("https://api.alternative.me/fng/?limit=1").json()["data"][0]
        poser("Peur et avidité crypto (0 à 100)", float(d["value"]), d["value_classification"])

    def financement():
        d = _get("https://fapi.binance.com/fapi/v1/premiumIndex", params={"symbol": "BTCUSDT"}).json()
        poser("Financement futures BTC (% par 8 h)", float(d["lastFundingRate"]) * 100)

    def nervosite_btc():
        d = _get("https://www.deribit.com/api/v2/public/get_index_price", params={"index_name": "btcdvol_usdc"}).json()
        poser("Nervosité attendue du bitcoin (DVOL)", d["result"]["index_price"])

    def yahoo(nom, ticker):
        c = yf.Ticker(ticker).history(period="10d")["Close"].dropna()
        poser(nom, c.iloc[-1], f"{(c.iloc[-1] / c.iloc[-2] - 1) * 100:+.2f} % sur 1 jour, "
                               f"{(c.iloc[-1] / c.iloc[0] - 1) * 100:+.2f} % sur {len(c) - 1} séances")

    essayer("CNN", cnn)
    essayer("Crypto", crypto)
    essayer("Financement", financement)
    essayer("DVOL", nervosite_btc)
    for nom, t in (("VIX (nervosité des actions)", "^VIX"), ("Indice dollar DXY", "DX-Y.NYB"),
                   ("Taux américain 10 ans (%)", "^TNX"), ("Taux américain 3 mois (%)", "^IRX"),
                   ("Taux américain 5 ans (%)", "^FVX"), ("Taux américain 30 ans (%)", "^TYX"),
                   ("VIX à 3 mois", "^VIX3M"), ("Assurance contre un krach (SKEW)", "^SKEW"),
                   ("Nervosité de l'or (GVZ)", "^GVZ"), ("Nervosité du pétrole (OVX)", "^OVX"),
                   ("Obligations d'entreprises fragiles (HYG)", "HYG"), ("Bourse de Shanghai", "000001.SS"),
                   ("Bourse de Hong Kong", "^HSI"), ("Pétrole Brent", "BZ=F")):
        essayer(nom, lambda nom=nom, t=t: yahoo(nom, t))
    base.fixer_meta("sources_barometres", {"ts": ts, "bilan": bilan})
    return bilan


# --- paris publics, positions, résultats d'entreprises --------------------------------------------------
def _issues(e: dict) -> list[tuple[str, float]]:
    """Réponses encore ouvertes d'une question de Polymarket, avec leur probabilité en %."""
    lot = []
    for m in e.get("markets", []):
        if m.get("closed") or not m.get("outcomePrices"):
            continue
        noms, p = json.loads(m["outcomes"]), [float(x) for x in json.loads(m["outcomePrices"])]
        titre = propre(m.get("groupItemTitle") or ("oui" if noms[0] == "Yes" else noms[0]), 60)
        lot.append((titre, round(p[0] * 100, 1)))
    return sorted(lot, key=lambda x: -x[1])[:5]


def collecter_paris_publics(base: Base) -> dict:
    """Polymarket : ce que des gens qui risquent leur argent pensent de l'avenir. Lecture seule, sans compte."""
    bilan, lot = {}, {}
    for theme in ("fed-rates", "economy", "geopolitics", "finance", "commodities", "crypto"):
        try:
            d = _get("https://gamma-api.polymarket.com/events", params={
                "limit": 10, "active": "true", "closed": "false", "order": "volume24hr", "ascending": "false",
                "tag_slug": theme}).json()
            lot[theme] = [{"question": propre(e["title"], 120), "fin": (e.get("endDate") or "")[:10],
                           "volume": round(e.get("volume24hr") or 0), "issues": _issues(e)} for e in d if _issues(e)]
            bilan[theme] = len(lot[theme])
        except Exception as e:  # noqa: BLE001
            bilan[theme] = type(e).__name__
    if lot:
        base.fixer_meta("paris_publics", {"ts": maintenant(), "themes": lot})
    base.fixer_meta("sources_paris_publics", {"ts": maintenant(), "bilan": bilan})
    return bilan


def collecter_positions_crypto(base: Base, symboles: dict[str, str]) -> dict:
    """Contrats à terme de Binance : qui est à l'achat, qui est à la vente, et combien ça coûte de tenir sa position."""
    lot, bilan = {}, {}
    for code, s in symboles.items():
        try:
            f = _get("https://fapi.binance.com/fapi/v1/premiumIndex", params={"symbol": s}).json()
            h = {"symbol": s, "period": "1h", "limit": 25}
            oi = _get("https://fapi.binance.com/futures/data/openInterestHist", params=h).json()
            ls = _get("https://fapi.binance.com/futures/data/globalLongShortAccountRatio", params=h).json()
            tk = _get("https://fapi.binance.com/futures/data/takerlongshortRatio", params=h).json()
            lot[code] = {
                "financement_pct_8h": round(float(f["lastFundingRate"]) * 100, 4),
                "contrats_ouverts_var_24h_pct": round((float(oi[-1]["sumOpenInterest"]) / float(oi[0]["sumOpenInterest"]) - 1) * 100, 2),
                "comptes_acheteurs_pct": round(float(ls[-1]["longAccount"]) * 100, 1),
                "comptes_acheteurs_il_y_a_24h_pct": round(float(ls[0]["longAccount"]) * 100, 1),
                "achats_sur_ventes_agressifs_6h": round(sum(float(x["buyVol"]) for x in tk[-6:]) / sum(float(x["sellVol"]) for x in tk[-6:]), 3)}
            bilan[code] = 1
        except Exception as e:  # noqa: BLE001
            bilan[code] = type(e).__name__
    if lot:
        base.fixer_meta("positions_crypto", {"ts": maintenant(), "lignes": lot})
    base.fixer_meta("sources_positions", {"ts": maintenant(), "bilan": bilan})
    return bilan


def collecter_resultats(base: Base, actions: list[str]) -> dict:
    """Prochaine publication de résultats de chaque entreprise suivie, rangée comme une annonce rouge à son nom : les
    garde-fous des annonces s'appliquent donc tout seuls."""
    import yfinance as yf
    bilan, instant = {}, maintenant()
    for a in actions:
        try:
            d = yf.Ticker(a).get_earnings_dates(limit=8)
            futurs = sorted(int(t.timestamp()) for t in d.index if t.timestamp() > instant)
            base.ecrire("DELETE FROM evenements WHERE devise=? AND ts>? AND id LIKE 'resultats %'", a, instant)
            if futurs:
                base.ecrire("INSERT OR REPLACE INTO evenements VALUES (?,?,?,?,?,?,?)", f"resultats {a} {futurs[0]}", futurs[0], a,
                            f"Résultats trimestriels de {a}", "High", "", "")
            bilan[a] = len(futurs)
        except Exception as e:  # noqa: BLE001
            bilan[a] = type(e).__name__
    base.fixer_meta("sources_resultats", {"ts": instant, "bilan": bilan})
    return bilan


def derniers_barometres(base: Base) -> list[dict]:
    return base.lire("SELECT nom, valeur, detail, MAX(ts) AS ts FROM barometres GROUP BY nom ORDER BY nom")


def evenements(base: Base, debut: int, fin: int, impacts=("High", "Medium")) -> list[dict]:
    q = ",".join("?" * len(impacts))
    return base.lire(f"SELECT * FROM evenements WHERE ts BETWEEN ? AND ? AND impact IN ({q}) ORDER BY ts",
                     debut, fin, *impacts)


if __name__ == "__main__":
    b = Base()
    for f in (collecter_news, collecter_social, collecter_calendrier, collecter_barometres, collecter_paris_publics):
        print(f.__name__, json.dumps(f(b), ensure_ascii=False))
