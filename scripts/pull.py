"""Run pulls without the HTTP server: python -m scripts.pull xlsx portal | all"""

import argparse
import json
import sys

from app.bootstrap import build_runner, configure_logging
from app.config import get_settings
from app.services.errors import IngestError
from app.services.runner import IngestRunner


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
    parser.add_argument("sources", nargs="+", choices=[*pullable, "all"])
    parser.add_argument("--trigger", default="manual", choices=["manual", "schedule"])
    args = parser.parse_args(argv)

    sources = pullable if "all" in args.sources else args.sources
    exit_code = 0
    for source in sources:
        try:
            result = runner.pull(source, args.trigger)
        except IngestError as exc:
            print(f"{source}: {exc}", file=sys.stderr)
            exit_code = 1
            continue
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result["status"] == "failed":
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
