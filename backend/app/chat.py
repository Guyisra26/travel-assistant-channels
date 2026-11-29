"""Talk to the agent in a terminal:  uv run python -m app.chat --user dana

The simplest channel. Like every channel it does two things only: decide the
conversation key ("terminal:<user>") and print the reply. The history is in the
database, so quitting and starting again continues the same conversation.

Commands:  new  = start a new conversation (the model forgets)    exit = quit
"""

import argparse
import asyncio
import os
import sys

from dotenv import load_dotenv

from app.assistant.agent import build_agent
from app.assistant.runner import Runner
from app.config import load_settings
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider
from app.storage.conversations import Conversations
from app.storage.db import connect


def _print_tool(name: str, args: dict) -> None:
    rendered = ", ".join(f"{key}={value!r}" for key, value in args.items())
    print(f"      [tool] {name}({rendered})")


async def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Talk to the travel assistant in a terminal.")
    parser.add_argument("--user", default="me", help="who is talking; each user has their own conversation")
    args = parser.parse_args()

    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set. Copy .env.example to backend/.env and put your key there.")
        return 1

    settings = load_settings()
    conversations = Conversations(connect(settings.database_path))
    runner = Runner(agent=build_agent(), conversations=conversations, catalog=Catalog(FallbackProvider()))
    key = f"terminal:{args.user}"
    print(f'Travel assistant, talking as "{args.user}". Type "new" for a new conversation, "exit" to quit.')
    earlier = conversations.history(key, limit=6)
    if earlier:
        print("      (earlier in this conversation)")
        for message in earlier:
            print(f"{'You' if message.role == 'user' else 'Ava'}:  {message.text}")
        print()
    while True:
        try:
            text = input("You:  ").strip()
        except EOFError:
            break
        if text.lower() in {"exit", "quit"}:
            break
        if text.lower() == "new":
            runner.start_new_conversation(key)
            print("      (new conversation)\n")
            continue
        if not text:
            continue
        reply = await runner.run_turn(key, text, _print_tool)
        print(f"Ava:  {reply}\n")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
