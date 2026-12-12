# Architecture TownEngine — référence

État livré après M5 + UI + mondes multiples. Ce document sert de carte pour faire évoluer chaque
brique indépendamment.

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
├── app/prompt.py     construction des prompts de chat
├── app/schedule.py   résolution de position, avancée du temps
├── app/skip.py       skips local et global
├── app/librarian.py  extraction d'interactions/événements/mutations
├── app/mutator.py    application des mutations
├── app/designer.py   création assistée de personnage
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
| `schedule_overrides` | exceptions datées (`date_start`/`date_end`, lieu, motif) — passent devant les règles |
| `location_history` | positions en intervalles `[start_time, end_time]` (`end_time` NULL = en cours ; invariant : une ligne ouverte par perso) |
| `sessions` | sessions de jeu (`location_id` = lieu de scène, immuable) |
| `session_characters` | participants d'une session (multi-persos, `position`) |
| `messages` | transcript immuable (`role` user/assistant/narrator, `character_id` pour les répliques NPC) |
| `events` | journal du monde (`kind` : fact / mutation / skip / skip_global) |
| `interactions` | échanges entre paires de personnages, horodatés (produits par le librarian) |
| `character_traits` | traits/états en intervalles de validité |
| `relations` | relation entre deux personnages en intervalles (`status`, `note`) |
| `mutations` | log des mutations appliquées ou rejetées (`applied`, raison, `source_message_start/end`, `model`, `mutator_version`) |

Migrations : colonnes ajoutées après coup via `MIGRATION_COLUMNS` + `_migrate()` dans `connect()`
; nouvelles tables via `CREATE TABLE IF NOT EXISTS` dans le schéma (idempotent sur les bases
existantes). Toute nouvelle colonne doit passer par `MIGRATION_COLUMNS`.

## Modules LLM

| Module | Version | Appels LLM | Rôle |
|---|---|---|---|
| `librarian.py` | `LIBRARIAN_VERSION` | 1 (dans le stream des skips, avec events `status`) | extrait du transcript : interactions, événements, mutations candidates ; contexte = lieux, schedules avec ids `[id]`, faits récents, **jours à venir** |
| `mutator.py` | `MUTATOR_VERSION` | 1 (`/api/mutate`) | applique 7 types de mutations validés ; contexte narratif (faits récents, positions) + doctrine TEMPORAIRE (override) vs DÉFINITIF (remove) ; rejets tracés (`record_rejected`) |
| `designer.py` | `DESIGNER_VERSION` | 2 (recherche puis création) | complète un personnage depuis des gros traits : description, personnalité, intro au journal, domicile (créé si besoin), schedules, relations ; réutilise `apply_mutation` |
| `skip.py` | — | 1 par skip | résumés local/global + détection de co-présences (seuil 15 min) |
| `prompt.py` | — | — | prompt système par personnage : traits, relations, situation, lieu de scène, interlocuteur, multi-persos (« Tu incarnes UNIQUEMENT X » + rappel final) |

Robustesse commune : JSON tolérant (regex `\{.*\}`), fallback déterministe, mutations invalides
**tracées** (journal + réponse `rejected` avec raison), jamais d'exception silencieuse.

Résolution de position à un instant t : override actif > règle récurrente > domicile > sur place.

## API

| Endpoint | Description |
|---|---|
| `GET /api/state` | horloge, monde courant, personnages (positions + noms de lieux + `has_avatar`) |
| `POST /api/characters` | création manuelle (perso ou persona, `is_user` exclusif) |
| `POST /api/characters/generate` | création assistée (2 appels LLM) |
| `GET/POST/DELETE /api/characters/{id}/avatar` | image du personnage : lecture / upload brut (PNG, JPEG, WebP — 5 Mo max) / suppression |
| `GET/POST /api/locations` | liste arborescente / création |
| `GET/POST /api/characters/{id}/schedules` · `DELETE /api/schedules/{id}` | règles récurrentes |
| `POST /api/characters/{id}/overrides` · `DELETE /api/overrides/{id}` | exceptions datées |
| `POST /api/sessions` | ouverture multi-persos + lieu de scène |
| `GET /api/sessions/{id}` · `/characters` (GET/POST/DELETE) · `/messages` | session |
| `POST /api/chat` | tour de jeu (SSE : `char_start`/`delta`/`done`/`error`, `advance_minutes`) |
| `POST /api/skip/local` · `/api/skip/global` | simulation temporelle (SSE avec `status` par phase, librarian dans le stream) |
| `POST /api/time/advance` | avance manuelle de l'horloge |
| `GET /api/events` · `GET /api/interactions` | journal du monde |
| `POST /api/sessions/{id}/extract` | librarian à la demande |
| `POST /api/mutate` | mutation dirigée ({instruction, session_id?}) |
| `GET/POST /api/worlds` · `POST /api/worlds/open` | liste, création, ouverture |
| `GET/POST /api/worlds/rules` | règles d'un monde donné (même non ouvert) |
| `POST /api/worlds/duplicate` | copie définition sans partie jouée |

## Frontend

- `index.html` + `app.js` : panneau gauche (horloge, contrôles de temps, skip, onglets Scène /
  Lieux / Personnages / Journal / Session) + zone principale (chat, ou fiche personnage en deux
  colonnes ouverte au clic sur un nom). Couleurs de présence : vert = même lieu que la scène,
  orange = lieu parent direct. Journal : entrées cliquables → popup de mutation pré-remplie.
- Avatars : glisser-déposer d'un PNG (ou JPEG/WebP) sur un personnage (listes, scène, fiche) pour
  lui assigner une image ; avatar affiché dans les listes, la fiche et les messages du chat
  (initiale en placeholder si pas d'image), bouton « Retirer l'image » dans la fiche.
- `worlds.html` + `worlds.js` : page indépendante de gestion des mondes (ouvrir, créer, éditer les
  règles de n'importe quel monde, dupliquer).
- `style.css` partagé. Cache-busting `?v=N` sur les assets (incrementer à chaque modif d'asset).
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
- Tests : `pytest` (83), un fichier par domaine (`test_m4.py`, `test_m5.py`, `test_designer.py`,
  `test_worlds.py`…). LLM simulé par des stubs `stream_chat`.
- Livraison : branches `vibe/<slug>-cb98a0` + PR draft ; le merge se fait côté utilisateur.

## Limitations connues et pistes

- `schedule_summary` filtre les overrides avec `datetime.now()` (temps réel) au lieu du temps
  in-world — incohérence mineure d'affichage.
- Suppression des overrides via l'UI : présent dans la fiche personnage (bouton ✕) ; à surveiller
  lors des futures refontes.
- Sortie LLM non contrainte : grammaire GBNF / `json_schema` de koboldcpp envisagée (voir
  design.md) pour rendre le JSON garanti.
- Mode « revue » des mutations (validation manuelle avant application) : conçu, non implémenté.
- Règles du monde : texte unique par monde ; pas de sections structurées.
- `minutes_per_message` : heuristique de confort, ne rien construire dessus.
