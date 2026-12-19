# Design TownEngine

Décisions d'architecture actées, servant de référence pour les jalons à venir.

## Principes posés en M0

### Horloge à intervalles
Le temps in-world est stocké en minutes (`YYYY-MM-DD HH:MM`). Tout ce qui dure est un intervalle
`[start, end]` (`end` NULL = en cours) ; seuls les messages de chat sont ponctuels. Les requêtes
se font par chevauchement d'intervalles, jamais par égalité de timestamp. Le temps n'avance que
sur action (message, skip) — jamais en temps réel.

### Transcript conservé, dérivés recalculables
La table `messages` garde tout, verbatim. Le transcript est **éditable tant que la scène est en
cours** (mode « édition » : suppression, édition, rejeu — curation manuelle, comme les autres
moteurs de RP) ; une fois la scène terminée (extraction, transition), il devient fixe : c'est la
matière première dont les dérivés gardent la provenance. Les dérivés (faits extraits, résumés,
journal du monde) restent des données dérivées : chaque ligne enregistre sa plage source
(`source_message_start/end`), le modèle et la version d'extraction utilisés, et un lien
`superseded_by`. Recalculer = créer de nouvelles lignes et marquer les anciennes ; on ne détruit
jamais une donnée dérivée, on peut comparer les versions et revenir en arrière. Les trous d'ids
laissés par une suppression sont tolérés : ils ne sont que de la provenance.

### Mémoire à trois couches
1. Transcript verbatim (stockage, relecture) — jamais réinjecté en entier.
2. Mémoire (`events`, `interactions`) — ce que le librarian en extrait, injectée au prompt.
3. Prompt — fenêtre récente verbatim + mémoires récupérées par pertinence (participants, lieu,
   fraîcheur, mots-clés ; pas d'embeddings au départ).

### Modèle des faits unifié (décision livrée)

Décision de design, en trois niveaux strictement séparés :

1. **Ce qu'on enregistre** — un énoncé + ses sujets + un intervalle de validité (`facts`).
   Trois formes d'intervalle : ouvert (fin inconnue), borné (fin connue), ponctuel
   (début = fin = une occurrence). La nature (state / belief / goal / fact) est un attribut
   de l'énoncé, pas un type de rangée. Un état ponctuel et un événement sont le même objet.
2. **Comment ça arrive** — l'utilisateur (fiche), le librarian (extraction), le mutateur
   (mutations), le designer (création) : tous écrivent via `app/facts.py`, qui possède la table.
3. **Ce qui va dans le prompt** — lecture seule via `query` / `memory_facts` : ouverts
   state/belief/goal → contexte (« Depuis X : … ») ; faits fermés ou instantanés → souvenirs
   (la trace reste tant qu'elle est pertinente, sans mécanisme supplémentaire) ; journal
   technique (mutation/skip) exclu des souvenirs.

`character_traits` et `events` sont fusionnés dans `facts` (migration de données one-time via
`PRAGMA user_version`, anciennes tables dormantes). `interactions` et `relations` gardent leur
table (occurrences multi-sujets avec source transcript ; lien à deux) mais relèvent du même
concept — fusion possible plus tard si besoin.

### Vue du personnage (décision livrée)

Le prompt actuel balance relations/faits/croyances/schedule directement : c'est une vue du monde,
pas encore une sélection. La construction est donc découpée pour garder cette évolution ouverte :

1. **`character_view.world_state`** lit l'état du monde et produit un **instantané sérialisable en
   JSON** (identité, lieu + depuis, occupants du lieu avec durée ou « vient d'arriver », activité,
   notes ouvertes avec durée, relations ouvertes, routine) — aucune mise en forme.
2. **`character_view.render`** transforme l'instantané en markdown (sections État actuel / Ce que
   tu sais et crois / Tes buts / Relations / Situation — la Situation liste aussi les personnes
   présentes dans le lieu avec leur durée de présence, « vient d'arriver » sous 15 minutes).
   Sélection aujourd'hui déterministe et raisonnable (15 notes ouvertes, relations ouvertes).
3. **`prompt.build_system_prompt`** assemble : en-tête, style, règles du monde, personnage,
   **« L'histoire de {nom} (extraits du journal) »** (souvenirs placés directement sous le
   personnage, chaque entrée datée avec une aide temporelle « il y a … » — minutes exactes
   sous une heure, sinon le vocabulaire relatif), « Comment incarner », vue du personnage,
   éléments de scène (lieu, interlocuteur, multi-persos), marqueur de fin, instructions
   de réplique.

La couture est entre 1/2 et 3 : un sélecteur LLM pourrait lire l'instantané (1) et produire
lui-même la partie personnage du prompt avec les infos qu'il juge pertinentes, sans toucher au
reste. Pas de LLM ici tant que ça n'apporte rien.

### Fermetures à l'extraction (décision livrée)

Le librarian voit désormais les **notes actuelles** et **relations actuelles** dans son contexte
et propose un bloc `closes` : une note qui n'est plus vraie est fermée (`end_time` = fin des
échanges) avec une `trace` optionnelle — ce qui reste vrai ensuite (ex. « ancienne étudiante de
l'université Volta ») est inséré comme nouveau fait ouvert, sinon la note disparaît du contexte
et ne survit que comme souvenir. Une relation devenue sans objet est fermée (`a` + `b`, note
facultative) ; un statut qui **change** reste une `relation_update` (elle ferme et recrée déjà).
Les fermetures passent par la popup de revue (section « Fermetures », éditables et supprimables)
comme les autres propositions.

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
| `schedule_override` | Exception au schedule récurrent sur une plage de dates, plage horaire optionnelle (`start_time`/`end_time`) | Enlèvement : « du 15 au 22 mars, Mira n'est pas joignable, lieu inconnu » ; entretien : « le 16 mars de 14:00 à 15:00, Mira est à la Tour Meridian » |
| `schedule_add` | Nouvelle règle récurrente | « Mira fait du karaté le mardi 19h » |
| `schedule_remove` | Retire une règle (par identifiant) | Elle a quitté son travail |
| `location_move` | Déplace un personnage (clôture l'intervalle courant, en ouvre un nouveau) | Il déménage |
| `location_create` | Crée un lieu (éventuellement enfant d'un lieu existant) | Préciser l'appartement de Mira |
| `trait_add` | Ajoute une note typée au personnage (`note_kind` : state / belief / goal) | Blessé, méfiant envers X, croit que Mira a été enlevée |
| `relation_update` | Modifie une relation entre deux personnages | Rupture, brouille |

### Schedule : règles récurrentes + overrides
Le schedule d'un personnage est une liste de règles récurrentes (jours, plage horaire, lieu,
activité) ; la règle la plus spécifique gagne. Les événements inhabituels ne réécrivent pas les
règles : ils créent des **overrides datés** qui leur passent devant sur leur plage. La résolution
à un instant t : overrides actifs d'abord, puis règles récurrentes, puis position courante.

### Overrides horodatés (décision livrée)
Un override peut porter une plage horaire optionnelle (`start_time`/`end_time`, `HH:MM`) en plus
de sa plage de dates : un entretien 14:00–15:00 ne bloque plus la journée entière, en dehors du
créneau l'emploi du temps habituel reprend. Sans heures, l'override couvre des journées entières
(comportement d'origine). Le mutateur invite le LLM à remplir les heures pour tout événement
ponctuel (entretien, rendez-vous, apéro) — l'invité reprend sa vie normale avant/après. Les
bornes horaires des overrides alimentent aussi la découpe des plans dans le skip (`plan_interval`)
pour des positions exactes.

### Notes typées (décision livrée)
Ce qu'un personnage porte en tête est stocké dans `character_traits` avec un `kind` :
- `belief` : ce qu'il croit vrai ou faux — une info apprise, une rumeur ;
- `goal` : un but, un projet, une intention ;
- `state` : son état courant (défaut, colonne migrée).

Le librarian (version 2) extrait un bloc `notes` du transcript ; les notes vivent en intervalles
comme le reste, sont éditables dans la fiche (CRUD complet) et sont injectées dans le prompt du
chat groupées par kind (« État actuel », « Ce que tu sais et crois », « Tes buts »). La création
assistée peut pré-remplir des beliefs/goals cohérents avec le monde.

### Garde-fou : application réversible
Par défaut les mutations validées par le schéma sont appliquées et journalisées (le monde vit).
L'utilisateur reste le maître du monde : il peut toujours éditer ou annuler une mutation à la
main. Le mode « revue » global envisagé au départ (mutations en attente, validation depuis l'UI)
est écarté : une refonte plus profonde du système de mutations est préférée si le besoin se fait
sentir.

### Revue des extractions (décision livrée)
Chaque extraction (bouton « Extraire les faits », fin de scène, skip local et global) passe
désormais par une étape de revue : le librarian propose (sans rien écrire), une popup affiche
interactions, faits, notes typées et fermetures — chaque item est éditable, supprimable, et on
peut ajouter une note. Les mutations proposées ne sont pas revues : elles sont appliquées telles
quelles. La section « Statuts modifiés » n'affiche que les personnages touchés par
l'extraction, avec le temps (« depuis X ») et la nature de chaque changement :
ajouté (vert), modifié (orange, avec l'ancien → nouveau), supprimé (rouge, barré).
« Appliquer » écrit la version corrigée ; « Ignorer » n'écrit rien mais marque
les messages analysés comme traités (avancement de `last_extracted_id`). Le vieux flux
auto-appliqué reste disponible via `POST /api/sessions/{id}/extract`.

Le parsing des réponses du LLM (`app/json_reply.py`) tolère le mode thinking : segments
`<|channel>thought ... <channel|>` retirés, blocs ```json``` et objets équilibrés extraits
comme candidats, dernier candidat valide retenu (l'auto-correction du modèle est la meilleure).
Si rien n'est exploitable (réponse tronquée), la revue affiche un message explicite au lieu
d'une popup vide, avec la réponse brute reçue du LLM repliable (debug) ; l'archiviste dispose
d'un budget de génération élargi (6144 tokens) et son prompt impose un raisonnement bref avec
UN SEUL bloc JSON final.

Visibilité des erreurs : le logger `townengine` trace toute exception avalée (extractions des
sauts, tri des co-présences, analyse Kev) et le frontend affiche toute erreur JS non gérée dans
une bannière rouge fixe. Les extractions qui échouent le signalent aussi dans le statut de
session ou les événements `status` des sauts.

### Intégration dans les jalons
- M2 (librarian) pose l'extraction et la provenance.
- Les mutations arrivent avec le skip local/global (M1/M3) : c'est pendant les sauts de temps
  que le monde change hors écran. Le skip local produit des mutations ciblées sur les personnages
  de la scène ; le skip global peut en produire pour tous.
- `schedule_override` est requis dès M1 (sinon un perso enlevé continuerait d'aller au bureau).

## Mondes multiples (décisions livrées)

Un monde = une base SQLite + une horloge + des règles. Décisions :

- **Registre explicite** (`data/worlds.json`) plutôt que convention de fichiers : noms libres,
  slug uniquement pour le nom de fichier, base héritée `data/townengine.db` enregistrée
  automatiquement au premier lancement (zéro migration pour l'utilisateur).
- **Changement de monde à chaud** : rebind de `(conn, clock)` dans la factory `create_app` ; les
  routes lisent la variable à l'appel. Pas de multi-utilisateur : le monde courant est global au
  serveur, persisté dans le registre.
- **Règles par monde, dans la base** (table `world_rules`) : elles font partie de la définition du
  monde, pas de la config. Le fichier `data/world_rules.md` (M0) n'est plus qu'une source
  d'import initial. Elles restent injectées dans le prompt du chat.
- **Duplication = définition sans partie jouée** : lieux, personnages (positions actuelles
  ré-ancrées au départ de la nouvelle timeline), schedules, overrides, traits, relations et
  règles sont copiés ; sessions, messages, journal, interactions et mutations ne le sont pas.
  Les ids sont préservés pour garder les références internes cohérentes.
- La session restaurée par le navigateur est liée au monde (clé `townengine_world` dans
  `localStorage`) : jamais de reprise croisée entre mondes.

## Création assistée de personnage (décisions livrées)

L'utilisateur donne les gros traits ; deux appels LLM :

1. **Recherche** : le modèle examine l'état du monde (personnages + positions, lieux avec
   hiérarchie, schedules, faits récents du journal) et produit des notes d'intégration.
2. **Création** : enrichi des notes, il produit le JSON complet — description, personnalité,
   domicile (réutilisé si existant, sinon créé avec parent), schedules (lieux existants
   uniquement, couvrant travail + retour domicile), relations (personnages existants uniquement,
   status court, détail dans la note), occupations en notes état (travail, rôle dans le monde),
   notes belief/goal cohérentes avec le monde et une intro inscrite au journal du monde.

Toute l'application passe par `apply_mutation` : mêmes validations, même journal, rejets tracés.
Si l'appel de recherche échoue, la création continue sans notes.

Le même moteur est réutilisé pour **adapter un personnage existant** (`POST
/api/characters/{id}/adapt`, instruction libre : nouveau travail, déménagement, changement de
rythme…) — mêmes validations, même journal.

## UI (décisions livrées)

- Panneau gauche toujours visible : horloge + contrôles de temps, onglets Session / Lieux /
  Personnages / Journal.
- Les fiches détaillées vivent dans l'écran principal, pas dans le panneau (trop étroit) :
  clic sur un personnage → fiche en deux colonnes (infos + notes + déplacement à gauche, emploi
  du temps + exceptions + calendrier à droite), retour au chat par bouton.
- « Son histoire » (décision livrée) : en bas de fiche, un fil chronologique par personnage —
  faits du journal, interactions, déplacements — avec les trajets masquables (filtre), pour lire
  la vie d'un perso sans relire le journal global.
- Calendrier hebdomadaire visuel (décision livrée) : grille lun→dim × 0h→23h au-dessus de la
  liste des règles, ancrée sur la semaine in-world courante — un bloc coloré par règle et par
  jour (teinte stable par lieu, survol = détail) et les exceptions de la semaine en blocs
  pointillés (créneau horaire si l'override en porte un, journée entière sinon) — présentation
  seule, non éditable.
- Édition inline (décision livrée) : règles récurrentes et exceptions s'éditent dans le même
  formulaire que leur création (bandeau « Modification de l'entrée #id », Annuler,
  réinitialisation si l'entrée est supprimée) ; idem pour les notes typées.
- Gestion des mondes : page indépendante (`/worlds.html`), pas une popup — liste, ouverture,
  création, édition des règles de chaque monde, duplication.

## Anti-répétition (décisions livrées)

Problème constaté : les personnages se figent sur un squelette de message (même réaction
physique, même geste rituel, même ouverture, seuls les mots varient), redécrivent la scène
sans changement et réexpriment un état stable — du remplissage.

- Détection déterministe (décision livrée) : un module Python (`variation.py`, sans LLM)
  compare les 3 dernières répliques du personnage — forme (suite des segments action/dialogue)
  et ouverture (première phrase). Forme figée ou ouvertures identiques → contre-ordre aléatoire
  injecté dans le prompt (« Pour cette réplique uniquement : commence par du dialogue… »).
  Le contre-ordre ne recommande jamais la structure déjà utilisée.
- Contrôleur narratif simplifié (décision livrée) : Kev passe de 8 questions nuancées à 3
  questions binaires en `noul` (`short`, `changed`, `act`) — un petit modèle juge mal le degré
  mais bien le oui/non. Le guide dérivé n'ajoute que des lignes utiles (réplique courte,
  « rien n'a changé : ne redécris ni la scène ni ton état », « fais agir le personnage ») et
  est injecté dans le prompt principal. Deux interrupteurs : `[variation] enabled` et
  `[kev] guide` (tous deux vrais par défaut), pour tester chaque technique séparément.

La référence technique complète (modules, tables, endpoints, conventions) est dans
[architecture.md](architecture.md).
