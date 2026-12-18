# TownEngine

Système de roleplay local avec gestion du temps, des lieux et des personnages, propulsé par un LLM local (koboldcpp, API compatible OpenAI).

## Vision

- Chat avec un ou plusieurs personnages ; l'utilisateur parle en tant que son personnage (persona) ou en tant que narrateur.
- Horloge du monde simulée : le temps n'avance que sur action (jamais en temps réel).
- Graphe de lieux hiérarchique (ville → quartier → bar/bibliothèque → appartement), extensible à la volée.
- Schedules par personnage (règles récurrentes + exceptions datées), position résolue à tout instant.
- Journal du monde : faits, interactions entre paires de personnages, mutations — tout horodaté en temps in-world.
- Notes typées par personnage (état, croyances, buts) : alimentées par l'IA, éditables à la main, injectées dans les prompts.
- « Son histoire » : le fil chronologique d'un personnage (faits, interactions, déplacements) sur sa fiche.
- L'IA peut modifier les données du monde (mutations) ; l'utilisateur reste maître du monde.
- Plusieurs mondes indépendants, chacun avec sa base, ses règles et son horloge.

Feuille de route d'origine : voir [docs/design.md](docs/design.md) et les PR. Référence technique : [docs/architecture.md](docs/architecture.md).

| Jalon | Contenu | État |
|---|---|---|
| M0 | Chat 1 perso + koboldcpp + horloge in-world | ✅ |
| M1 | Lieux + schedules + skip temporel local | ✅ |
| M2 | Mémoire d'interactions + retrieval + librarian | ✅ |
| M3 | Skip global (simulation de tous les persos) | ✅ |
| M4 | Multi-persos en scène + persona utilisateur | ✅ |
| M5 | Mutations du monde par l'IA (schedules, traits, lieux, relations) | ✅ |
| UI 1 | Refonte : panneau à gauche (Scène/Lieux/Personnages/Journal/Session), fiche personnage dans l'écran principal | ✅ |
| UI 2 | Création assistée de personnage (pipeline LLM en 2 appels) | ✅ |
| Avatars | Image des personnages par glisser-déposer d'un PNG (listes, fiche, chat) | ✅ |
| Mondes | Multi-mondes : page dédiée, règles par monde, duplication d'un monde | ✅ |
| Notes | Notes typées sur les personnages (état / croyance / but) : extraction LLM + CRUD | ✅ |
| Histoire | Vue « Son histoire » : faits, interactions et déplacements d'un perso | ✅ |
| Overrides | Exceptions horodatées (heures de début/fin), éditables, calendrier hebdo visuel | ✅ |

## Installation

Python 3.11+ requis.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Lancez koboldcpp avec son serveur API activé, puis :

```bash
python -m app.seed            # monde de test (optionnel, --force pour réinitialiser)
uvicorn app.main:app --host 127.0.0.1 --port 8420
```

Ouvrez http://127.0.0.1:8420 — la page de gestion des mondes est sur http://127.0.0.1:8420/worlds.html (ou bouton 🌐 Mondes dans le panneau).

## Configuration

`config.toml` (optionnel, des valeurs par défaut existent) :

```toml
[llm]
url = "http://localhost:5001"     # endpoint koboldcpp (API compatible OpenAI)
model = "local"

# Samplers envoyés au LLM (défauts recommandés pour un Gemma 4 type MeroMero/heretic)
temperature = 0.9
top_p = 0.95
top_k = 64
min_p = 0.05
repeat_penalty = 1.08             # rester ≤ ~1.1 sur Gemma ; préférer DRY contre les répétitions
repeat_range = 2048
dry_base = 1.75
dry_multiplier = 0.8              # 0 pour désactiver DRY
dry_range = 2048

# Mode thinking (modèles hybrides type Gemma 4) : passe enable_thinking au template de chat.
# Nécessite koboldcpp lancé avec --jinja (le template du GGUF gère le thinking).
# Les blocs de raisonnement sont filtrés de la sortie, quel que soit le réglage.
thinking_world = true             # extraction, skips, mutations, designer…
thinking_scene = false            # répliques pendant la scène (le thinking ralentit la discussion)
thinking_max_tokens = 3072        # budget min de génération quand thinking est actif

[world]
start_time = "2087-03-15T08:00"   # date/heure de départ des nouveaux mondes
minutes_per_message = 2           # avancée du temps par échange (0 = pause par défaut)

[context]
max_reply_chars = 600             # taille max d'une réplique de personnage
max_context_tokens = 24576        # limite totale du prompt envoyé au LLM (contexte chargé dans koboldcpp)
recent_budget_tokens = 16384      # budget max des messages récents (plafonné par max_context_tokens)

[server]
host = "127.0.0.1"
port = 8420
```

## Mondes multiples

- Un monde = un fichier SQLite dans `data/worlds/` ; le monde courant est mémorisé dans `data/worlds.json`.
- Au premier lancement, une base `data/townengine.db` existante est enregistrée automatiquement comme monde « townengine ».
- Chaque monde possède ses propres **règles du monde** (éditées depuis la page Mondes), stockées dans sa base. Un `data/world_rules.md` préexistant est importé une seule fois au premier ouvert, puis le fichier devient inutile.
- **Dupliquer** un monde copie sa définition (lieux, personnages, positions actuelles, schedules, exceptions, traits, relations, règles) mais pas la partie jouée (sessions, messages, journal, interactions, mutations) ; l'horloge repart au début.

## Tests

```bash
pytest
```

## Hook de push

Un hook `pre-push` refuse de pousser une branche dont la PR est déjà mergée ou fermée
(les commits atterriraient hors de main) : repartir de main avec une nouvelle branche.
Il est actif après :

```bash
git config core.hooksPath githooks
```

Contournement exceptionnel : `git push --no-verify`.
