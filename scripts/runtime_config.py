"""Manage the outbound calling switch, limits and access code in Firestore.

Run from the project root with GCP_PROJECT_ID set and `gcloud auth application-default login`:

    python -m scripts.runtime_config --show
    python -m scripts.runtime_config --enable
    python -m scripts.runtime_config --disable       # stops new outbound calls immediately
    python -m scripts.runtime_config --daily-cap 20 --number-cap 3
"""

import argparse
import asyncio
import os

from app.storage.backend import Docs, FirestoreBackend
from app.storage.store import (
    CONFIG_PATH,
    DEFAULT_DAILY_CALL_CAP,
    DEFAULT_MAX_CONCURRENT_CALLS,
    DEFAULT_PER_NUMBER_DAILY_CAP,
)

DEFAULTS = {
    "outbound_enabled": False,
    "daily_call_cap": DEFAULT_DAILY_CALL_CAP,
    "per_number_daily_cap": DEFAULT_PER_NUMBER_DAILY_CAP,
    "max_concurrent_calls": DEFAULT_MAX_CONCURRENT_CALLS,
}


def _cap(value: str) -> int:
    number = int(value)
    if not 0 <= number <= 500:
        raise argparse.ArgumentTypeError("must be between 0 and 500")
    return number


async def main() -> None:
    parser = argparse.ArgumentParser(description="HirePrep outbound calling settings")
    switch = parser.add_mutually_exclusive_group()
    switch.add_argument("--enable", action="store_true")
    switch.add_argument("--disable", action="store_true")
    parser.add_argument("--daily-cap", type=_cap)
    parser.add_argument("--number-cap", type=_cap)
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args()

    project_id = os.environ.get("GCP_PROJECT_ID", "").strip()
    if not project_id:
        parser.error("set GCP_PROJECT_ID first")

    changes: dict[str, object] = {}
    if args.enable or args.disable:
        changes["outbound_enabled"] = args.enable
    if args.daily_cap is not None:
        changes["daily_call_cap"] = args.daily_cap
    if args.number_cap is not None:
        changes["per_number_daily_cap"] = args.number_cap
    if not changes and not args.show:
        parser.error("choose at least one option")

    def _update(docs: Docs) -> tuple[dict[str, object], Docs]:
        config = {**DEFAULTS, **(docs[CONFIG_PATH] or {}), **changes}
        return config, ({CONFIG_PATH: config} if changes else {})

    config = await FirestoreBackend(project_id).transact([CONFIG_PATH], _update)
    for name in DEFAULTS:
        print(f"{name}: {config[name]}")


if __name__ == "__main__":
    asyncio.run(main())
