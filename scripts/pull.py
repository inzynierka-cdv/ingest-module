"""Run pulls without the HTTP server: python -m scripts.pull [source ...]"""

import argparse
import json
import sys

from app.application.runner import IngestRunner
from app.bootstrap import build_runner, configure_logging
from app.config import get_settings


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    runner = build_runner(get_settings())
    try:
        return _pull(runner, argv)
    finally:
        runner.close()


def _pull(runner: IngestRunner, argv: list[str] | None) -> int:
    pullable = [n for n, c in runner.contracts.items() if c.enabled and c.connector]

    parser = argparse.ArgumentParser(description="Pull raw files from configured sources.")
    # No `choices` here: argparse validates the empty default of nargs="*" against them and fails.
    parser.add_argument("sources", nargs="*", help=f"one or more of: {', '.join([*pullable, 'all'])}")
    parser.add_argument("--trigger", default="manual", choices=["manual", "schedule"])
    args = parser.parse_args(argv)
    unknown = [name for name in args.sources if name not in (*pullable, "all")]
    if unknown:
        parser.error(f"unknown source(s): {', '.join(unknown)}")

    if not args.sources or "all" in args.sources:
        result = runner.pull_all(args.trigger)
    else:
        for name in pullable:
            if name not in args.sources:
                runner.contracts[name] = runner.contracts[name].model_copy(update={"enabled": False})
        result = runner.pull_all(args.trigger)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result["status"] == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
