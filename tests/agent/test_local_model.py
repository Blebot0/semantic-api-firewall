"""Local generation endpoint contract without loading weights in unit tests."""

import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from src.agent.local_model import app


class LocalModelTests(unittest.TestCase):
    def setUp(self):
        self.engine = Mock()
        self.engine.name = "local-test-model"
        self.engine.device = "cpu"
        self.engine.complete.return_value = ('{"final":"done"}', "stop")
        self.loader = patch(
            "src.agent.local_model.LocalEngine", return_value=self.engine
        )
        self.loader.start()
        self.client = TestClient(app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.loader.stop()

    def body(self, **kwargs):
        return {
            "model": "local-test-model",
            "messages": [{"role": "user", "content": "A task"}],
            **kwargs,
        }

    def test_health_reports_loaded_model(self):
        self.assertEqual(
            self.client.get("/health").json(),
            {
                "status": "ok",
                "mode": "model",
                "model": "local-test-model",
                "device": "cpu",
            },
        )

    def test_completion_contract_and_requested_token_limit(self):
        response = self.client.post(
            "/v1/chat/completions", json=self.body(max_tokens=128)
        )
        self.assertEqual(response.status_code, 200)
        choice = response.json()["choices"][0]
        self.assertEqual(choice["message"]["content"], '{"final":"done"}')
        self.assertEqual(choice["finish_reason"], "stop")
        self.engine.complete.assert_called_once_with(
            [{"role": "user", "content": "A task"}], 128
        )

    def test_unknown_model_and_unsupported_requests_rejected(self):
        self.assertEqual(
            self.client.post(
                "/v1/chat/completions", json=self.body(model="other")
            ).status_code,
            400,
        )
        for values in [
            {"stream": True},
            {"temperature": 0.5},
            {"max_tokens": 0},
            {"max_tokens": 1025},
            {"messages": []},
        ]:
            with self.subTest(values=values):
                self.assertEqual(
                    self.client.post(
                        "/v1/chat/completions", json=self.body(**values)
                    ).status_code,
                    422,
                )
        self.engine.complete.assert_not_called()


if __name__ == "__main__":
    unittest.main()
