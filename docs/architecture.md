# Architecture TownEngine — référence

État livré après M5 + UI + mondes multiples + notes typées + overrides horodatés. Ce document sert
de carte pour faire évoluer chaque brique indépendamment.

## Vue d'ensemble

Un seul process FastAPI, une base SQLite **par monde**, un client LLM (koboldcpp, streaming SSE).
Le monde courant est une paire `(conn, clock)` rebindée à chaud quand on change de monde ; les
routes la lisent à l'appel, aucun redémarrage n'est nécessaire.

```
Navigateur
├── /            → static/index.html + app.js   (jeu : panneau gauche + chat + fiche personnage)
└── /worlds.html → static/worlds.html + worlds.js (gestion des mondes)
        │  fetch /api/…
FastAPI (app/main.py, create_app(config, llm))
├── app/clock.py      horloge in-world (world_state)
├── app/db.py         schéma + migrations automatiques
├── app/facts.py      modèle des faits (énoncés datés, tableau unifié facts)
├── app/character_view.py  vue du personnage : instantané de l'état du monde + rendu markdown
├── app/prompt.py     construction des prompts de chat
├── app/memory.py     retrieval des souvenirs (pertinence)
├── app/schedule.py   résolution de position, avancée du temps
├── app/skip.py       skips local et global
├── app/librarian.py  extraction d'interactions/événements/notes/mutations
├── app/mutator.py    application des mutations
├── app/designer.py   création et adaptation assistées de personnage
├── app/worlds.py     registre des mondes (data/worlds.json)
└── app/kobold.py     client LLM (SSE)
```

## Modèle de données (par monde, SQLite)

Toutes les dates/heures sont en temps in-world, format `YYYY-MM-DDTHH:MM` (minutes).

| Table | Rôle |
|---|---|
| `world_state` | horloge du monde (ligne unique `id=1`, colonne `world_time`) |
| `world_rules` | règles du monde du monde courant (`id=1`, contenu texte) |
| `locations` | graphe de lieux (`parent_id`, hiérarchie illimitée) |
| `characters` | personnages (`description`, `personality`, `home_location_id`, `current_location_id`, `is_user` — un seul persona, `avatar`/`avatar_mime` — image du personnage) |
| `schedules` | règles récurrentes (`days` = « 1,2,3 » avec 1=lundi, `start_time`/`end_time`, `location_id`, `activity`) |
| `schedule_overrides` | exceptions datées (`date_start`/`date_end`, lieu, motif, `start_time`/`end_time` **optionnels** = plage horaire) — passent devant les règles |
| `location_history` | positions en intervalles `[start_time, end_time]` (`end_time` NULL = en cours ; invariant : une ligne ouverte par perso) |
| `sessions` | sessions de jeu (`location_id` = lieu de scène, immuable ; `last_extracted_id` pour l'extraction incrémentale) |
| `session_characters` | participants d'une session (multi-persos, `position`) |
| `messages` | transcript (`role` user/assistant/narrator, `character_id` pour les répliques NPC) — éditable pendant la scène en cours, fixe après l'extraction |
| `facts` | **modèle unifié des énoncés datés** (voir ci-dessous) : texte, sujets (`character_id` et/ou `character_ids`), `kind` (state / belief / goal / fact / mutation / skip…), intervalle de validité (`start_time`, `end_time` NULL = ouvert, début = fin = instantané), `importance`, `superseded_by`, provenance |
| `interactions` | échanges entre paires de personnages, horodatés (produits par le librarian) |
| `relations` | relation entre deux personnages en intervalles (`status`, `note`) |
| `mutations` | log des mutations appliquées ou rejetées (`applied`, raison, `source_message_start/end`, `model`, `mutator_version`) |
| `events`, `character_traits` | tables legacy dormantes (remplacées par `facts`) — copiées une seule fois vers `facts` à la première ouverture (`PRAGMA user_version`), plus jamais écrites |

**Modèle des faits** (`app/facts.py`) : tout ce que le monde sait est un énoncé + ses sujets + un
intervalle de validité. Trois formes : ouvert (fin inconnue), borné (fin connue), ponctuel
(début = fin, une occurrence). La nature (state / belief / goal / fact) est un attribut, pas un
type de rangée. Séparation stricte : `facts.py` possède la table et les opérations
(`add_fact`, `close_fact`, `edit_fact`, `query`, `memory_facts`) ; les écrivains (librarian,
mutateur, designer, endpoints) passent par lui ; le prompt et les souvenirs lisent via
`query` / `memory_facts` (ouverts de type state/belief/goal → contexte ; faits fermés ou
instantanés → souvenirs ; journal technique kind mutation/skip exclu des souvenirs).

Migrations : colonnes ajoutées après coup via `MIGRATION_COLUMNS` + `_migrate()` dans `connect()`
; nouvelles tables via `CREATE TABLE IF NOT EXISTS` dans le schéma (idempotent sur les bases
existantes). Toute nouvelle colonne doit passer par `MIGRATION_COLUMNS`. La fusion traits + events
→ `facts` est une migration de données one-time gardée par `PRAGMA user_version`.

## Modules LLM

| Module | Version | Appels LLM | Rôle |
|---|---|---|---|
| `librarian.py` | `LIBRARIAN_VERSION` = 5 | 1 (dans le stream des skips, avec events `status`) | extrait du transcript : interactions, faits (`facts`, kind `fact`), notes typées (bloc `notes` : belief / goal / state → `facts`), **fermetures** (bloc `closes` : note qui n'est plus vraie → `end_time` + `trace` optionnelle insérée en biographie ; relation devenue sans objet → `end_time`), mutations candidates ; récits de 2 à 3 phrases (structure demandée + exemple dans le prompt), pas de fusion d'événements similaires — l'archiviste historise chaque fait durable dans sa propre entrée ; contexte = lieux, schedules avec ids `[id]`, faits récents, **jours à venir**, **notes actuelles** et **relations actuelles** (pour guider closes et relation_update) ; split `propose` (LLM + parse, aucune écriture) / `apply_proposals` (insertions + fermetures + mutations + avancement de `last_extracted_id`, accepte les listes éditées ou vides) ; l'ancien `extract` = propose + apply (auto-apply conservé) |
| `mutator.py` | `MUTATOR_VERSION` = 3 | 1 (`/api/mutate`) | applique 7 types de mutations validés (voir design.md) ; `schedule_override` accepte des heures ; `trait_add` porte un `note_kind` ; jamais de durée écrite dans les textes enregistrés (trait, note, description) — elle est déduite de l'horodatage au moment de construire le contexte ; contexte narratif (faits récents, positions) + doctrine TEMPORAIRE (override) vs DÉFINITIF (remove) ; rejets tracés (`record_rejected`) |
| `designer.py` | `DESIGNER_VERSION` = 1 | 2 (recherche puis création) | complète un personnage depuis des gros traits : description, personnalité, intro au journal, domicile (créé si besoin), schedules, relations, notes belief/goal ; réutilise `apply_mutation`. `POST /api/characters/{id}/adapt` réutilise le même moteur pour adapter un personnage existant |
| `skip.py` | — | 1 par skip | résumés local/global + détection de co-présences (seuil 15 min) |
| `prompt.py` | — | — | prompt système par personnage : « Personnage à incarner » puis « Comment incarner » (contexte jusqu'au marqueur « # Fin du contexte de la scène », la discussion peut en dévier), puis délègue la partie état du monde à `character_view.render`, lieu de scène, interlocuteur, multi-persos (« Tu incarnes UNIQUEMENT X » + rappel final), marqueur de fin de contexte, puis instructions de réplique (variation, guide Kev) ; budget de contexte (`max_context_tokens`, `recent_budget_tokens`) |
| `character_view.py` | — | — | couche intermédiaire entre l'état du monde et le prompt : `world_state` produit un instantané sérialisable en JSON (identité, lieu + depuis (via `presence_start` : début de la plage schedule/override courante, min avec l'historique de lieu), occupants du lieu déterminés par la **résolution effective** (schedule/override, repli sur `location_history` ouverte) avec durée (« vient d'arriver » sous 15 minutes), activité, notes ouvertes avec « depuis », relations ouvertes, routine) et `render` le transforme en markdown (« État actuel »/« Ce que tu sais et crois »/« Tes buts »/« Notes (kind) », « Relations » (avec la note de relation en complément : « camarade, depuis quelques semaines — rapport tendu »), emploi du temps, « Situation » avec « Personnes présentes ici ») ; la sélection des infos pertinentes est aujourd'hui déterministe (limite 15 notes, relations ouvertes) et peut être remplacée plus tard par un LLM qui lirait l'instantané |
| `kev.py` | — | 1 par message (user, narrateur, réplique assistant) | contrôleur narratif (débug) : orienté **prochaine réplique** — 3 questions simples en `noul` (valeurs continues 0–1) : `short` (réplique courte possible), `changed` (quelque chose a-t-il changé), `act` (place à l'action) ; guide dérivé en Python (seuils 0.6 / 0.4) et injecté dans le prompt principal quand actif (`[kev] guide`, défaut vrai) ; fournisseurs interchangeables via config `[kev] provider` (`kev` : payload avec `model` ; `jev` : sans `model`), `url` et `model` configurables ; résultat stocké dans `kev_results`, consultable via bouton 🧭 sur chaque bulle (popup) ou `python tools/kev_debug.py --state "…" [--provider jev]` ; l'échec n'interrompt jamais le chat |
| `variation.py` | — | — | anti-répétition déterministe (sans LLM) : détection de forme figée (segments action/dialogue des 3 dernières répliques du personnage) ou d'ouvertures identiques ; contre-ordre aléatoire (« Pour cette réplique uniquement : commence par du dialogue… ») injecté dans le prompt ; section « Style de réponse » avec règle statique de variation ; désactivable via `[variation] enabled` |

Robustesse commune : JSON tolérant (regex `\{.*\}`), fallback déterministe, mutations invalides
**tracées** (journal + réponse `rejected` avec raison), jamais d'exception silencieuse.

Résolution de position à un instant t (`resolve_at`) : override actif (dans son créneau horaire
s'il en porte un) > règle récurrente > domicile > sur place.

## API

| Endpoint | Description |
|---|---|
| `GET /api/state` | horloge, monde courant, personnages (positions + noms de lieux + `has_avatar`) |
| `POST /api/characters` | création manuelle (perso ou persona, `is_user` exclusif) |
| `POST /api/characters/generate` | création assistée (2 appels LLM) |
| `POST /api/characters/{id}/adapt` | adaptation assistée d'un personnage existant (instruction libre) |
| `POST /api/characters/{id}/move` | déplacement manuel (clôture l'intervalle en cours) |
| `GET/POST /api/characters/{id}/traits` · `PUT/DELETE /api/traits/{id}` | notes typées (`kind` state/belief/goal) |
| `GET /api/characters/{id}/history` | « Son histoire » : events + interactions + déplacements du perso |
| `GET/POST/DELETE /api/characters/{id}/avatar` | image du personnage (PNG, JPEG, WebP — 5 Mo max) |
| `DELETE /api/characters/{id}` | suppression du personnage |
| `GET/POST /api/locations` · `DELETE /api/locations/{id}` | lieux |
| `GET/POST /api/characters/{id}/schedules` · `PUT/DELETE /api/schedules/{id}` | règles récurrentes |
| `GET /api/characters/{id}/relations` | relations actives |
| `POST /api/characters/{id}/overrides` · `PUT/DELETE /api/overrides/{id}` | exceptions datées (heures optionnelles) |
| `POST /api/sessions` | ouverture multi-persos + lieu de scène |
| `POST /api/sessions/{id}/transition` | termine la scène (extraction optionnelle) et ouvre la suivante (lieu + participants) |
| `GET /api/sessions/{id}` · `/characters` (GET/POST/DELETE) · `/messages` | session |
| `PUT/DELETE /api/messages/{id}` | édition / suppression d'un message du transcript |
| `GET /api/messages/{id}/kev` | résultat de l'analyse Kev d'un message (404 si pas encore analysé) |
| `POST /api/messages/{id}/kev` | (re)lance l'analyse Kev d'un message |
| `POST /api/sessions/{id}/replay` | rejoue : supprime les réponses assistant après le dernier message et les régénère (SSE, horloge inchangée) |
| `POST /api/chat` | tour de jeu (SSE : `start` avec `message_id` du message user/narrateur, `char_start`/`delta`/`done`/`error`, `advance_minutes`) |
| `POST /api/skip/local` · `/api/skip/global` | simulation temporelle (SSE avec `status` par phase, librarian dans le stream) |
| `POST /api/time/advance` | avance manuelle de l'horloge |
| `GET /api/events` · `GET /api/interactions` | journal du monde |
| `POST /api/sessions/{id}/extract` | librarian à la demande (propose + apply, compatibilité) |
| `POST /api/sessions/{id}/extract/propose` | extraction en mode revue : renvoie les propositions (interactions/faits/notes/mutations) sans rien écrire |
| `POST /api/sessions/{id}/extract/apply` | applique les propositions (éditées ou vides) et avance `last_extracted_id` |
| `GET /api/sessions/{id}/debug/prompt` | prompt système réellement construit pour chaque personnage de la session (débug) |
| `POST /api/mutate` | mutation dirigée ({instruction, session_id?}) |
| `GET/POST /api/worlds` · `POST /api/worlds/open` | liste, création, ouverture |
| `GET/POST /api/worlds/rules` | règles d'un monde donné (même non ouvert) |
| `POST /api/worlds/duplicate` | copie définition sans partie jouée |

## Frontend

- `index.html` + `app.js` : panneau gauche (horloge, contrôles de temps, skip, onglets Session /
  Lieux / Personnages / Journal) + zone principale (chat, ou fiche personnage en deux colonnes
  ouverte au clic sur un nom). Couleurs de présence : vert = même lieu que la scène, orange = lieu
  parent direct.
- Fiche personnage : description/personnalité éditables, relations, **notes typées** (état /
  croyance / but) avec CRUD, déplacement manuel, emploi du temps éditable (règles + exceptions,
  bandeau « Modification de l'entrée #id », réinitialisation si suppression), **calendrier
  hebdomadaire visuel** (présentation seule, non éditable, ancré sur la semaine in-world courante :
  règles récurrentes + exceptions de la semaine, blocs d'exception en pointillés), **« Son
  histoire »** (events + interactions + déplacements, trajets masquables), actions persona / IA /
  mutation / suppression.
- Journal : entrées cliquables → popup de mutation multiligne pré-remplie.
- Chat : bouton « ↻ Rejouer » (régénère les réponses au dernier message) ; au survol d'un
  message persistant, 🧭 analyse Kev, ✎ édition inline et 🗑 suppression (avec confirmation) ;
  les icônes sont attachées dès l'envoi (`start.message_id`).
- **Revue des extractions** : toute extraction (bouton dédié, fin de scène, skip local/global)
  ouvre une popup des propositions (interactions / faits / notes / fermetures) — éditables,
  supprimables, ajoutables ; les mutations sont appliquées sans revue ; une section « Statuts
  modifiés » liste les personnages touchés avec « depuis X » et la nature du changement
  (ajouté en vert, modifié en orange, supprimé en rouge) ; « Appliquer » écrit, « Ignorer »
  marque seulement les messages comme traités.
- **🔍 Prompt** : popup de débug affichant le prompt système réellement injecté, par personnage.
- Avatars : glisser-déposer d'un PNG (ou JPEG/WebP) sur un personnage (listes, scène, fiche) ;
  avatar affiché dans les listes, la fiche et les messages du chat (initiale en placeholder),
  bouton « Retirer l'image » dans la fiche.
- Transition de scène : « Terminer scène » ouvre une modale unique — durée de la scène
  (pré-remplie avec le temps écoulé, ajustable), lieu de la prochaine scène (vide = terminer
  ici), participants, raison, case « Extraire les faits ». Sans lieu, la scène se termine
  (horloge ajustée à la durée) ; avec un lieu, les personnages sélectionnés se déplacent et la
  nouvelle scène s'ouvre. « Extraire les faits » reste disponible seul pendant la scène.
- `worlds.html` + `worlds.js` : page indépendante de gestion des mondes (ouvrir, créer, éditer les
  règles de n'importe quel monde, dupliquer).
- `style.css` partagé. Cache-busting `?v=N` sur les assets (incrémenter à chaque modif d'asset).
- Sessions : `localStorage` (`townengine_session` + `townengine_world`) ; une session d'un autre
  monde n'est jamais restaurée par erreur.

## Mondes multiples

- Registre `data/worlds.json` : `{"current": nom, "worlds": {nom: chemin relatif}}` ; bases dans
  `data/worlds/` (nom slugifié, `-2`, `-3`… si collision). Base héritée `data/townengine.db`
  enregistrée automatiquement au premier lancement.
- `open_world_file(path, name)` (dans `main.py`) : rebind `conn`/`clock` par closure + seed des
  règles depuis `data/world_rules.md` si la table `world_rules` du monde est vide.
- Duplication : copie `locations`, `characters`, `schedules`, `schedule_overrides`,
  `character_traits`, `relations` (ids préservés, ordre respecté pour les FK), ré-ancre les
  positions ouvertes de `location_history` au `world.start_time`, copie les règles ; exclut
  sessions/messages/events/interactions/mutations.

## Conventions

- Pas de commentaires dans le code ; UI et messages en français.
- Routes async, SSE via `sse(payload)`, factory `create_app(config, llm)` pour les tests.
- Tests : `pytest` (129), un fichier par domaine (`test_m4.py`, `test_m5.py`, `test_notes.py`,
  `test_override_time.py`, `test_designer.py`, `test_worlds.py`…). LLM simulé par des stubs
  `stream_chat`.
- Livraison : branches `vibe/<slug>-cb98a0` + PR draft ; le merge se fait côté utilisateur.

## Limitations connues et pistes

- Suppression des overrides via l'UI : présent dans la fiche personnage (bouton ✕) ; à surveiller
  lors des futures refontes.
- Sortie LLM non contrainte : grammaire GBNF / `json_schema` de koboldcpp envisagée (voir
  design.md) pour rendre le JSON garanti.
- Mode « revue » des mutations (validation manuelle avant application) : écarté — les mutations
  restent journalisées et réversibles ; une refonte plus profonde du système de mutations est
  envisagée plus tard.
- Calendrier hebdomadaire : présentation seule, non éditable.
- Règles du monde : texte unique par monde ; pas de sections structurées.
- `minutes_per_message` : heuristique de confort, ne rien construire dessus.
