"""Both generated drivers retain real parser admission without site packages."""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

from literate_ai.adapters.multi_entrypoint_build import (
    standalone_driver_payload,
    standalone_driver_source,
)
from literate_ai.adapters.standard_project import (
    _STANDARD_JAVASCRIPT_BUILD_DRIVER,
    _STANDARD_JAVASCRIPT_BUILD_PAYLOAD,
)
from literate_ai.contracts import ComponentCommandPhase, ComponentLifecycleCommand


def encoded(value):
    return base64.urlsafe_b64encode(zlib.compress(json.dumps(value).encode())).decode()


class JavaScriptGeneratedDriverTests(unittest.TestCase):
    def invoke(
        self, root, variant, compiler, *, typed=True, invalid=False, tamper=False
    ):
        source = root / "source-tree"
        source.joinpath("source").mkdir(parents=True)
        source.joinpath("source/main.js").write_text(
            "const invalid = <JSX/>;"
            if invalid
            else "throw new Error('never execute'); return;"
        )
        source.joinpath("source/inspect.mjs").write_text(
            "export {}; throw new Error('never execute');"
        )
        nested = source / "source/nested"
        nested.mkdir()
        (nested / "package.json").write_text('{"type":"module"}')
        (nested / "esm.js").write_text("export {}; throw new Error('never execute');")
        (nested / "common.cjs").write_text("throw new Error('never execute'); return;")
        if typed:
            source.joinpath("package.json").write_text('{"type":"commonjs"}')
        artifact = root / "artifacts"
        artifact.mkdir()
        output = artifact / "primary"
        objects = root / "objects"
        if variant == "single":
            driver = _STANDARD_JAVASCRIPT_BUILD_DRIVER
            payload = _STANDARD_JAVASCRIPT_BUILD_PAYLOAD
            arguments = [
                "javascript-tree",
                json.dumps(compiler),
                encoded([]),
                str(source),
                "source/main.js",
                str(objects),
                str(output),
            ]
        else:
            driver = standalone_driver_source(javascript=True)
            payload = standalone_driver_payload(javascript=True)
            arguments = [
                "javascript-tree",
                json.dumps(compiler),
                encoded([]),
                str(source),
                str(objects),
                str(artifact),
                str(output),
                encoded(
                    [
                        {"source": "source/main.js", "export_id": "primary"},
                        {"source": "source/inspect.mjs", "export_id": "inspector"},
                    ]
                ),
            ]
        if tamper:
            payload = ("!" + payload[0][1:], *payload[1:])
        arguments.extend(payload)
        authored_arguments = list(arguments)
        authored_arguments[3] = "{source_root}"
        authored_arguments[5 if variant == "single" else 4] = "{object_root}"
        authored_arguments[6] = "{export_path}"
        if variant != "single":
            authored_arguments[5] = "{artifact_root}"
        ComponentLifecycleCommand(
            ComponentCommandPhase.BUILD, ("{tool}", "-c", driver, *authored_arguments)
        )
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-c", driver, *arguments],
            cwd=artifact,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        return result, source, output, artifact

    def test_changed_payload_refuses_before_tool_execution_or_publication(self):
        for variant in ["single", "multi"]:
            with (
                self.subTest(driver=variant),
                tempfile.TemporaryDirectory() as temporary,
            ):
                result, _source, output, artifact = self.invoke(
                    Path(temporary), variant, [sys.executable], tamper=True
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("build driver payload identity mismatch", result.stderr)
                self.assertFalse(output.exists())
                self.assertFalse((artifact / "inspector").exists())

    def test_real_commonjs_and_esm_parse_without_execution_or_framework_install(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("native Node is required")
        for variant in ["single", "multi"]:
            with (
                self.subTest(driver=variant),
                tempfile.TemporaryDirectory() as temporary,
            ):
                result, source, output, artifact = self.invoke(
                    Path(temporary), variant, [node]
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                exports = (
                    [output]
                    if variant == "single"
                    else [output, artifact / "inspector"]
                )
                for export in exports:
                    for relative in [
                        "source/main.js",
                        "source/inspect.mjs",
                        "package.json",
                        "source/nested/package.json",
                        "source/nested/esm.js",
                        "source/nested/common.cjs",
                    ]:
                        self.assertEqual(
                            (export / relative).read_bytes(),
                            (source / relative).read_bytes(),
                        )

    def test_real_syntax_error_leaves_no_published_exports(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("native Node is required")
        for variant in ["single", "multi"]:
            with (
                self.subTest(driver=variant),
                tempfile.TemporaryDirectory() as temporary,
            ):
                result, _source, output, artifact = self.invoke(
                    Path(temporary), variant, [node], invalid=True
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("SyntaxError", result.stderr)
                self.assertFalse(output.exists())
                self.assertFalse((artifact / "inspector").exists())

    def test_unknown_js_grammar_is_not_inferred_from_parse_success(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("native Node is required")
        for variant in ["single", "multi"]:
            with (
                self.subTest(driver=variant),
                tempfile.TemporaryDirectory() as temporary,
            ):
                result, _source, output, artifact = self.invoke(
                    Path(temporary), variant, [node], typed=False
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Script needs an explicit", result.stderr)
                self.assertFalse(output.exists())
                self.assertFalse((artifact / "inspector").exists())

    def test_always_success_carrier_cannot_publish_either_export(self):
        for variant in ["single", "multi"]:
            with (
                self.subTest(driver=variant),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                carrier = root / "always-success.py"
                carrier.write_text("raise SystemExit(0)\n")
                result, _source, output, artifact = self.invoke(
                    root, variant, [sys.executable, str(carrier)], invalid=True
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("opposite-grammar control", result.stderr)
                self.assertFalse(output.exists())
                self.assertFalse((artifact / "inspector").exists())
