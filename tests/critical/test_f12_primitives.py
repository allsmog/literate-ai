"""Focused unit tests for F-12 leaf primitives (JSON, diagnostics, CodedError)."""

from __future__ import annotations

import io
import json
import math
import os
import unittest
from unittest.mock import patch

from literate_ai._errors import CodedError
from literate_ai.adapters import html_site, live_test_selection
from literate_ai.adapters.models import openai_compatible
from literate_ai.adapters.remote_execution import _redact_diagnostic
from literate_ai.cli import dispatch as cli_dispatch
from literate_ai.contracts._validation import ContractValidationError
from literate_ai.contracts.identity import (
    canonical_json_bytes as contract_canonical_json_bytes,
)
from literate_ai.diagnostics import env_flag, redact_secrets
from literate_ai.skill_ablation_evaluation import _canonical_json as ablation_json
from literate_ai.storage import canonical_json_bytes, finite_json_bytes


class CanonicalVsFiniteJsonTests(unittest.TestCase):
    def test_storage_canonical_json_bytes_delegates_to_strict_v1(self) -> None:
        payload = {"b": [1, True, None, "ok"], "a": 42}
        self.assertEqual(
            canonical_json_bytes(payload),
            contract_canonical_json_bytes(payload),
        )
        with self.assertRaises(ContractValidationError):
            canonical_json_bytes({"ratio": 0.25})
        with self.assertRaises(ContractValidationError):
            canonical_json_bytes({"bad": math.nan})

    def test_finite_json_bytes_permits_finite_floats_and_rejects_nonfinite(
        self,
    ) -> None:
        self.assertEqual(
            finite_json_bytes({"z": 1, "a": 0.25}),
            b'{"a":0.25,"z":1}',
        )
        for bad in (math.nan, math.inf, -math.inf):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                finite_json_bytes({"value": bad})

    def test_migrated_helpers_reject_nan(self) -> None:
        self.assertEqual(ablation_json({"score": 0.75}), '{"score":0.75}')
        with self.assertRaises(ValueError):
            ablation_json({"score": math.nan})
        with self.assertRaises(ValueError):
            openai_compatible._canonical_bytes({"value": math.nan})
        with self.assertRaises(ContractValidationError):
            openai_compatible._canonical_bytes({"value": 0.5})


class DiagnosticsRedactionAndEnvFlagTests(unittest.TestCase):
    def test_redact_secrets_scrubs_url_credentials_and_auth_headers(self) -> None:
        raw = (
            "fetch https://alice:s3cr3tpass@git.example.invalid/org/repo.git "
            "Authorization: Bearer tok_live_123456789 "
            "Authorization: Basic dXNlcjpwYXNz "
            "Proxy-Authorization: raw-proxy-secret "
            "Authorization: CustomTokenValue "
            "env=supersecretvalue99"
        )
        redacted = redact_secrets(raw, {"MY_API_TOKEN": "supersecretvalue99"})
        for leaked in (
            "s3cr3tpass",
            "tok_live_123456789",
            "dXNlcjpwYXNz",
            "raw-proxy-secret",
            "CustomTokenValue",
            "supersecretvalue99",
        ):
            self.assertNotIn(leaked, redacted)
        self.assertIn("https://<redacted>@git.example.invalid/org/repo.git", redacted)
        self.assertIn("Authorization: Bearer <redacted>", redacted)
        self.assertIn("Authorization: Basic <redacted>", redacted)
        self.assertIn("Proxy-Authorization: <redacted>", redacted)
        self.assertIn("Authorization: <redacted>", redacted)

    def test_redact_secrets_preserves_plain_english_auth_phrases(self) -> None:
        prose = "missing bearer or basic authentication; run basic checks"
        self.assertEqual(redact_secrets(prose, {}), prose)

    def test_remote_redact_diagnostic_layers_on_redact_secrets(self) -> None:
        raw = (
            "https://bob:hunter2@example.invalid/repo.git "
            "Authorization: Bearer secret-bearer-999 "
            "Basic dXNlcjpwYXNz "
            "api_key=sk-live-secret "
            "/private/var/tmp/work.log"
        )
        redacted = _redact_diagnostic(raw)
        for leaked in (
            "hunter2",
            "secret-bearer-999",
            "dXNlcjpwYXNz",
            "sk-live-secret",
        ):
            self.assertNotIn(leaked, redacted)
        self.assertIn("<redacted>", redacted)
        self.assertIn("<private-path>", redacted)

    def test_env_flag_parsing_and_callers(self) -> None:
        for truthy in ("1", "true", "TRUE", " yes ", "On"):
            self.assertTrue(env_flag("FLAG", environ={"FLAG": truthy}))
        for falsy in ("0", "false", "FALSE", " no ", "Off"):
            self.assertFalse(env_flag("FLAG", default=True, environ={"FLAG": falsy}))
        self.assertFalse(env_flag("FLAG", environ={}))
        self.assertTrue(env_flag("FLAG", default=True, environ={}))
        self.assertTrue(env_flag("FLAG", default=True, environ={"FLAG": "auto"}))
        self.assertFalse(env_flag("FLAG", default=False, environ={"FLAG": "auto"}))

        self.assertTrue(
            live_test_selection.live_gate_is_remote({"LITAI_REMOTE_LIVE_GATE": "on"})
        )
        self.assertFalse(
            live_test_selection.live_gate_is_remote({"LITAI_REMOTE_LIVE_GATE": "0"})
        )

        for raw, expected in (
            ("0", "off"),
            ("false", "off"),
            ("1", "always"),
            ("yes", "always"),
            ("auto", "auto"),
            ("", "auto"),
        ):
            with patch.dict(os.environ, {html_site.LIVE_SITE_ENV: raw}):
                self.assertEqual(html_site._live_mode(), expected)


class CodedErrorTests(unittest.TestCase):
    def test_coded_error_contract_and_cli_dispatch_recognition(self) -> None:
        class _SampleCodedError(CodedError):
            pass

        err = _SampleCodedError(
            "sample.failed", "something broke", details={"item": 3}
        )
        self.assertIsInstance(err, RuntimeError)
        self.assertEqual(err.code, "sample.failed")
        self.assertEqual(err.message, "something broke")
        self.assertEqual(err.details, {"item": 3})
        self.assertEqual(str(err), "sample.failed: something broke")
        self.assertTrue(cli_dispatch._is_known_cli_error(err))

        plain = CodedError("sample.plain", "no details")
        self.assertIsNone(plain.details)

        stderr = io.StringIO()
        stdout = io.StringIO()

        def _raise_coded(_args: object) -> int:
            raise _SampleCodedError(
                "sample.dispatched", "handled cleanly", details={"k": "v"}
            )

        with patch.object(cli_dispatch, "_handle", side_effect=_raise_coded):
            status = cli_dispatch.main(
                ["status", "--json"], stdout=stdout, stderr=stderr
            )
        self.assertEqual(status, 2)
        envelope = json.loads(stderr.getvalue())
        self.assertFalse(envelope["ok"])
        self.assertEqual(envelope["error"]["code"], "sample.dispatched")
        self.assertEqual(envelope["error"]["message"], "handled cleanly")
        self.assertEqual(envelope["error"]["details"], {"k": "v"})


if __name__ == "__main__":
    unittest.main()
