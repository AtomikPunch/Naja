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

NEWS = {
    "InvestingLive": "https://investinglive.com/feed/",
    "FXStreet": "https://www.fxstreet.com/rss/news",
    "CNBC marchés": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258",
    "MarketWatch": "https://feeds.content.dowjones.io/public/rss/mw_topstories",
    "MarketWatch direct": "https://feeds.content.dowjones.io/public/rss/mw_realtimeheadlines",
    "Investing forex": "https://www.investing.com/rss/news_1.rss",
    "Investing matières": "https://www.investing.com/rss/news_11.rss",
    "Cointelegraph": "https://cointelegraph.com/rss",
    "Réserve fédérale": "https://www.federalreserve.gov/feeds/press_all.xml",
    "BCE": "https://www.ecb.europa.eu/rss/press.html",
    "Google or": "https://news.google.com/rss/search?q=gold+price+when:1d&hl=en-US&gl=US&ceid=US:en",
    "Google Nasdaq": "https://news.google.com/rss/search?q=nasdaq+stocks+when:1d&hl=en-US&gl=US&ceid=US:en",
}
BLUESKY = ["bitcoin", "ethereum", "gold price", "silver price", "nasdaq", "stock market", "eurusd", "usdjpy",
           "forex", "fomc"]
MASTODON = ["bitcoin", "ethereum", "gold", "stocks", "forex", "nasdaq"]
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

    with ThreadPoolExecutor(6) as ex:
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
            c.execute("DELETE FROM evenements WHERE ts BETWEEN ? AND ?", (debut, fin))
            c.executemany("INSERT OR REPLACE INTO evenements VALUES (?,?,?,?,?,?,?)", lignes)
    base.fixer_meta("sources_calendrier", {"ts": maintenant(), "bilan": {"ForexFactory": len(lignes)}})
    return len(lignes)


def calendrier_a_jour(base: Base, instant: int) -> bool:
    """Vrai si le calendrier a été relu depuis moins d'un jour et couvre bien la période en cours."""
    vu = (base.meta("sources_calendrier") or {}).get("ts", 0)
    n = base.un("SELECT COUNT(*) AS n FROM evenements WHERE ts BETWEEN ? AND ?", instant - 4 * 86400, instant + 4 * 86400)["n"]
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

    def yahoo(nom, ticker):
        c = yf.Ticker(ticker).history(period="10d")["Close"].dropna()
        poser(nom, c.iloc[-1], f"{(c.iloc[-1] / c.iloc[-2] - 1) * 100:+.2f} % sur 1 jour, "
                               f"{(c.iloc[-1] / c.iloc[0] - 1) * 100:+.2f} % sur {len(c) - 1} séances")

    essayer("CNN", cnn)
    essayer("Crypto", crypto)
    essayer("Financement", financement)
    for nom, t in (("VIX (nervosité des actions)", "^VIX"), ("Indice dollar DXY", "DX-Y.NYB"),
                   ("Taux américain 10 ans (%)", "^TNX")):
        essayer(nom, lambda nom=nom, t=t: yahoo(nom, t))
    base.fixer_meta("sources_barometres", {"ts": ts, "bilan": bilan})
    return bilan


def derniers_barometres(base: Base) -> list[dict]:
    return base.lire("SELECT nom, valeur, detail, MAX(ts) AS ts FROM barometres GROUP BY nom ORDER BY nom")


def evenements(base: Base, debut: int, fin: int, impacts=("High", "Medium")) -> list[dict]:
    q = ",".join("?" * len(impacts))
    return base.lire(f"SELECT * FROM evenements WHERE ts BETWEEN ? AND ? AND impact IN ({q}) ORDER BY ts",
                     debut, fin, *impacts)


if __name__ == "__main__":
    b = Base()
    for f in (collecter_news, collecter_social, collecter_calendrier, collecter_barometres):
        print(f.__name__, json.dumps(f(b), ensure_ascii=False))
