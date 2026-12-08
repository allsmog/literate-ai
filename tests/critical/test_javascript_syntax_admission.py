"""Actual parser behavior and refusal witnesses for syntax-only admission."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from literate_ai.adapters.builders._javascript_syntax import (
    JavaScriptSyntaxAdmission,
    javascript_grammar,
)
from literate_ai.adapters.builders._process import BoundedProcessResult
from literate_ai.adapters.builders.javascript import controlled_node_environment
from literate_ai.adapters.builders.python import BuildError


class JavaScriptSyntaxAdmissionTests(unittest.TestCase):
    def admission(self, root, *, runner=None, clock=None, current=None):
        node = shutil.which("node")
        if node is None:
            self.skipTest("native Node is required")
        options = {}
        if runner is not None:
            options["process_runner"] = runner
        if clock is not None:
            options["clock"] = clock
        return JavaScriptSyntaxAdmission(
            [node],
            cwd=root,
            environment=controlled_node_environment(dict(os.environ)),
            timeout_seconds=10,
            stdout_limit_bytes=65536,
            stderr_limit_bytes=65536,
            require_current=current or (lambda: None),
            **options,
        )

    def test_real_parser_distinguishes_grammars_without_executing_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            # Each accepted source would throw if the carrier executed it.
            for grammar, source, opposite in (
                ("commonjs", b"throw new Error('never'); return;", b"export {};"),
                ("module", b"export {}; throw new Error('never');", b"return;"),
            ):
                with self.subTest(grammar=grammar):
                    checker = self.admission(root)
                    completed = checker.check(source, grammar=grammar)
                    self.assertEqual(completed.returncode, 0)
                    self.assertEqual((completed.stdout, completed.stderr), (b"", b""))
                    with self.assertRaises(BuildError) as raised:
                        checker.check(opposite, grammar=grammar)
                    self.assertEqual(
                        raised.exception.code, "builder.javascript_check_failed"
                    )
                    with self.assertRaises(BuildError):
                        checker.check(b"const invalid = <JSX/>;", grammar=grammar)

    def test_always_success_carrier_cannot_admit_invalid_source(self):
        runner = Mock(return_value=BoundedProcessResult(0, b"", b""))
        with tempfile.TemporaryDirectory() as temporary:
            checker = self.admission(Path(temporary), runner=runner)
            with self.assertRaises(BuildError) as raised:
                checker.check(b"const invalid = <JSX/>;", grammar="commonjs")
            self.assertEqual(
                raised.exception.code, "builder.javascript_check_carrier_unqualified"
            )
            self.assertEqual(runner.call_count, 2)

    def test_unrelated_negative_failure_is_not_syntax_rejection(self):
        runner = Mock(
            side_effect=[
                BoundedProcessResult(0, b"", b""),
                BoundedProcessResult(1, b"", b"Error: runtime unavailable"),
            ]
        )
        with tempfile.TemporaryDirectory() as temporary:
            checker = self.admission(Path(temporary), runner=runner)
            with self.assertRaises(BuildError) as raised:
                checker.check(b"", grammar="module")
            self.assertEqual(
                raised.exception.code, "builder.javascript_check_carrier_unqualified"
            )

    def test_signal_or_abnormal_status_is_not_syntax_rejection(self):
        for status in [-9, -11, 256, 3221225786]:
            with (
                self.subTest(status=status),
                tempfile.TemporaryDirectory() as temporary,
            ):
                runner = Mock(
                    side_effect=[
                        BoundedProcessResult(0, b"", b""),
                        BoundedProcessResult(
                            status, b"", b"SyntaxError: partial output"
                        ),
                    ]
                )
                checker = self.admission(Path(temporary), runner=runner)
                with self.assertRaises(BuildError) as raised:
                    checker.check(b"", grammar="module")
                self.assertEqual(
                    raised.exception.code,
                    "builder.javascript_check_carrier_unqualified",
                )

    def test_target_success_requires_both_output_streams_empty(self):
        for stdout, stderr in [
            (b"unexpected output", b""),
            (b"", b"unexpected output"),
        ]:
            with (
                self.subTest(stdout=stdout, stderr=stderr),
                tempfile.TemporaryDirectory() as temporary,
            ):
                runner = Mock(
                    side_effect=[
                        BoundedProcessResult(0, b"", b""),
                        BoundedProcessResult(1, b"", b"SyntaxError"),
                        BoundedProcessResult(0, stdout, stderr),
                    ]
                )
                checker = self.admission(Path(temporary), runner=runner)
                with self.assertRaises(BuildError) as raised:
                    checker.check(b"", grammar="commonjs")
                self.assertEqual(
                    raised.exception.code, "builder.javascript_check_failed"
                )

    def test_deadline_is_shared_across_controls_and_artifacts(self):
        elapsed = [0.0]
        observed_budgets = []

        def run(command, **kwargs):
            observed_budgets.append(kwargs["timeout_seconds"])
            elapsed[0] += 3
            if kwargs["input_bytes"] == b"return;\n":
                return BoundedProcessResult(1, b"", b"SyntaxError")
            return BoundedProcessResult(0, b"", b"")

        with tempfile.TemporaryDirectory() as temporary:
            checker = self.admission(
                Path(temporary), runner=run, clock=lambda: elapsed[0]
            )
            checker.check(b"export {};", grammar="module")
            with self.assertRaises(BuildError) as raised:
                checker.check(b"", grammar="module")
            self.assertEqual(raised.exception.code, "builder.javascript_check_timeout")
            self.assertEqual(observed_budgets, [10, 7, 4, 1])

    def test_tool_guard_runs_after_carrier_failure(self):
        current = Mock()
        runner = Mock(side_effect=BuildError("carrier.failed", "retained failure"))
        with tempfile.TemporaryDirectory() as temporary:
            checker = self.admission(Path(temporary), runner=runner, current=current)
            with self.assertRaises(BuildError):
                checker.check(b"", grammar="commonjs")
        self.assertEqual(current.call_count, 2)

    def test_unknown_grammar_refuses_before_launch(self):
        runner = Mock()
        with tempfile.TemporaryDirectory() as temporary:
            checker = self.admission(Path(temporary), runner=runner)
            with self.assertRaises(BuildError) as raised:
                checker.check(b"", grammar="unspecified")
        self.assertEqual(
            raised.exception.code, "builder.javascript_grammar_unavailable"
        )
        runner.assert_not_called()


class JavaScriptGrammarAuthorityTests(unittest.TestCase):
    def test_nearest_scope_and_explicit_extensions_select_different_grammars(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / "package.json").write_text('{"type":"commonjs"}')
            nested = root / "nested"
            nested.mkdir()
            manifest = nested / "package.json"
            manifest.write_text('{"type":"module"}')
            for extension, expected, context in (
                (".js", "module", manifest),
                (".cjs", "commonjs", None),
                (".mjs", "module", None),
            ):
                source = nested / ("file" + extension)
                source.write_bytes(b"")
                self.assertEqual(
                    javascript_grammar(source, source_root=root),
                    (expected, context, manifest.read_bytes() if context else None),
                )

    def test_untyped_or_malformed_nearest_scope_cannot_borrow_parent_type(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / "package.json").write_text('{"type":"commonjs"}')
            nested = root / "nested"
            nested.mkdir()
            source = nested / "main.js"
            source.write_bytes(b"")
            for raw in [b"{}", b"[]", b"not json", b'{"type":"unsupported"}']:
                with self.subTest(package=raw):
                    (nested / "package.json").write_bytes(raw)
                    with self.assertRaises(BuildError) as raised:
                        javascript_grammar(source, source_root=root)
                    self.assertEqual(
                        raised.exception.code, "builder.javascript_grammar_unavailable"
                    )

    def test_outside_and_noncanonical_paths_refuse_before_scope_walk(self):
        with tempfile.TemporaryDirectory() as temporary:
            outer = Path(temporary).resolve()
            root = outer / "owned"
            root.mkdir()
            source = outer / "main.js"
            source.write_bytes(b"")
            for candidate in [source, root / ".." / "main.js"]:
                with self.subTest(source=candidate):
                    with self.assertRaises(BuildError):
                        javascript_grammar(candidate, source_root=root)
