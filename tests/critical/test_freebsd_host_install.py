"""Native pkg provenance and tuple-specific alternatives never become Linux proof."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from literate_ai.adapters import host_install
from literate_ai.bootstrap.host_install_requirements import (
    HostInstallRequirementError,
    HostInstallTarget,
    compose_toolchain_sboms,
    detect_host_install_target,
    parse_host_install_sbom,
)


class FreeBSDHostInstallTests(unittest.TestCase):
    architecture = "x86_64"
    machine = "amd64"

    def setUp(self):
        self.root = Path(__file__).resolve().parents[2]
        self.path, self.sbom = host_install.load_host_install_sbom(
            self.root / "flavors",
            HostInstallTarget("freebsd", self.architecture),
            flavor_names=("lang-python", "build-make"),
        )

    def test_native_tuple_and_template_agree(self):
        target = detect_host_install_target(system="FreeBSD", machine=self.machine)
        self.assertEqual(target, self.sbom.target)
        self.assertEqual(self.sbom.package_manager.identifier, "pkg")
        self.assertEqual(self.sbom.artifacts, ())
        template = self.root / "src/literate_ai/project_template"
        for path in (self.path, self.root / "flavors/os-base/toolchain.cdx.json"):
            with self.subTest(path=path):
                self.assertEqual(
                    path.read_bytes(),
                    (template / path.relative_to(self.root)).read_bytes(),
                )
        self.assertEqual(
            {
                p.capability
                for p in self.sbom.packages
                if p.capability in {a.capability for a in self.sbom.base.coding_agents}
            },
            {"codex", "pi"},
        )

    def test_missing_agent_or_non_alternative_capability_refuses(self):
        catalog = compose_toolchain_sboms(
            (
                self.sbom.base,
                *host_install._load_flavor_toolchains(self.root / "flavors").values(),
            )
        )
        cases = (
            # A tuple that realizes no coding agent must still refuse; realizing pi
            # alongside codex is what makes either one an alternative for the rest.
            ("coding-agent alternative", {"FreeBSD codex", "FreeBSD pi-coding-agent"}),
            ("git", {"FreeBSD git"}),
            ("gmake", {"FreeBSD gmake"}),
        )
        for label, names in cases:
            document = json.loads(self.path.read_bytes())
            removed = [c for c in document["components"] if c["name"] in names]
            self.assertTrue(removed)
            for entry in removed:
                document["components"].remove(entry)
            # Keep a valid exact graph so failure proves capability coverage.
            gone = {entry["bom-ref"] for entry in removed}
            document["dependencies"] = [
                d for d in document["dependencies"] if d["ref"] not in gone
            ]
            document["dependencies"][0]["dependsOn"] = [
                ref
                for ref in document["dependencies"][0]["dependsOn"]
                if ref not in gone
            ]
            with (
                self.subTest(missing=label),
                self.assertRaisesRegex(HostInstallRequirementError, "does not close"),
            ):
                parse_host_install_sbom(document, base=self.sbom.base, catalog=catalog)

    def test_cmake_uses_native_command_package(self):
        _, sbom = host_install.load_host_install_sbom(
            self.root / "flavors", self.sbom.target, flavor_names=("build-cmake",)
        )
        requirement = next(p for p in sbom.packages if p.capability == "cmake")
        self.assertEqual(requirement.manager_package, "cmake-core")

    def test_lang_cpp_closes_via_native_llvm_pkg_and_probe(self):
        _, sbom = host_install.load_host_install_sbom(
            self.root / "flavors", self.sbom.target, flavor_names=("lang-cpp",)
        )
        requirement = next(p for p in sbom.packages if p.capability == "cxx")
        self.assertEqual(requirement.manager_package, "llvm")
        self.assertEqual(
            requirement.probe_candidates,
            ("/usr/local/bin/clang++", "clang++", "c++"),
        )
        native = Path(tempfile.gettempdir()).resolve() / "freebsd-native-tools"
        pkg, clangxx = str(native / "pkg"), str(native / "clang++")
        for present in (True, False):
            commands = []

            def runner(argv, *, commands=commands, present=present, **kwargs):
                commands.append(argv)
                if argv[0] == pkg:
                    return subprocess.CompletedProcess(
                        argv, 0 if present else 1, "llvm-19.1.7" if present else "", ""
                    )
                return subprocess.CompletedProcess(
                    argv, 0, "FreeBSD clang version 19.1.7", ""
                )

            def locator(command, path):
                return clangxx if command == "clang++" else None

            observed = host_install._observe_native_package(
                requirement,
                sbom=sbom,
                query_path=pkg,
                environment={},
                runner=runner,
                locator=locator,
            )
            self.assertEqual(observed.ready, present)
            self.assertTrue(observed.probe_satisfied)
            self.assertEqual(
                commands, [(pkg, "query", "%n-%v", "llvm"), (clangxx, "--version")]
            )

    def test_explicit_unrealized_provider_refuses_before_probe(self):
        def forbidden(*args, **kwargs):
            self.fail("unsupported provider must not probe or run an ambient command")

        for agent in ("claude", "cursor-agent", "opencode"):
            with (
                self.subTest(agent=agent),
                self.assertRaises(host_install.HostInstallError) as raised,
            ):
                host_install._select_coding_agent(
                    self.sbom,
                    environment={"CODING_CLI": agent},
                    runner=forbidden,
                    locator=forbidden,
                )
            self.assertEqual(
                raised.exception.code, "host-install.coding-agent-unsupported"
            )
            self.assertIn(
                "supported coding agents are: codex, pi", raised.exception.message
            )

    def test_automatic_selection_ignores_ambient_unrealized_provider(self):
        native = Path(tempfile.gettempdir()).resolve() / "freebsd-native-tools"
        pi = str(native / "pi")
        ambient = {"claude", "cursor-agent", "opencode"}
        for pi_present, expected in ((False, "codex"), (True, "pi")):
            visited = []

            def locator(command, path, *, visited=visited, pi_present=pi_present):
                visited.append(command.removesuffix(".cmd").removesuffix(".exe"))
                if command == "pi" and pi_present:
                    return pi
                if command in ambient:
                    return str(native / command)
                return None

            def runner(argv, *, pi_present=pi_present, **kwargs):
                self.assertTrue(pi_present)
                self.assertEqual(argv, (pi, "--version"))
                return subprocess.CompletedProcess(argv, 0, "1.11.0", "")

            with self.subTest(pi_present=pi_present):
                self.assertEqual(
                    host_install._select_coding_agent(
                        self.sbom, environment={}, runner=runner, locator=locator
                    ),
                    expected,
                )
                self.assertEqual(set(visited), {"codex", "pi"})

    def test_native_probe_uses_gmake_and_requires_pkg_provenance(self):
        requirement = next(p for p in self.sbom.packages if p.capability == "make")
        native = Path(tempfile.gettempdir()).resolve() / "freebsd-native-tools"
        pkg, gmake = str(native / "pkg"), str(native / "gmake")
        for present in (True, False):
            commands = []

            def runner(argv, *, commands=commands, present=present, **kwargs):
                commands.append(argv)
                if argv[0] == pkg:
                    return subprocess.CompletedProcess(
                        argv, 0 if present else 1, "gmake-4.4.1" if present else "", ""
                    )
                return subprocess.CompletedProcess(argv, 0, "GNU Make 4.4.1", "")

            def locator(command, path):
                self.assertEqual(command, "gmake")
                return gmake

            observed = host_install._observe_native_package(
                requirement,
                sbom=self.sbom,
                query_path=pkg,
                environment={},
                runner=runner,
                locator=locator,
            )
            self.assertEqual(observed.ready, present)
            self.assertTrue(observed.probe_satisfied)
            self.assertEqual(
                commands, [(pkg, "query", "%n-%v", "gmake"), (gmake, "--version")]
            )

    def test_split_sqlite_requires_native_package_and_working_current_interpreter(self):
        requirement = next(
            p for p in self.sbom.packages if p.capability == "python-sqlite3"
        )
        self.assertEqual(requirement.manager_package, "py312-sqlite3")
        self.assertEqual(requirement.probe_kind, "python-module")
        self.assertIn("select 1", requirement.probe_arguments[-1])
        for registered, usable, python_version in (
            (True, True, "3.12.15"),
            (True, False, "3.12.15"),
            (False, True, "3.12.15"),
            (True, True, "3.11.14"),
        ):
            calls = []

            def runner(
                argv, *, calls=calls, registered=registered, usable=usable, **kwargs
            ):
                calls.append(argv)
                if argv[0] == "pkg":
                    return subprocess.CompletedProcess(
                        argv,
                        0 if registered else 1,
                        "py312-sqlite3-3.12.15" if registered else "",
                        "",
                    )
                self.assertEqual(argv, (sys.executable, *requirement.probe_arguments))
                return subprocess.CompletedProcess(
                    argv, 0 if usable else 1, "", "missing extension"
                )

            with (
                self.subTest(
                    registered=registered, usable=usable, python_version=python_version
                ),
                mock.patch.object(
                    host_install.platform, "python_version", return_value=python_version
                ),
            ):
                observed = host_install._observe_native_package(
                    requirement,
                    sbom=self.sbom,
                    query_path="pkg",
                    environment={},
                    runner=runner,
                    locator=lambda *a: self.fail(
                        "Python module probe must use current interpreter"
                    ),
                )
                self.assertEqual(
                    observed.ready,
                    registered and usable and python_version == "3.12.15",
                )
            self.assertEqual(len(calls), 2)

    def test_declining_install_does_not_run_pkg_install_or_download(self):
        def runner(argv, **kwargs):
            self.assertEqual(argv[0], sys.executable)
            self.assertTrue(
                argv[1:] == ("-c", "import ensurepip,venv")
                or argv[1:] == ("-m", "sqlite3", ":memory:", "select 1")
            )
            return subprocess.CompletedProcess(argv, 0, "", "")

        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(host_install.HostInstallError) as raised:
                host_install.ensure_host_install_dependencies(
                    sbom_root=self.root / "flavors",
                    target=self.sbom.target,
                    flavor_names=("build-make",),
                    environment={
                        "LITAI_INSTALL_DEPENDENCIES": "no",
                        "CODING_CLI": "codex",
                    },
                    runner=runner,
                    locator=lambda *a: None,
                    downloader=lambda *a: self.fail(
                        "declining consent must not download"
                    ),
                    managed_tool_root=Path(temporary),
                    interactive=False,
                )
        self.assertEqual(raised.exception.code, "host-install.dependencies-declined")

    def test_pkg_install_is_reobserved_and_an_old_agent_still_refuses(self):
        # Exercise consent -> exact pkg argv -> query/probe again. A successful
        # package-manager exit never supplies the missing runtime version proof.
        for agent, agent_package, agent_version, ready in (
            ("codex", "codex", "0.162.1", True),
            ("codex", "codex", "0.39.0", False),
            ("pi", "pi-coding-agent", "1.11.0", True),
            ("pi", "pi-coding-agent", "1.10.0", False),
        ):
            installed = False
            installs = []
            versions = {
                "git": "2.56.0",
                "git-lfs": "3.8.0",
                "gmake": "4.4.1",
                agent: agent_version,
            }
            native = Path(tempfile.gettempdir()).resolve() / "freebsd-native-tools"

            def locator(command, path, *, versions=versions, native=native):
                if command in {"pkg", *versions}:
                    return str(native / command)
                return None

            def runner(
                argv, *, native=native, installs=installs, versions=versions, **kwargs
            ):
                nonlocal installed
                if argv[0] == sys.executable:
                    return subprocess.CompletedProcess(argv, 0, "", "")
                if argv[:2] == (str(native / "pkg"), "install"):
                    installs.append(argv)
                    installed = True
                    return subprocess.CompletedProcess(argv, 0, "", "")
                if argv[:2] == (str(native / "pkg"), "query"):
                    package = argv[-1]
                    return subprocess.CompletedProcess(
                        argv,
                        0 if installed else 1,
                        package + "-1.0" if installed else "",
                        "",
                    )
                command = Path(argv[0]).name
                self.assertIn(command, versions)
                return subprocess.CompletedProcess(
                    argv,
                    0 if installed else 1,
                    versions[command] if installed else "",
                    "",
                )

            # This fixture models a FreeBSD Python 3.12 host independently of
            # the interpreter that runs the cross-platform controller suite.
            with (
                self.subTest(agent=agent, version=agent_version),
                tempfile.TemporaryDirectory() as temporary,
                mock.patch.object(
                    host_install.platform, "python_version", return_value="3.12.15"
                ),
            ):

                def execute(agent=agent):
                    return host_install.ensure_host_install_dependencies(
                        sbom_root=self.root / "flavors",
                        target=self.sbom.target,
                        flavor_names=("build-make",),
                        environment={
                            "LITAI_INSTALL_DEPENDENCIES": "yes",
                            "CODING_CLI": agent,
                        },
                        runner=runner,
                        locator=locator,
                        root_user=True,
                        downloader=lambda *a: self.fail(
                            "native pkg tuple cannot download an agent archive"
                        ),
                        managed_tool_root=Path(temporary),
                        interactive=False,
                    )

                if ready:
                    report = execute()
                    self.assertTrue(report.ready)
                    self.assertEqual(report.coding_agent, agent)
                    observation = next(
                        item
                        for item in report.observations
                        if item.requirement.capability == agent
                    )
                    self.assertEqual(observation.manager_package, agent_package)
                    self.assertTrue(observation.manager_installed)
                    self.assertTrue(observation.probe_satisfied)
                    self.assertEqual(observation.observed_version, agent_version)
                else:
                    with self.assertRaises(host_install.HostInstallError) as raised:
                        execute()
                    self.assertEqual(
                        raised.exception.code, "host-install.install-incomplete"
                    )
                (install,) = installs
                self.assertEqual(install[:3], (str(native / "pkg"), "install", "-y"))
                self.assertCountEqual(
                    install[3:],
                    (
                        "python312",
                        "py312-sqlite3",
                        "git",
                        "git-lfs",
                        agent_package,
                        "gmake",
                    ),
                )


if __name__ == "__main__":
    unittest.main()


class FreeBSDArm64HostInstallTests(FreeBSDHostInstallTests):
    architecture = "arm64"
    machine = "arm64"

    def test_both_native_arm_aliases_select_the_complete_pkg_closure(self):
        for machine in ("arm64", "aarch64"):
            with self.subTest(machine=machine):
                target = detect_host_install_target(system="FreeBSD", machine=machine)
                self.assertEqual(target, HostInstallTarget("freebsd", "arm64"))
                path, sbom = host_install.load_host_install_sbom(
                    self.root / "flavors",
                    target,
                    flavor_names=(
                        "os-freebsd",
                        "build-cmake",
                        "lang-cpp",
                        "lang-rust",
                        "build-cargo",
                        "build-make",
                        "lang-typescript",
                        "package-npm",
                    ),
                )
                self.assertEqual(
                    path.relative_to(self.root / "flavors").as_posix(),
                    "os-freebsd/host-install/freebsd/arm64/none.cdx.json",
                )
                self.assertEqual(
                    {requirement.capability for requirement in sbom.packages},
                    {
                        "python",
                        "python-venv",
                        "python-sqlite3",
                        "git",
                        "git-lfs",
                        "codex",
                        "pi",
                        "make",
                        "node",
                        "npm",
                        "rustc",
                        "cargo",
                        "cmake",
                        "cxx",
                    },
                )
                self.assertEqual(sbom.package_manager.identifier, "pkg")
                self.assertEqual(sbom.artifacts, ())

    def test_foreign_architecture_document_is_rejected(self):
        foreign = (
            self.root / "flavors/os-freebsd/host-install/freebsd/x86_64/none.cdx.json"
        )
        catalog = compose_toolchain_sboms(
            (
                self.sbom.base,
                *host_install._load_flavor_toolchains(self.root / "flavors").values(),
            )
        )
        with self.assertRaises(HostInstallRequirementError) as raised:
            parse_host_install_sbom(
                json.loads(foreign.read_bytes()),
                base=self.sbom.base,
                catalog=catalog,
                expected_target=self.sbom.target,
            )
        self.assertEqual(raised.exception.code, "host-install.sbom-target-mismatch")

    def test_unrealized_target_refuses_before_commands_or_downloads(self):
        def forbidden(*args, **kwargs):
            self.fail("unrealized target must refuse before ambient side effects")

        for target in (
            HostInstallTarget("freebsd", "armv7"),
            HostInstallTarget("freebsd", "aarch64"),
            HostInstallTarget("freebsd", "arm64", "cuda"),
        ):
            with (
                self.subTest(target=target),
                self.assertRaises(host_install.HostInstallError) as raised,
            ):
                host_install.ensure_host_install_dependencies(
                    sbom_root=self.root / "flavors",
                    target=target,
                    environment={"LITAI_INSTALL_DEPENDENCIES": "yes"},
                    runner=forbidden,
                    locator=forbidden,
                    downloader=forbidden,
                    interactive=False,
                )
            self.assertEqual(raised.exception.code, "host-install.target-unsupported")
