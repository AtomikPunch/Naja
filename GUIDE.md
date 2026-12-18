# L'Essaim : guide d'utilisation

Sept agents Claude lisent les marchés toute la journée et prennent des paris **en argent fictif**. Le but : savoir, preuves à l'appui, s'ils sont meilleurs que le hasard. À côté, une poche long terme suit des règles déjà testées.

Aucun code de ce dossier ne sait passer un ordre réel.

## Lancer

```
python lancer.py
```

Ou double-clic sur `lancer.bat`. Le premier lancement prépare tout et prend une à trois minutes. Ensuite, le tableau de bord s'ouvre sur http://127.0.0.1:8777 le laboratoire de backtest sur http://127.0.0.1:8777/labo et le jeu sur http://127.0.0.1:8777/jeu.

Le tableau de bord montre les prix en bougies avec l'entrée, le stop et l'objectif de chaque pari, les agents au travail en direct, les paris avec leur raison, et la performance comparée au singe. L'or, l'argent et le Nasdaq ont 10 à 20 minutes de retard : c'est la limite des cours gratuits.

Pour arrêter : Ctrl+C dans la fenêtre noire. Rien n'est perdu, les paris ouverts sont recalculés au prochain lancement.

Il faut :
- le PC allumé (la mise en veille est bloquée tant que l'Essaim tourne) ;
- Claude Code installé et connecté à ton abonnement.

## Le laboratoire de backtest

http://127.0.0.1:8777/labo, ou `python lancer.py --labo` pour l'ouvrir seul, sans les agents et sans consommer de quota. À ne pas confondre avec « le labo », la poche de 2 000 € des agents : le laboratoire ne touche jamais à leurs paris.

| Onglet | À quoi il sert |
|---|---|
| Backtest | 27 stratégies d'entrée (support et résistance, Bollinger, RSI, Ichimoku, annonces, marché chinois...), 9 filtres, stops et objectifs réglables, 8 marchés, 5 unités de temps |
| Tout balayer | essaie tout le catalogue d'un coup et compare le résultat à ce que donnerait la chance seule |
| Fondamental | heures des places, annonces à venir, baromètres, habitudes de chaque marché, et une lecture du moment par Claude |
| S'entraîner | des moments du passé, date cachée : tu décides au ressenti, et ton talent est comparé à pile ou face |

La bonne façon de s'en servir :

1. écris l'idée avant de tester : pourquoi ça marcherait ?
2. teste. La recherche s'arrête volontairement fin 2022 ;
3. regarde les sept contrôles. Plus tu essaies de réglages, plus la solidité exigée monte, car à force d'essayer on tombe sur des coups de chance ;
4. demande l'avis de l'IA, et essaie ses idées avec leur bouton ;
5. seulement si tout passe, ouvre le coffre : c'est l'examen sur 2023 à aujourd'hui, des années que la stratégie n'a jamais vues. Regarder le coffre puis changer les réglages annule sa valeur ;
6. la suite d'un examen réussi est un essai en argent fictif, pas en argent réel.

Ce qu'il faut savoir sur les données : prix de HistData (depuis 2010) et de Binance (cryptos, depuis août 2017), Nasdaq depuis 2019 seulement. Les prévisions et résultats des annonces s'arrêtent en avril 2025 ; après, seules les dates américaines sont connues. Les frais sont ceux de l'Essaim, avec un écart cinq fois plus grand autour de 23 h, quand les banques changent de journée.

Les essais sont gardés dans `donnees/labo.db`. Pour remettre les prix à neuf : `.venv/Scripts/python recherche/telecharger_histdata.py EURUSD GBPUSD USDJPY XAUUSD XAGUSD NSXUSD BTCUSDT ETHUSDT`, puis `.venv/Scripts/python -m essaim.historique`.

## Consommation de Claude

| Mode | Un conseil d'agents toutes les | Appels maximum par jour |
|---|---|---|
| `max` (par défaut) | 20 minutes | 500 |
| `normal` | 45 minutes | 220 |
| `eco` | 2 h 30 | 70 |

```
python lancer.py --mode eco
```

L'Essaim partage le quota de ton abonnement avec tes autres sessions Claude. S'il est épuisé, les agents se mettent en pause et réessaient toutes les 30 minutes. Les prix et les paris ouverts restent suivis.

## Qui fait quoi

| Agent | Rôle |
|---|---|
| Sonde des réseaux | lit Bluesky, Mastodon, 4chan /biz et les indices de peur |
| Lectrice de news | lit une douzaine de fils de presse financière, la Fed et la BCE |
| Veilleuse d'annonces | prépare deux scénarios par annonce économique importante |
| Technicienne | lit les prix : élan, agitation, position dans la fourchette |
| Stratège | reçoit les quatre rapports et propose de zéro à trois paris |
| Avocate du diable | attaque chaque pari et refuse ceux qui ont un vrai défaut |
| Gardienne du risque | du code simple, sans Claude, qui a toujours le dernier mot |
| Coach | chaque soir à 22 h 15, relit les résultats et corrige les consignes des autres |

Les quatre premières travaillent en même temps. Marchés suivis : euro/dollar, livre/dollar, dollar/yen, or, argent, Nasdaq, bitcoin, ether.

## L'argent fictif

10 000 € au départ, en deux poches :

- **le socle, 8 000 €** : actions, obligations, or et bitcoin, avec des règles qui changent rarement de position ;
- **le labo, 2 000 €** : les paris des agents. Chacun risque 0,75 % du labo, soit 15 €.

Pour savoir si les agents ont du talent, on les compare à un singe (le même pari, sens tiré à pile ou face), à trois robots simples et au S&P 500 acheté une fois pour toutes. La règle du jugement a été écrite avant de commencer, dans `PROTOCOLE.md`.

## Et les 10 € par jour ?

Avec la poche long terme, 10 € par jour après impôt demandent un capital d'environ 49 000 € si les années 2020 à 2026 se répètent, ou 98 000 € avec l'hypothèse prudente (5,4 % par an). Les agents n'ont encore rien prouvé : ils comptent pour zéro.

## Commandes utiles

| Commande | Effet |
|---|---|
| `python lancer.py --labo` | ouvre seulement le laboratoire de backtest, sans les agents |
| `python lancer.py --etat` | affiche l'état et s'arrête |
| `python lancer.py --conseil` | réunit un seul conseil et s'arrête |
| `python lancer.py --sans-claude` | suit les prix et les paris sans appeler Claude |
| `python lancer.py --reprendre` | relance le labo après un arrêt pour 20 % de perte |

Les réglages sont dans `config.toml`. Les données sont dans `donnees/essaim.db` : une copie de ce fichier suffit comme sauvegarde, Essaim arrêté.

## Limites

- Reddit et StockTwits refusent les robots : ils ne sont pas lus.
- Les prix de l'or, de l'argent et du Nasdaq arrivent avec environ dix minutes de retard. Un ordre n'est donc exécuté que sur un prix postérieur à la décision.
- Les frais sont des estimations prudentes, pas ceux d'un courtier précis.
- Ceci n'est pas un conseil en investissement.
