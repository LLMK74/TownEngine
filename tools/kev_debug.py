import argparse
import asyncio
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.kev import (
    KEV_DEFAULT_MODEL,
    KEV_DEFAULT_URL,
    KevError,
    ask_kev,
    build_payload,
    guidance_text,
    parse_guidance,
)


def state_from_db(db_path: str, session_id: int, limit: int = 8) -> str:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT m.role, m.content, c.name AS char_name FROM messages m "
            "LEFT JOIN characters c ON c.id = m.character_id "
            "WHERE m.session_id = ? ORDER BY m.id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
    finally:
        conn.close()
    lines = []
    for row in reversed(rows):
        author = row["char_name"] or row["role"]
        lines.append(f"{author} : {row['content']}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Test débug du contrôleur Kev")
    parser.add_argument("--state", help="État de la scène passé à Kev (texte brut)")
    parser.add_argument("--db", help="Chemin de la base SQLite")
    parser.add_argument("--session", type=int, help="Id de session pour lire les derniers messages")
    parser.add_argument("--limit", type=int, default=8, help="Nombre de messages repris (défaut 8)")
    parser.add_argument("--url", default=KEV_DEFAULT_URL)
    parser.add_argument("--model", default=KEV_DEFAULT_MODEL)
    parser.add_argument("--max-chars", type=int, default=300)
    parser.add_argument("--dry-run", action="store_true", help="Affiche le payload sans appeler Kev")
    args = parser.parse_args()

    if args.state:
        state = args.state
    elif args.db and args.session:
        state = state_from_db(args.db, args.session, args.limit)
    else:
        parser.error("fournis --state, ou --db et --session")
        return 2
    if not state.strip():
        print("État vide : rien à envoyer.", file=sys.stderr)
        return 2

    payload = build_payload(state, args.model)
    print("=== Payload envoyé ===")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if args.dry_run:
        return 0

    try:
        data = asyncio.run(ask_kev(args.url, args.model, state))
    except KevError as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 1

    print("\n=== Réponse brute de Kev ===")
    print(json.dumps(data, ensure_ascii=False, indent=2))
    guidance = parse_guidance(data, max_reply_chars=args.max_chars)
    print("\n=== Guide normalisé ===")
    print(json.dumps(guidance, ensure_ascii=False, indent=2))
    print("\n=== Guide de réponse (texte pour le LLM principal) ===")
    print(guidance_text(guidance))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
