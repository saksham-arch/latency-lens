import unittest
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from latency_lens import RequestEvent, evaluate_budgets, summarize_routes
from latency_lens.__main__ import load_events, main


class EventLoaderTests(unittest.TestCase):
    def test_direct_event_rejects_coerced_fields(self) -> None:
        invalid = [
            (1, 2.0, 200),
            ("GET /", True, 200),
            ("GET /", "2", 200),
            ("GET /", 2.0, 200.0),
        ]
        for fields in invalid:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                RequestEvent(*fields)

    def test_cli_filters_to_exact_route_before_budget_evaluation(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "requests.jsonl"
            path.write_text(
                '{"route":"GET /items","duration_ms":20,"status":200}\n'
                '{"route":"GET /items/:id","duration_ms":400,"status":200}\n',
                encoding="utf-8",
            )
            output = StringIO()
            with patch(
                "sys.argv",
                [
                    "latency-lens",
                    str(path),
                    "--route",
                    "GET /items",
                    "--budget-ms",
                    "100",
                    "--minimum-samples",
                    "1",
                ],
            ), redirect_stdout(output):
                main()

        payload = json.loads(output.getvalue())
        self.assertEqual(len(payload), 1)
        self.assertEqual(payload[0]["route"], "GET /items")
        self.assertEqual(payload[0]["budget"]["status"], "within_budget")

    def test_cli_returns_empty_array_when_route_is_absent(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "requests.jsonl"
            path.write_text(
                '{"route":"GET /items","duration_ms":20,"status":200}\n',
                encoding="utf-8",
            )
            output = StringIO()
            with patch(
                "sys.argv", ["latency-lens", str(path), "--route", "GET /missing"]
            ), redirect_stdout(output):
                main()

        self.assertEqual(json.loads(output.getvalue()), [])

    def test_cli_exposes_client_error_budget_scope(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "requests.jsonl"
            path.write_text(
                '{"route":"GET /","duration_ms":80,"status":404}\n'
                '{"route":"GET /","duration_ms":500,"status":503}\n',
                encoding="utf-8",
            )
            output = StringIO()
            with patch(
                "sys.argv",
                [
                    "latency-lens", str(path), "--budget-ms", "100",
                    "--minimum-samples", "1", "--budget-scope", "client_error",
                ],
            ), redirect_stdout(output):
                main()

        budget = json.loads(output.getvalue())[0]["budget"]
        self.assertEqual(budget["scope"], "client_error")
        self.assertEqual(budget["observed_p95_ms"], 80)
        self.assertEqual(budget["status"], "within_budget")

    def test_rejects_duplicate_json_fields_with_line_number(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "requests.jsonl"
            path.write_text(
                '{"route":"GET /","duration_ms":1,"status":200}\n'
                '{"route":"GET /","duration_ms":10,"status":200,"status":500}\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "line 2: duplicate field 'status'"):
                load_events(path)

    def test_rejects_coerced_field_types_with_line_number(self) -> None:
        invalid = (
            '{"route": 7, "duration_ms": 10, "status": 200}',
            '{"route": "GET /", "duration_ms": "10", "status": 200}',
            '{"route": "GET /", "duration_ms": true, "status": 200}',
            '{"route": "GET /", "duration_ms": 10, "status": 200.5}',
            '{"route": "GET /", "duration_ms": 10, "status": true}',
            '["GET /", 10, 200]',
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "requests.jsonl"
            for event in invalid:
                with self.subTest(event=event):
                    path.write_text(
                        '{"route":"GET /","duration_ms":1,"status":200}\n' + event,
                        encoding="utf-8",
                    )
                    with self.assertRaisesRegex(ValueError, "line 2"):
                        load_events(path)

    def test_accepts_integer_and_fractional_durations(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "requests.jsonl"
            path.write_text(
                '{"route":"GET /","duration_ms":10,"status":200}\n'
                '{"route":"GET /","duration_ms":10.5,"status":204}\n',
                encoding="utf-8",
            )
            self.assertEqual([event.duration_ms for event in load_events(path)], [10, 10.5])


class RouteSummaryTests(unittest.TestCase):
    def test_groups_and_summarizes_routes(self) -> None:
        events = [
            RequestEvent("GET /a", 10, 200),
            RequestEvent("GET /a", 20, 500),
            RequestEvent("GET /a", 15, 200),
            RequestEvent("GET /a", 12, 404),
            RequestEvent("GET /b", 5, 204),
        ]
        a, b = summarize_routes(events)
        self.assertEqual((a.route, a.count, a.median_ms), ("GET /a", 4, 13.5))
        self.assertEqual(a.p95_ms, 20)
        self.assertEqual(a.non_error_count, 2)
        self.assertEqual(a.non_error_median_ms, 12.5)
        self.assertEqual(a.non_error_p95_ms, 15)
        self.assertEqual(a.error_count, 2)
        self.assertEqual(a.error_median_ms, 16)
        self.assertEqual(a.error_p95_ms, 20)
        self.assertEqual(a.client_error_count, 1)
        self.assertEqual(a.client_error_median_ms, 12)
        self.assertEqual(a.client_error_p95_ms, 12)
        self.assertEqual(a.server_error_count, 1)
        self.assertEqual(a.server_error_median_ms, 20)
        self.assertEqual(a.server_error_p95_ms, 20)
        self.assertEqual(a.client_error_rate, 0.25)
        self.assertEqual(a.server_error_rate, 0.25)
        self.assertEqual(a.error_rate, a.server_error_rate)
        self.assertEqual((b.route, b.maximum_ms), ("GET /b", 5))

    def test_reports_missing_non_error_latency_for_all_error_route(self) -> None:
        summary = summarize_routes(
            [RequestEvent("GET /failed", 8, 404), RequestEvent("GET /failed", 12, 503)]
        )[0]
        self.assertEqual(summary.non_error_count, 0)
        self.assertEqual(summary.error_count, 2)
        self.assertEqual(summary.error_median_ms, 10)
        self.assertEqual(summary.error_p95_ms, 12)
        self.assertEqual(summary.client_error_count, 1)
        self.assertEqual(summary.server_error_count, 1)
        self.assertEqual(summary.server_error_p95_ms, 12)
        self.assertIsNone(summary.non_error_median_ms)
        self.assertIsNone(summary.non_error_p95_ms)

    def test_reports_missing_error_latency_for_error_free_route(self) -> None:
        summary = summarize_routes([RequestEvent("GET /healthy", 8, 200)])[0]

        self.assertEqual(summary.error_count, 0)
        self.assertIsNone(summary.error_median_ms)
        self.assertIsNone(summary.error_p95_ms)
        self.assertIsNone(summary.client_error_median_ms)
        self.assertIsNone(summary.client_error_p95_ms)
        self.assertIsNone(summary.server_error_p95_ms)
        self.assertIsNone(summary.server_error_median_ms)

    def test_server_error_budget_excludes_client_errors(self) -> None:
        summary = summarize_routes(
            [RequestEvent("GET /", 500, 404), RequestEvent("GET /", 50, 503)]
        )
        evaluation = evaluate_budgets(
            summary, 100, minimum_samples=1, scope="server_error"
        )[0]
        self.assertEqual(evaluation.sample_count, 1)
        self.assertEqual(evaluation.observed_p95_ms, 50)
        self.assertEqual(evaluation.status, "within_budget")

    def test_client_error_budget_excludes_server_errors(self) -> None:
        summaries = summarize_routes(
            [
                RequestEvent("GET /", 50, 404),
                RequestEvent("GET /", 60, 429),
                RequestEvent("GET /", 500, 503),
            ]
        )
        evaluation = evaluate_budgets(
            summaries, 100, minimum_samples=2, scope="client_error"
        )[0]

        self.assertEqual(evaluation.sample_count, 2)
        self.assertEqual(evaluation.observed_p95_ms, 60)
        self.assertEqual(evaluation.status, "within_budget")
        self.assertEqual(summaries[0].client_error_median_ms, 55)

    def test_client_error_budget_reports_no_samples(self) -> None:
        summaries = summarize_routes([RequestEvent("GET /", 10, 200)])
        evaluation = evaluate_budgets(
            summaries, 100, minimum_samples=1, scope="client_error"
        )[0]
        self.assertEqual(evaluation.status, "insufficient_samples")
        self.assertEqual(evaluation.sample_count, 0)
        self.assertIsNone(evaluation.observed_p95_ms)

    def test_server_error_tail_excludes_client_errors(self) -> None:
        summary = summarize_routes(
            [RequestEvent("GET /", 500, 404), RequestEvent("GET /", 50, 503)]
        )[0]
        self.assertEqual(summary.error_p95_ms, 500)
        self.assertEqual(summary.server_error_p95_ms, 50)

    def test_empty_input_has_no_summaries(self) -> None:
        self.assertEqual(summarize_routes([]), [])

    def test_rejects_invalid_events(self) -> None:
        for args in (("", 1, 200), ("GET /", -1, 200), ("GET /", 1, 99)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                RequestEvent(*args)

    def test_evaluates_user_supplied_latency_budget(self) -> None:
        summaries = summarize_routes(
            [RequestEvent("fast", 10, 200), RequestEvent("slow", 30, 200)]
        )
        evaluations = evaluate_budgets(summaries, 20, minimum_samples=1)
        self.assertEqual(
            [item.status for item in evaluations],
            ["within_budget", "over_budget"],
        )
        self.assertEqual(evaluations[0].headroom_ms, 10)
        self.assertEqual(evaluations[0].utilization, 0.5)
        self.assertEqual(evaluations[1].headroom_ms, -10)
        self.assertEqual(evaluations[1].utilization, 1.5)

    def test_marks_low_volume_route_as_insufficient(self) -> None:
        summary = summarize_routes([RequestEvent("GET /", 10, 200)])
        evaluation = evaluate_budgets(summary, 20, minimum_samples=2)[0]
        self.assertEqual(evaluation.status, "insufficient_samples")
        self.assertEqual(evaluation.headroom_ms, 10)
        self.assertEqual(evaluation.utilization, 0.5)

    def test_evaluates_non_error_latency_budget_separately(self) -> None:
        summary = summarize_routes(
            [
                RequestEvent("GET /", 10, 200),
                RequestEvent("GET /", 12, 204),
                RequestEvent("GET /", 500, 503),
            ]
        )

        all_responses = evaluate_budgets(
            summary, 20, minimum_samples=2, scope="all"
        )[0]
        non_errors = evaluate_budgets(
            summary, 20, minimum_samples=2, scope="non_error"
        )[0]

        self.assertEqual(all_responses.status, "over_budget")
        self.assertEqual(non_errors.status, "within_budget")
        self.assertEqual(non_errors.sample_count, 2)
        self.assertEqual(non_errors.observed_p95_ms, 12)
        self.assertEqual(non_errors.scope, "non_error")

    def test_non_error_budget_reports_missing_observations(self) -> None:
        summary = summarize_routes([RequestEvent("GET /failed", 10, 500)])
        evaluation = evaluate_budgets(
            summary, 20, minimum_samples=1, scope="non_error"
        )[0]
        self.assertEqual(evaluation.status, "insufficient_samples")
        self.assertEqual(evaluation.sample_count, 0)
        self.assertIsNone(evaluation.observed_p95_ms)
        self.assertIsNone(evaluation.headroom_ms)
        self.assertIsNone(evaluation.utilization)

    def test_evaluates_error_latency_budget_separately(self) -> None:
        summary = summarize_routes(
            [
                RequestEvent("GET /", 10, 200),
                RequestEvent("GET /", 80, 404),
                RequestEvent("GET /", 120, 503),
            ]
        )

        evaluation = evaluate_budgets(
            summary, 100, minimum_samples=2, scope="error"
        )[0]

        self.assertEqual(evaluation.status, "over_budget")
        self.assertEqual(evaluation.sample_count, 2)
        self.assertEqual(evaluation.observed_p95_ms, 120)
        self.assertEqual(evaluation.scope, "error")

    def test_error_budget_reports_missing_observations(self) -> None:
        summary = summarize_routes([RequestEvent("GET /healthy", 10, 200)])
        evaluation = evaluate_budgets(
            summary, 20, minimum_samples=1, scope="error"
        )[0]

        self.assertEqual(evaluation.status, "insufficient_samples")
        self.assertEqual(evaluation.sample_count, 0)
        self.assertIsNone(evaluation.observed_p95_ms)
        self.assertIsNone(evaluation.headroom_ms)
        self.assertIsNone(evaluation.utilization)

    def test_validates_budget_configuration(self) -> None:
        with self.assertRaises(ValueError):
            evaluate_budgets([], 0)
        with self.assertRaises(ValueError):
            evaluate_budgets([], 10, minimum_samples=0)
        with self.assertRaises(ValueError):
            evaluate_budgets([], 10, scope="successful")


if __name__ == "__main__":
    unittest.main()
