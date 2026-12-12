# TownEngine

Système de roleplay local avec gestion du temps, des lieux et des personnages, propulsé par un LLM local (koboldcpp).

## Vision

- Chat avec un ou plusieurs personnages, l'utilisateur parle en tant que son personnage ou en tant que narrateur.
- Horloge du monde simulée : le temps n'avance que sur action.
- Graphe de lieux hiérarchique (monde → ville → quartier → bâtiment → pièce).
- Schedules par personnage, simulation du temps (locale puis globale), mémoire d'interactions.

Feuille de route détaillée : voir les PR.

| Jalon | Contenu | État |
|---|---|---|
| M0 | Chat 1 perso + koboldcpp + horloge in-world | ✅ |
| M1 | Lieux + schedules + skip temporel local | à venir |
| M2 | Mémoire d'interactions + retrieval + librarian | à venir |
| M3 | Skip global (simulation de tous les persos) | à venir |
| M4 | Multi-persos en scène + narrateur avancé | à venir |
| M5 | Mutations du monde par l'IA (schedules, traits, lieux — voir `docs/design.md`) | à venir |

## Installation

Python 3.11+ requis.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Lancez koboldcpp avec son serveur API activé (`--host` dans l'UI de koboldcpp), puis :

```bash
python -m app.seed
uvicorn app.main:app --host 127.0.0.1 --port 8420
```

Ouvrez http://127.0.0.1:8420

## Configuration

`config.toml` (optionnel, des valeurs par défaut existent) :

```toml
[llm]
url = "http://localhost:5001"     # endpoint koboldcpp (API compatible OpenAI)
model = "local"

[world]
start_time = "2087-03-15T08:00"   # date/heure de départ du monde
minutes_per_message = 2           # avancée du temps par échange

[server]
host = "127.0.0.1"
port = 8420
```

Les règles du monde se placent dans `data/world_rules.md` (texte court injecté dans le prompt système).

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```
