"""Run the scenarios against the real model:  cd backend && uv run python -m evals.run [--only NAME ...] [--list]

Each scenario gets its own fresh database and a runner wired like production (app/bootstrap.py), except that every
flight and hotel is generated sample data (FallbackProvider, never SerpApi): a run is repeatable and spends no live
searches. Prints one line per scenario and a summary, writes the same table to evals/RESULTS.md, and exits 1 if any
scenario failed (2 without ANTHROPIC_API_KEY).
"""

import argparse
import asyncio
import os
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from dotenv import load_dotenv
from pydantic_ai.models import Model

from app.assistant.agent import build_agent
from app.assistant.runner import Runner, ToolCalled
from app.config import load_settings
from app.services.booking import Booking
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider
from app.storage.bookings import Bookings
from app.storage.conversations import Conversations
from app.storage.db import connect
from evals.scenarios import SCENARIOS, Scenario

USER = "web:eval-user"
RESULTS = Path(__file__).parent / "RESULTS.md"


@dataclass
class Turn:
    """One user message and what came of it."""

    text: str
    calls: list[ToolCalled]  # every tool call, including the ones a tool refused
    cards: list[dict]
    ok: bool


@dataclass
class Ctx:
    """What a scenario's steps and checks see: the services over its own database, and its turns so far."""

    runner: Runner
    booking: Booking
    conversations: Conversations
    catalog: Catalog
    key: str = USER
    turns: list[Turn] = field(default_factory=list)
    vars: dict = field(default_factory=dict)  # what setup and code steps saved for later steps and checks

    async def say(self, text: str) -> Turn:
        events = []
        reply = await self.runner.run_turn(self.key, text, events.append)
        self.turns.append(Turn(text, [e for e in events if isinstance(e, ToolCalled)], reply.cards, reply.ok))
        return self.turns[-1]


@dataclass(frozen=True)
class Result:
    name: str
    seconds: float
    failures: list[tuple[str, str]]  # (what was expected, what happened)

    @property
    def passed(self) -> bool:
        return not self.failures


async def run_scenario(scenario: Scenario, model: Model | str) -> Result:
    started, failures = time.monotonic(), []
    with tempfile.TemporaryDirectory() as folder:
        conn = connect(Path(folder) / "eval.db")
        conversations, booking = Conversations(conn), Booking(Bookings(conn))
        catalog = Catalog(FallbackProvider())
        runner = Runner(agent=build_agent(model), conversations=conversations, catalog=catalog, booking=booking)
        ctx = Ctx(runner, booking, conversations, catalog)
        try:
            if scenario.setup:
                scenario.setup(ctx)
            for step in scenario.steps:
                await (ctx.say(step.format(**ctx.vars)) if isinstance(step, str) else step(ctx))
        except Exception as error:  # a step that cannot run is a failure; the checks still say what did happen
            failures.append(("every step runs", f"{type(error).__name__}: {error}"))
        for expected, check in scenario.checks:
            try:
                passed, happened = check(ctx)
            except Exception as error:
                passed, happened = False, f"{type(error).__name__}: {error}"
            if not passed:
                failures.append((expected, str(happened)))
        conn.close()
    return Result(scenario.name, time.monotonic() - started, failures)


def line(result: Result) -> str:
    head = f"{'PASS' if result.passed else 'FAIL'}  {result.name:<28} {result.seconds:6.1f}s"
    return "\n".join([head, *(f"      expected: {e}  |  happened: {h}" for e, h in result.failures)])


def markdown(results: list[Result], model_id: str) -> str:
    def cell(text: str) -> str:
        return text.replace("|", "\\|").replace("\n", " ")

    rows = [
        f"| {r.name} | {'PASS' if r.passed else 'FAIL'} | {r.seconds:.1f} | "
        + "<br>".join(cell(f"expected: {e}; happened: {h}") for e, h in r.failures) + " |"
        for r in results
    ]
    return "\n".join([
        "# Eval results", "",
        f"{date.today().isoformat()}, model `{model_id}`: {sum(r.passed for r in results)}/{len(results)} passed.", "",
        "| Scenario | Result | Seconds | Failed checks |", "|---|---|---|---|", *rows, "",
    ])


async def run_all(scenarios: list[Scenario], model: str) -> list[Result]:
    results = []
    for scenario in scenarios:  # one after the other, so each scenario's seconds are its own
        results.append(await run_scenario(scenario, model))
        print(line(results[-1]), flush=True)
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the evaluation scenarios against the real model.")
    parser.add_argument("--only", action="append", choices=[s.name for s in SCENARIOS], help="run only this scenario (repeatable)")
    parser.add_argument("--list", action="store_true", help="list the scenarios and exit")
    args = parser.parse_args()
    if args.list:
        for s in SCENARIOS:
            print(f"{s.name:<28} {s.description}")
        return 0
    load_dotenv()
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set: the evals call the real model. Set it in the environment or in backend/.env.")
        return 2
    model_id = load_settings().model_id
    started = time.monotonic()
    results = asyncio.run(run_all([s for s in SCENARIOS if not args.only or s.name in args.only], model_id))
    passed = sum(r.passed for r in results)
    RESULTS.write_text(markdown(results, model_id), encoding="utf-8")
    print(f"\n{passed}/{len(results)} passed in {time.monotonic() - started:.0f}s with {model_id}. Table in {RESULTS}.")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
