from __future__ import annotations

import io
import json
import unittest
import urllib.error
import urllib.request
from email.message import Message
from typing import cast
from unittest.mock import patch

from policy_system.model_providers import AnthropicToolClient


class _Response:
    def __init__(self, body: dict[str, object]) -> None:
        self._body = json.dumps(body).encode("utf-8")

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return self._body


class AnthropicToolClientTests(unittest.TestCase):
    def test_request_omits_deprecated_temperature(self) -> None:
        response = _Response(
            {"content": [{"type": "text", "text": '{"title":"Reviewed"}'}]}
        )
        observed: dict[str, object] = {}

        def fake_urlopen(request: urllib.request.Request, timeout: float) -> _Response:
            data = request.data
            if not isinstance(data, bytes):
                raise AssertionError("The model request must include a JSON body.")
            observed["payload"] = json.loads(data)
            observed["timeout"] = timeout
            return response

        client = AnthropicToolClient(
            api_key="test-only-not-a-credential",
            model="claude-sonnet-5-5",
        )

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = client.run_with_tools(
                system_prompt="Return one JSON object.",
                messages=[{"role": "user", "content": "Test-only input."}],
                tools_spec=[],
                tool_executor=lambda _name, _args: {},
            )

        payload = cast(dict[str, object], observed["payload"])
        self.assertNotIn("temperature", payload)
        self.assertEqual(observed["timeout"], 30)
        self.assertEqual(result, '{"title":"Reviewed"}')

    def test_provider_rejection_becomes_a_safe_runtime_error(self) -> None:
        error = urllib.error.HTTPError(
            "https://api.anthropic.com/v1/messages",
            400,
            "Bad Request",
            Message(),
            io.BytesIO(b'{"error":{"message":"provider detail"}}'),
        )
        client = AnthropicToolClient(
            api_key="test-only-not-a-credential",
            model="claude-sonnet-5-5",
        )

        with patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaisesRegex(
                RuntimeError,
                r"LLM_PROVIDER_REQUEST_FAILED:.*HTTP 400",
            ) as raised:
                client.run_with_tools(
                    system_prompt="Return one JSON object.",
                    messages=[{"role": "user", "content": "Test-only input."}],
                    tools_spec=[],
                    tool_executor=lambda _name, _args: {},
                )

        self.assertNotIn("provider detail", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
