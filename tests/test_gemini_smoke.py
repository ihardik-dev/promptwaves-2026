from io import BytesIO, StringIO
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from gemini_smoke import main, run_smoke


class GeminiSmokeTests(unittest.TestCase):
    def response(self, **overrides):
        claim = {
            "citation_id": "a17-results",
            "metric": "Net profit",
            "direction": "fell",
            "magnitude_pct": 3,
            "period": "year over year",
        }
        return BytesIO(json.dumps({"candidates": [{
            "finishReason": "STOP",
            "content": {"parts": [{"text": json.dumps(claim | overrides)}]},
        }]}).encode())

    def test_request_contains_only_a17_filing_and_accepts_its_profit_claim(self):
        with patch("gemini_client.urlopen", return_value=self.response()) as send:
            report = run_smoke("fake-test-key")
        send.assert_called_once()
        request = send.call_args.args[0]
        self.assertIn(b"Net profit fell 3%", request.data)
        self.assertNotIn(b"a17-call", request.data)
        self.assertNotIn(b"fake-test-key", request.data)
        self.assertNotIn("fake-test-key", request.full_url)
        self.assertEqual(request.get_header("X-goog-api-key"), "fake-test-key")
        self.assertEqual(report["verified_claim"]["quote"], "Net profit fell 3% year over year.")

    def test_correct_citation_does_not_validate_the_wrong_figure(self):
        with patch("gemini_client.urlopen", return_value=self.response(direction="rose", magnitude_pct=12)):
            with self.assertRaisesRegex(ValueError, "does not match"):
                run_smoke("fake-test-key")

    def test_net_profit_claim_with_wrong_company_citation_is_rejected(self):
        with patch("gemini_client.urlopen", return_value=self.response(citation_id="other-results")):
            with self.assertRaisesRegex(ValueError, "does not match"):
                run_smoke("fake-test-key")

    def test_hidden_prompt_accepts_a_dotted_key(self):
        dummy_key = "test.example_123-abc"
        with (
            patch("sys.argv", ["gemini_smoke.py", "--prompt-key"]),
            patch("sys.stdin.isatty", return_value=True),
            patch("gemini_client.getpass", return_value=dummy_key),
            patch("gemini_client.urlopen", return_value=self.response()) as send,
            patch("sys.stdout", new_callable=StringIO) as output,
        ):
            self.assertEqual(main(), 0)
        self.assertEqual(send.call_args.args[0].get_header("X-goog-api-key"), dummy_key)
        self.assertNotIn(dummy_key, output.getvalue())

    def test_retries_a_503_and_verifies_the_next_response(self):
        error = HTTPError("", 503, "Unavailable", {"Retry-After": "3"}, None)
        with (
            patch("gemini_client.urlopen", side_effect=[error, self.response()]) as send,
            patch("gemini_client.sleep") as sleep,
            patch("sys.stderr", new_callable=StringIO) as stderr,
        ):
            report = run_smoke("fake-test-key")
        self.assertEqual(send.call_count, 2)
        sleep.assert_called_once_with(3)
        self.assertIn("Retrying", stderr.getvalue())
        self.assertEqual(report["verified_claim"]["magnitude_pct"], 3)

    def test_retry_limit_and_errors_that_should_be_returned_immediately(self):
        for status, headers, attempts in ((503, {}, 3), (503, {"Retry-After": "30"}, 1), (403, {}, 1)):
            with self.subTest(status=status, headers=headers):
                error = HTTPError("", status, "Unavailable", headers, None)
                with (
                    patch("gemini_client.urlopen", side_effect=error) as send,
                    patch("gemini_client.sleep"),
                    patch("sys.stderr", new_callable=StringIO),
                    self.assertRaises(HTTPError),
                ):
                    run_smoke("fake-test-key")
                self.assertEqual(send.call_count, attempts)

    def test_retries_a_read_timeout_and_a_wrapped_connection_reset(self):
        with (
            patch("gemini_client.urlopen", side_effect=[
                TimeoutError(), URLError(ConnectionResetError()), self.response(),
            ]) as send,
            patch("gemini_client.sleep") as sleep,
            patch("sys.stderr", new_callable=StringIO) as stderr,
        ):
            report = run_smoke("fake-test-key")
        self.assertEqual(send.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2])
        self.assertIn("timed out", stderr.getvalue())
        self.assertIn("connection interrupted", stderr.getvalue())
        self.assertEqual(report["verified_claim"]["magnitude_pct"], 3)
