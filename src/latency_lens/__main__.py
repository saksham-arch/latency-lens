import argparse
from dataclasses import asdict
import json
from pathlib import Path

from .analysis import RequestEvent, evaluate_budgets, summarize_routes


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields: dict[str, object] = {}
    for name, value in pairs:
        if name in fields:
            raise ValueError(f"duplicate field {name!r}")
        fields[name] = value
    return fields


def load_events(path: Path) -> list[RequestEvent]:
    events: list[RequestEvent] = []
    with path.open(encoding="utf-8") as source:
        for line_number, line in enumerate(source, start=1):
            if not line.strip():
                continue
            try:
                payload = json.loads(line, object_pairs_hook=_unique_fields)
                if not isinstance(payload, dict):
                    raise ValueError("event must be an object")
                route = payload["route"]
                duration = payload["duration_ms"]
                status = payload["status"]
                if not isinstance(route, str):
                    raise ValueError("route must be a string")
                if type(duration) not in (int, float):
                    raise ValueError("duration_ms must be a number")
                if type(status) is not int:
                    raise ValueError("status must be an integer")
                events.append(
                    RequestEvent(
                        route=route,
                        duration_ms=duration,
                        status=status,
                    )
                )
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
                raise ValueError(f"invalid event on line {line_number}: {error}") from error
    return events


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize request latency JSONL")
    parser.add_argument("path", type=Path)
    parser.add_argument("--route", help="report only this exact route name")
    parser.add_argument("--budget-ms", type=float)
    parser.add_argument("--minimum-samples", type=int, default=20)
    parser.add_argument(
        "--budget-scope",
        choices=("all", "non_error", "error", "client_error", "server_error"),
        default="all",
        help="responses used for budget sample count and p95",
    )
    args = parser.parse_args()
    events = load_events(args.path)
    if args.route is not None:
        events = [event for event in events if event.route == args.route]
    summaries = summarize_routes(events)
    payload = [asdict(item) for item in summaries]
    if args.budget_ms is not None:
        evaluations = evaluate_budgets(
            summaries,
            args.budget_ms,
            minimum_samples=args.minimum_samples,
            scope=args.budget_scope,
        )
        for item, evaluation in zip(payload, evaluations):
            item["budget"] = asdict(evaluation)
    print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    main()
