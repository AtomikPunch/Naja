# Protocole de mesure, saison 2

Écrit le 18/12/2026, avant le premier pari de la saison 2. Il fixe à l'avance ce qui compte comme une preuve. Le changer après avoir vu les résultats lui enlèverait toute valeur.

## Pourquoi une nouvelle saison

La saison 1 (15 au 18/12/2026, 7 agents, 8 marchés, voir [PROTOCOLE.md](PROTOCOLE.md)) mesurait un autre système. Mélanger ses paris avec ceux de 28 agents sur 32 marchés ne dirait plus rien sur aucun des deux. Donc :

- la saison 1 s'arrête. Sa base `donnees/essaim.db` est gardée telle quelle, et ses derniers paris sont suivis jusqu'au bout ;
- la saison 2 repart de 10 000 € fictifs, avec sa propre base `donnees/saison2.db` et un compteur à zéro ;
- tout grand changement futur du système ouvre une saison 3. On ne corrige pas une saison en cours parce qu'elle perd.

Chaque saison est un nouvel essai, et plus on fait d'essais, plus l'un d'eux peut réussir par chance. Ce protocole garde donc le compte : **la saison 2 est le deuxième essai**. Si elle réussit, il faudra le dire avec elle.

## La question

La même : des agents Claude savent-ils choisir un sens mieux que le hasard, et gagner de l'argent après les frais ? Un backtest ne peut pas répondre, parce que Claude connaît déjà une partie du passé. Seul le direct compte.

## Les concurrents

| Concurrent | Rôle |
|---|---|
| L'Essaim | les 28 agents, 0,75 % du labo risqué par pari, 8 paris ouverts et 12 paris par jour au plus |
| Le Singe | les mêmes paris, au même moment, avec un sens tiré à pile ou face (moyenne exacte des deux sens) |
| Trois robots | des règles de day trading sans Claude, figées |
| Le Socle | le portefeuille long terme |
| Le Paresseux | acheter le S&P 500 le premier jour et dormir |

## Feu vert pour reparler d'argent réel

Les trois conditions de la saison 1, sans changement. Toutes les trois ensemble, jugées **seulement** à 100, 200 et 400 paris terminés, jamais entre deux :

1. le résultat moyen par pari, frais compris, est positif avec t ≥ 2,5 ;
2. l'écart moyen avec le Singe est positif avec t ≥ 2,5 ;
3. au moins 90 jours se sont écoulés depuis le départ de la saison 2.

(t mesure à quel point un résultat dépasse ce que la chance seule produirait. À 2,5, la chance seule y arrive environ une fois sur cent par test.)

Les paris du même jour comptent comme un seul paquet de preuves. Un point de contrôle porte sur les 100 (200, 400) premiers paris décidés, se calcule une seule fois et ne bouge plus.

Sans ces trois conditions, la réponse est non.

## Règles du jeu

Celles de la saison 1, inchangées : exécution à la première bougie après la décision, frais comptés plutôt trop que pas assez, stop prioritaire en cas de doute, écarts de contrat effacés, limites de perte qui restent fermées, tous les paris gardés, y compris les refusés. Le moteur d'exécution (`courtier.py`) et la mesure (`arene.py`) n'ont pas changé d'une ligne.

Ce qui est nouveau :

- **24 marchés de plus.** Leurs frais sont des estimations prudentes, fixées dans `config.py` avant le premier pari. Les frais des 8 marchés d'origine n'ont pas bougé.
- **Un jury.** Un pari n'est pris que si deux juges au moins disent oui. Ils partent de la chance du même pari pris au hasard, mesurée par le code sur les 75 derniers jours. Avec leur chance médiane, le gain attendu, frais et nuits compris, ne doit pas passer sous -0,05 R. Ce petit déficit est toléré parce qu'en argent fictif un pari pris apprend plus qu'un pari refusé ; le verdict, lui, compte tous les frais. Puis les garde-fous écrits en code ont le dernier mot.
- **Pas deux fois le même pari.** Le code refuse un pari sur un marché qui bouge comme un marché déjà parié dans le même sens (corrélation au-dessus de 0,75 sur 30 jours).
- **Les paris du jour sur les actions et les indices européens** sont fermés dix minutes avant la clôture de leur bourse.

## Ce que la coach a le droit de faire

- Corriger tout de suite un défaut de **méthode** mesuré par le code : scores trop petits pour être jugés, conviction toujours identique, juge qui dit toujours oui. Ces défauts se voient sans regarder les gains.
- Mettre une nouvelle consigne à l'essai dans un **duel** contre l'ancienne : mêmes marchés, même moment, 4 à 10 jours. La version à l'essai n'influence aucun pari. Le code désigne le gagnant.
- Changer la consigne d'une stratège, d'un juge ou de l'avocate après au moins 10 paris terminés.
- Écrire le cahier de leçons que lisent les stratèges et les juges.

Elle ne peut toucher ni aux garde-fous, ni aux frais, ni à ce protocole. Ses changements ne remettent pas le compteur à zéro : on juge le système entier, coach comprise.

## Ce qui peut changer en cours de saison

Le rythme des conseils (`mode`) et le nombre d'agents au travail en même temps, parce qu'ils dépendent du quota de l'abonnement et non des résultats. Une vraie erreur de code se corrige avec une ligne datée ci-dessous. Rien d'autre.

## Historique

- 18/12/2026, première version, avant le premier pari de la saison 2.
- 18/12/2026, le même jour : trois conseils d'essai ont servi à la mise au point, dans une copie à part. Aucun pari n'y a été pris. La tolérance de -0,05 R du jury a été fixée à ce moment-là, sans aucun résultat à regarder.
