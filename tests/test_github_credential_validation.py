import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from coding_routes import router


class GitHubCredentialValidationTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(router)
        self.client = TestClient(app)

    def post(self, **kwargs):
        with patch("coding_routes.local_request"):
            return self.client.post("/api/coding/github/connect", **kwargs)

    def assert_secret_not_returned(self, response, secret):
        self.assertEqual(response.status_code, 422)
        self.assertNotIn(secret, response.text)
        self.assertNotIn(secret, repr(response.json()))

    def test_short_token_receives_fixed_http_error_without_echo(self):
        submitted = "short-secret-123"
        with patch("coding_routes.connect_github") as connect:
            response = self.post(json={"token": submitted})
        self.assert_secret_not_returned(response, submitted)
        self.assertEqual(response.json()["detail"], "GitHub token must be between 20 and 512 characters.")
        connect.assert_not_called()

    def test_overlong_token_receives_fixed_http_error_without_echo(self):
        submitted = "too-long-github-secret-" + ("X" * 520)
        with patch("coding_routes.connect_github") as connect:
            response = self.post(json={"token": submitted})
        self.assert_secret_not_returned(response, submitted)
        self.assertEqual(response.json()["detail"], "GitHub token must be between 20 and 512 characters.")
        connect.assert_not_called()

    def test_array_token_shape_does_not_echo_nested_credential(self):
        submitted = "recognizable-github-token-in-array-123456"
        response = self.post(json={"token": [submitted]})
        self.assert_secret_not_returned(response, submitted)
        self.assertEqual(response.json()["detail"], "Invalid GitHub connection request.")

    def test_object_token_shape_does_not_echo_nested_credential(self):
        submitted = "recognizable-github-token-in-object-123456"
        response = self.post(json={"token": {"value": submitted}})
        self.assert_secret_not_returned(response, submitted)
        self.assertEqual(response.json()["detail"], "Invalid GitHub connection request.")

    def test_missing_or_null_token_has_generic_validation_response(self):
        for payload in ({}, {"token": None}):
            with self.subTest(payload=payload):
                response = self.post(json=payload)
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json()["detail"], "Invalid GitHub connection request.")

    def test_malformed_json_does_not_echo_body(self):
        submitted = "recognizable-malformed-json-secret-123456"
        response = self.post(
            content='{"token": "' + submitted + '"',
            headers={"Content-Type": "application/json"},
        )
        self.assert_secret_not_returned(response, submitted)
        self.assertEqual(response.json()["detail"], "Invalid GitHub connection request.")

    def test_valid_token_is_passed_unchanged_to_connection_broker(self):
        submitted = "ghp_valid_test_token_12345678901234567890"
        with (
            patch("coding_routes.local_request"),
            patch("coding_routes.connect_github", return_value={"connected": True}) as connect,
        ):
            response = self.client.post(
                "/api/coding/github/connect",
                json={"token": submitted},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"connected": True})
        connect.assert_called_once_with(submitted)


if __name__ == "__main__":
    unittest.main()
