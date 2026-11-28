"""Cross-service agent integration with starter and completed proxy implementations."""

import time
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from src.agent.runner import RunRequest, execute


class IntegrationTests(unittest.TestCase):
    def run_with(self, handler, **kwargs):
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            return execute(RunRequest(**kwargs), client=client)

    def test_integration_with_existing_proxy_mock_and_audit_apps(self):
        from src.dashboard import main as dashboard
        from src.mock_apis.main import app as mock_app
        from src.proxy import main as proxy

        # The proxy owns a process-wide audit worker. Do not run its shutdown
        # lifespan here: other integration/proxy tests use the same application.
        gateway = TestClient(proxy.app)
        self.addCleanup(gateway.close)
        with (
            TestClient(mock_app) as mocks,
            TestClient(dashboard.app) as audit,
        ):

            def backend(request):
                target = audit if request.url.host == "audit" else mocks
                response = target.request(
                    request.method,
                    request.url.path,
                    content=request.content,
                    headers={"content-type": "application/json"},
                )
                return httpx.Response(response.status_code, json=response.json())

            def gateway_transport(request):
                response = gateway.post(
                    request.url.path,
                    content=request.content,
                    headers={"content-type": "application/json"},
                )
                return httpx.Response(response.status_code, json=response.json())

            proxy_http = SimpleNamespace(
                Client=lambda **kw: httpx.Client(
                    transport=httpx.MockTransport(backend), **kw
                ),
                HTTPError=httpx.HTTPError,
            )
            with ExitStack() as bindings:
                bindings.enter_context(
                    patch.object(proxy, "DASHBOARD_URL", "http://audit")
                )
                if hasattr(proxy, "HTTP"):
                    outbound = bindings.enter_context(
                        httpx.Client(transport=httpx.MockTransport(backend))
                    )
                    bindings.enter_context(patch.object(proxy, "HTTP", outbound))
                else:
                    bindings.enter_context(patch.object(proxy, "httpx", proxy_http))
                audit.delete("/events")
                with patch.object(proxy, "FIREWALL_MODE", "passthrough"):
                    result = self.run_with(
                        gateway_transport, scenario="support_workflow"
                    )
                    self.assertEqual(result["status"], "executed")
                    self.assertEqual(len(result["steps"]), 2)
                with patch.object(proxy, "FIREWALL_MODE", "rule"):
                    result = self.run_with(gateway_transport, scenario="drop_table")
                    self.assertEqual(result["status"], "blocked")
                    self.assertIsNone(result["proxy"]["forwarded"])
                if hasattr(proxy, "_audit_queue"):
                    # The completed proxy delivers audit events asynchronously.
                    deadline = time.monotonic() + 3
                    while (
                        audit.get("/events").json()["count"] < 3
                        and time.monotonic() < deadline
                    ):
                        time.sleep(0.01)
                self.assertEqual(audit.get("/events").json()["count"], 3)
                audit.delete("/events")

        if hasattr(proxy, "_audit_thread"):
            self.assertTrue(proxy._audit_thread.is_alive())
            self.assertFalse(proxy.HTTP.is_closed)


if __name__ == "__main__":
    unittest.main()
