import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "deploy" / "mistral-clock"))

import worker  # noqa: E402


class Transport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, request, timeout):
        self.calls.append(request)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def env(**overrides):
    base = {"GITHUB_DISPATCH_TOKEN": "token", "ESTCHECK_REPO": "owner/name"}
    base.update(overrides)
    return {key: value for key, value in base.items() if value is not None}


class ConfigurationTests(unittest.TestCase):
    def test_a_missing_token_is_a_refusal_not_a_silent_no_op(self):
        settings = worker.configuration(env(GITHUB_DISPATCH_TOKEN=None))
        self.assertFalse(settings["ok"])
        self.assertIn("GITHUB_DISPATCH_TOKEN", settings["reason"])

    def test_a_dry_run_does_not_require_a_token(self):
        settings = worker.configuration(env(GITHUB_DISPATCH_TOKEN=None, ESTCHECK_DRY_RUN="1"))
        self.assertTrue(settings["ok"])
        self.assertTrue(settings["dry_run"])

    def test_a_repository_without_an_owner_is_refused(self):
        settings = worker.configuration(env(ESTCHECK_REPO="estcheck"))
        self.assertFalse(settings["ok"])

    def test_a_non_integer_interval_is_refused(self):
        settings = worker.configuration(env(ESTCHECK_INTERVAL_MINUTES="six hours"))
        self.assertFalse(settings["ok"])

    def test_defaults_are_explicit(self):
        settings = worker.configuration(env())
        self.assertEqual(settings["workflow"], "acquire.yml")
        self.assertEqual(settings["ref"], "main")
        self.assertEqual(settings["interval_minutes"], 360)


class WindowTests(unittest.TestCase):
    def test_the_same_window_yields_the_same_label(self):
        self.assertEqual(worker.window_id(360, 1_000_000.0), worker.window_id(360, 1_000_001.0))

    def test_a_later_window_yields_a_different_label(self):
        self.assertNotEqual(worker.window_id(360, 1_000_000.0),
                            worker.window_id(360, 1_000_000.0 + 361 * 60))

    def test_a_zero_interval_does_not_divide_by_zero(self):
        self.assertTrue(worker.window_id(0, 1_000_000.0).startswith("window-"))


class DispatchTests(unittest.TestCase):
    def test_a_successful_dispatch_posts_to_the_workflow_endpoint(self):
        transport = Transport([(204, "")])
        result = worker.dispatch("token", "owner/name", "acquire.yml", "main", {"links": "0"},
                                 transport=transport)
        self.assertTrue(result["ok"])
        self.assertEqual(transport.calls[0]["method"], "POST")
        self.assertIn("/repos/owner/name/actions/workflows/acquire.yml/dispatches",
                      transport.calls[0]["url"])
        self.assertIn('"links": "0"', transport.calls[0]["body"])

    def test_the_token_travels_in_a_header_and_never_in_the_body(self):
        transport = Transport([(204, "")])
        worker.dispatch("s3cret", "owner/name", "acquire.yml", "main", {}, transport=transport)
        self.assertEqual(transport.calls[0]["headers"]["Authorization"], "Bearer s3cret")
        self.assertNotIn("s3cret", transport.calls[0]["body"])

    def test_a_transient_failure_is_retried(self):
        transport = Transport([(500, "{}"), (204, "")])
        result = worker.dispatch("token", "owner/name", "acquire.yml", "main", {},
                                 transport=transport, backoff=0)
        self.assertTrue(result["ok"])
        self.assertEqual(result["attempts"], 2)

    def test_an_authorization_failure_is_not_retried(self):
        transport = Transport([(403, '{"message": "Resource not accessible by integration"}')])
        result = worker.dispatch("token", "owner/name", "acquire.yml", "main", {},
                                 transport=transport, backoff=0)
        self.assertFalse(result["ok"])
        self.assertFalse(result["retryable"])
        self.assertEqual(len(transport.calls), 1)
        self.assertIn("403", result["error"])

    def test_retries_are_bounded(self):
        transport = Transport([(500, "{}"), (500, "{}"), (500, "{}")])
        result = worker.dispatch("token", "owner/name", "acquire.yml", "main", {},
                                 transport=transport, attempts=3, backoff=0)
        self.assertFalse(result["ok"])
        self.assertEqual(len(transport.calls), 3)

    def test_a_dry_run_builds_the_request_without_sending_it(self):
        transport = Transport([])
        result = worker.dispatch("token", "owner/name", "acquire.yml", "main", {"links": "2"},
                                 dry_run=True, transport=transport)
        self.assertTrue(result["ok"])
        self.assertEqual(transport.calls, [])
        self.assertEqual(result["request"]["body"]["inputs"]["links"], "2")


class RunTests(unittest.TestCase):
    def test_a_dispatch_returns_exit_zero(self):
        code, report = worker.run(env(ESTCHECK_DRY_RUN="1"), epoch=1_000_000.0)
        self.assertEqual(code, 0)
        self.assertTrue(report["ok"])
        self.assertTrue(report["window"].startswith("window-"))

    def test_a_refusal_returns_exit_one_and_says_why(self):
        code, report = worker.run(env(GITHUB_DISPATCH_TOKEN=None), epoch=1_000_000.0)
        self.assertEqual(code, 1)
        self.assertIn("GITHUB_DISPATCH_TOKEN", report["reason"])

    def test_a_failed_dispatch_returns_exit_two(self):
        code, report = worker.run(env(), transport=Transport([(502, "{}"), (502, "{}"),
                                                              (502, "{}")]),
                                  epoch=1_000_000.0)
        self.assertEqual(code, 2)
        self.assertFalse(report["ok"])

    def test_the_report_does_not_claim_acquisition_happened(self):
        _, report = worker.run(env(ESTCHECK_DRY_RUN="1"), epoch=1_000_000.0)
        self.assertIn("not here", report["note"])


if __name__ == "__main__":
    unittest.main()
