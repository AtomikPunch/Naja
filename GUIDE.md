# L'Essaim : guide d'utilisation

Vingt-huit agents Claude lisent 32 marchés toute la journée, en discutent entre eux et prennent des paris **en argent fictif**. Le but : savoir, preuves à l'appui, s'ils sont meilleurs que le hasard. À côté, une poche long terme suit des règles déjà testées.

Aucun code de ce dossier ne sait passer un ordre réel.

## Lancer

```
python lancer.py
```

Ou double-clic sur `lancer.bat`. Le premier lancement prépare tout et prend une à trois minutes. Ensuite, le tableau de bord s'ouvre sur http://127.0.0.1:8777 le laboratoire de backtest sur http://127.0.0.1:8777/labo et le jeu sur http://127.0.0.1:8777/jeu. Le jeu raconte un conseil de la saison 1, quand il n'y avait que sept agents.

Le tableau de bord montre les prix avec l'entrée, le stop et l'objectif de chaque pari, les agents au travail en direct, ce qu'ils s'écrivent, leurs avis sur chaque marché, les votes du jury, les progrès de la coach et la performance comparée au singe. Clique sur un agent, un marché ou un pari pour lire le détail. Sauf pour les monnaies et les cryptos, les cours gratuits ont 10 à 20 minutes de retard.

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

Mesuré le 18/12/2026 : un conseil demande environ 31 appels, dure deux minutes et consomme l'équivalent de 2,50 $ au tarif de l'API. Tu ne paies pas cette somme : elle est prise sur le quota de ton abonnement.

| Mode | Un conseil toutes les | Équivalent par jour |
|---|---|---|
| `mega` (par défaut) | 40 minutes | environ 60 $ |
| `max` | 1 heure | environ 35 $ |
| `normal` | 2 heures | environ 18 $ |
| `eco` | 4 heures | environ 10 $ |

Le mode `mega` est passé de 45 à 40 minutes le 23/12/2026, parce que le quota de l'abonnement est doublé jusqu'au 04/01/2027 à 1 h. Ensuite, remettre 45 dans `config.toml`. Un conseil réel consomme plutôt 3 $.

À titre de comparaison, la saison 1 consommait environ 8 $ par jour.

```
python lancer.py --mode normal
```

**L'Essaim partage le quota avec tes autres sessions Claude.** S'il est épuisé, les agents s'arrêtent, mais ton Claude Code aussi, jusqu'à la recharge. L'Essaim réessaie toutes les 30 minutes, et chaque quota atteint ralentit les conseils pendant trois jours (deux fois, trois fois, quatre fois au plus). Si ça te bloque, passe en mode `normal`. Les prix et les paris ouverts restent suivis dans tous les cas.

Si Claude te déconnecte, un cadre rouge l'indique en haut de la page : ouvre un terminal, tape `claude` puis `/login`. Les agents reprennent tout seuls.

## Comment se passe un conseil

| Étage | Qui | Ce qui s'y passe |
|---|---|---|
| 1. Lecture | 9 lectrices | chacune sa matière : réseaux, presse, annonces, prix, banques centrales, politique mondiale, positions des grands fonds, liens entre marchés, situations passées ressemblantes |
| 2. Spécialistes | 7 spécialistes | dollar et Europe, Pacifique, métaux, énergie, indices, géants de la tech, cryptos. Elles lisent les rapports et s'écrivent des messages |
| 3. Débat | les mêmes | chacune lit toutes les autres, répond aux messages, cherche le meilleur argument contre elle et corrige ses avis |
| 4. Stratégie | 3 stratèges, 1 gardienne | une suit les tendances, une cherche les excès, une ne parie que sur du nouveau. La gardienne surveille les paris ouverts |
| 5. Contrôle | 1 avocate, 3 juges | l'avocate attaque chaque pari, puis les juges votent sans se voir : il faut deux oui sur trois |
| 6. Mémoire | 1 greffière | elle écrit ce que le prochain conseil doit savoir et pose des alertes de prix |

Puis du code simple, sans Claude, a toujours le dernier mot : taille, frais, marges, paris en double, limites de perte.

Entre les conseils, la **Sentinelle** lit les nouveaux titres toutes les dix minutes et peut réunir un conseil d'urgence. La **Légiste** examine chaque pari terminé et en tire une leçon.

## Comment la coach fait progresser les agents

Elle passe à 13 h et à 22 h 15. Sur l'argent gagné, il faut des dizaines de paris avant de conclure quoi que ce soit, et elle le dit. Mais elle n'attend plus pour agir :

- **défauts de méthode** : le code mesure ce qui se voit sans attendre un résultat (scores trop petits ou tous identiques, conviction figée, juge qui dit toujours oui). Elle corrige la consigne aussitôt ;
- **duels** : sa nouvelle idée travaille en parallèle de l'ancienne, sur les mêmes marchés au même moment, sans influencer les paris. Après 4 à 10 jours, le code compte les points et garde la meilleure ;
- **cahier de leçons** : tiré des autopsies, lu par les stratèges et les juges avant chaque décision.

## Questionner l'Essaim depuis Claude Code

Le projet contient un petit serveur MCP. Ouvre Claude Code dans ce dossier, accepte le serveur `essaim` quand il te le demande (une seule fois), puis pose tes questions :

- « que pense l'Essaim du pétrole ? »
- « pourquoi ce pari sur l'or a été refusé ? »
- « qu'est-ce que la coach a appris cette semaine ? »

Il est en lecture seule : il ne peut ni parier, ni changer un réglage. Et les agents n'ont pas accès à des serveurs MCP, exprès. Ils lisent des textes venus d'internet, qui peuvent contenir des pièges : un agent sans aucun outil ne peut rien faire de mal.

## Les marchés

| Famille | Marchés |
|---|---|
| Monnaies | euro/dollar, livre/dollar, dollar/yen, dollar australien, dollar néo-zélandais, dollar canadien, franc suisse, euro/livre, euro/yen |
| Métaux | or, argent, platine, cuivre |
| Énergie | pétrole, gaz naturel |
| Indices | Nasdaq, S&P 500, Russell 2000, Nikkei, DAX, CAC 40 |
| Taux | obligation américaine à 10 ans |
| Actions | Nvidia, Apple, Microsoft, Amazon, Meta, Tesla |
| Cryptos | bitcoin, ether, solana, XRP |

## L'argent fictif

10 000 € au départ, en deux poches :

- **le socle, 8 000 €** : actions, obligations, or et bitcoin, avec des règles qui changent rarement de position ;
- **le labo, 2 000 €** : les paris des agents. Chacun risque 0,75 % du labo, soit 15 €. Huit paris ouverts au plus.

Pour savoir si les agents ont du talent, on les compare à un singe (le même pari, sens tiré à pile ou face), à trois robots simples et au S&P 500 acheté une fois pour toutes. La règle du jugement a été écrite avant de commencer, dans `PROTOCOLE_SAISON2.md`.

La **saison 1** (15 au 18/12/2026, 7 agents, 8 marchés) est terminée et rangée dans `donnees/essaim.db`. La saison 2 repart de 10 000 € avec sa propre base : mélanger les résultats de deux systèmes différents ne voudrait rien dire.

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

Les réglages sont dans `config.toml`. Les données sont dans `donnees/saison2.db` : une copie de ce fichier suffit comme sauvegarde, Essaim arrêté.

## Limites

- Reddit et StockTwits refusent les robots : ils ne sont pas lus.
- Plus d'agents ne veut pas dire plus de gains. Ils lisent tous des nouvelles publiques avec le même cerveau : ils peuvent se tromper tous ensemble. C'est pour ça qu'on mesure.
- Les prix des métaux, de l'énergie, des indices et des actions arrivent avec environ dix minutes de retard. Un ordre n'est donc exécuté que sur un prix postérieur à la décision.
- Les frais sont des estimations prudentes, pas ceux d'un courtier précis.
- Ceci n'est pas un conseil en investissement.
