"""Failure classification tests use synthetic responses, never live credentials."""
import unittest
from claude_task import classify

VALID_OUTPUT = {"findings": ["finding"], "evidence": ["packet"], "unknowns": [], "acceptance_checks": ["check"]}

class ClassificationTests(unittest.TestCase):
    def test_zero_exit_auth_error_is_failure(self):
        self.assertEqual(classify(0, {"is_error": True, "result": "OAuth expired"}, "claude-haiku-5-5"), "provider_error")

    def test_unproven_model_is_not_success(self):
        self.assertEqual(classify(0, {"result": "answer", "structured_output": VALID_OUTPUT, "modelUsage": {"other-model": {}}}, "claude-haiku-5-5"), "model_unverified")

    def test_valid_response_still_needs_review(self):
        self.assertEqual(classify(0, {"structured_output": VALID_OUTPUT, "modelUsage": {"claude-haiku-5-5": {}}}, "claude-haiku-5-5"), "awaiting_codex_review")

    def test_content_fields_required_even_with_matching_model(self):
        self.assertEqual(classify(0, {"result": "answer", "modelUsage": {"claude-haiku-5-5": {}}}, "claude-haiku-5-5"), "invalid_task_output")

    def test_malformed_empty_and_truncated(self):
        self.assertEqual(classify(0, None, "haiku"), "invalid_response")
        self.assertEqual(classify(0, {"result": ""}, "haiku"), "empty_result")
        self.assertEqual(classify(0, {"subtype": "error_max_turns", "result": "partial"}, "haiku"), "incomplete")


if __name__ == "__main__":
    unittest.main()
