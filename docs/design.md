# Design TownEngine

Décisions d'architecture actées, servant de référence pour les jalons à venir.

## Principes posés en M0

### Horloge à intervalles
Le temps in-world est stocké en minutes (`YYYY-MM-DD HH:MM`). Tout ce qui dure est un intervalle
`[start, end]` (`end` NULL = en cours) ; seuls les messages de chat sont ponctuels. Les requêtes
se font par chevauchement d'intervalles, jamais par égalité de timestamp. Le temps n'avance que
sur action (message, skip) — jamais en temps réel.

### Transcript immuable, dérivés recalculables
La table `messages` garde tout, verbatim, pour toujours. Tout le reste (faits extraits, résumés,
journal du monde) est une donnée dérivée : chaque ligne dérivée enregistre sa plage source
(`source_message_start/end`), le modèle et la version d'extraction utilisés, et un lien
`superseded_by`. Recalculer = créer de nouvelles lignes et marquer les anciennes ; on ne détruit
jamais, on peut comparer les versions et revenir en arrière.

### Mémoire à trois couches
1. Transcript verbatim (stockage, relecture) — jamais réinjecté en entier.
2. Mémoire (`events`, `interactions`) — ce que le librarian en extrait, injectée au prompt.
3. Prompt — fenêtre récente verbatim + mémoires récupérées par pertinence (participants, lieu,
   fraîcheur, mots-clés ; pas d'embeddings au départ).

## Écoulement du temps

L'avance automatique par message (`minutes_per_message`, M0) est une **heuristique de
confort**, pas une fondation : on ne construit rien d'important dessus. La vraie règle,
à partir de M1 :

- Le temps n'avance **que sur action explicite** : skip local/global, ou avance manuelle
  (contrôles « +15 min / +1 h » dans l'UI).
- Les messages narrateur peuvent porter une indication temporelle (« une heure plus tard ») :
  l'UI permet d'associer une durée à un message de narration, appliquée immédiatement, sans
  appel LLM.
- L'estimation de durée par le LLM n'arrive que lors des skips (qui font déjà un appel pour
  résumer), jamais par message — trop coûteux et trop lent pour un échange de chat.
- La conversation d'une scène peut durer trente minutes in-world comme trois heures : le
  rythme appartient à l'utilisateur, pas au compteur de messages.

`minutes_per_message` reste configurable, avec `0` comme valeur raisonnable (temps en pause
par défaut, avance uniquement manuelle).

## Mutations du monde dirigées par l'IA

Exigence : les histoires produisent des choses inhabituelles qu'on ne peut pas pré-encoder
(enlèvement, nouveau hobby, déménagement, blessure…). Le monde doit pouvoir être **modifié par
l'IA** en réponse, sans intervention manuelle de l'utilisateur sur chaque fiche.

### Concept : le mutateur
Le librarian (extraction de faits) produit non seulement des événements, mais aussi des
**mutations candidates** : des modifications structurées des données du monde.

- Sortie LLM en JSON strict validé par schéma (Pydantic côté serveur). koboldcpp supporte les
  grammaires GBNF / `json_schema` : on contraint syntaxiquement la sortie du modèle local plutôt
  que de compter sur sa discipline.
- Chaque type de mutation a un applier dédié qui vérifie les invariants (pas de chevauchement
  d'intervalles de position, schedule bien formée, lieu existant…).
- Provenance complète comme tout dérivé : plage de messages source, modèle, version, et journal
  consultable. Toute mutation peut être annulée (les anciennes valeurs restent en base).

### Types de mutations initiaux

| Mutation | Effet | Exemple |
|---|---|---|
| `schedule_override` | Exception au schedule récurrent sur une plage de dates | Enlèvement : « du 15 au 22 mars, Mira n'est pas joignable, lieu inconnu » |
| `schedule_add` | Nouvelle règle récurrente | « Mira fait du karaté le mardi 19h » |
| `schedule_remove` | Retire une règle (par identifiant) | Elle a quitté son travail |
| `location_move` | Déplace un personnage (clôture l'intervalle courant, en ouvre un nouveau) | Il déménage |
| `location_create` | Crée un lieu (éventuellement enfant d'un lieu existant) | Préciser l'appartement de Mira |
| `trait_add` | Ajoute un trait/état temporaire ou durable au personnage | Blessé, méfiant envers X |
| `relation_update` | Modifie une relation entre deux personnages | Rupture, brouille |

### Schedule : règles récurrentes + overrides
Le schedule d'un personnage est une liste de règles récurrentes (jours, plage horaire, lieu,
activité) ; la règle la plus spécifique gagne. Les événements inhabituels ne réécrivent pas les
règles : ils créent des **overrides datés** qui leur passent devant sur leur plage. La résolution
à un instant t : overrides actifs d'abord, puis règles récurrentes, puis position courante.

### Garde-fou : application réversible, revue optionnelle
Par défaut les mutations validées par le schéma sont appliquées et journalisées (le monde vit).
Un mode « revue » peut être activé : les mutations restent en attente et l'utilisateur les
valide depuis l'UI. L'utilisateur reste le maître du monde : il peut toujours éditer ou annuler
une mutation à la main.

### Intégration dans les jalons
- M2 (librarian) pose l'extraction et la provenance.
- Les mutations arrivent avec le skip local/global (M1/M3) : c'est pendant les sauts de temps
  que le monde change hors écran. Le skip local produit des mutations ciblées sur les personnages
  de la scène ; le skip global peut en produire pour tous.
- `schedule_override` est requis dès M1 (sinon un perso enlevé continuerait d'aller au bureau).
