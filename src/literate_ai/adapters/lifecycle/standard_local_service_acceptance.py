"""Persistent service, browser frontend, and IPC surface independent acceptance."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import replace

from literate_ai.adapters._processes import (
    ProcessTreeOwnership,
    create_process_tree_ownership,
    terminate_process_tree,
)
from literate_ai.adapters.lifecycle._service_http import open_service_request
from literate_ai.contracts.executable_components import (
    PackageEntrypoint,
    PackagePlan,
    PackageResult,
)
from literate_ai.contracts.identity import ContentIdentity, canonical_identity
from literate_ai.contracts.product_json import (
    product_json_identity,
    product_json_values_equal,
)
from literate_ai.diagnostics import trace_subprocess

from .standard_local_types import (
    _CHILD_DIAGNOSTIC_BYTES,
    _PRIVATE_CHILD_PATH,
    LocalProjectPackageCustody,
    LocalStandardLifecycleError,
    PersistentServiceAcceptanceError,
    _call_local_tree_identity,
    _parse_sse_events,
)


class _StandardLocalServiceAcceptanceMixin:
    """Persistent service, browser frontend, and IPC surface independent acceptance."""

    def _service_acceptance_identity(self, document, scope):
        if scope.evidence_identity is None:
            return self._record_evidence(document)
        document = {
            **document,
            "schema": document["schema"].removesuffix("@1") + "@2",
            "native_sdk_execution_identity": scope.evidence_identity.uri,
        }
        return self._record_evidence(document)

    def _accept_persistent_service(
        self,
        custody: LocalProjectPackageCustody,
        package_plan: PackagePlan,
        package_result: PackageResult,
        contract: object,
        root_integration_test_identity: ContentIdentity,
        packaged_execution_identity: ContentIdentity,
        package_entrypoint: PackageEntrypoint | None = None,
    ) -> ContentIdentity:
        from literate_ai.adapters.component_acceptance import (
            PersistentServiceAcceptance,
        )

        if not isinstance(contract, PersistentServiceAcceptance):
            raise LocalStandardLifecycleError(
                "persistent-service contract is not typed"
            )
        contract_identity = contract.identity
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        base_url = f"http://127.0.0.1:{port}"

        def expand(value: str) -> str:
            return value.replace("{port}", str(port)).replace("{base_url}", base_url)

        with self._packaged_service_command(
            custody,
            package_entrypoint,
            arguments=tuple(expand(value) for value in contract.arguments),
            environment={name: expand(value) for name, value in contract.environment},
        ) as scope:
            command = scope.argv
            child_environment = dict(scope.environment)
            observations: list[dict[str, object]] = []
            started = time.monotonic()
            with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
                ownership = create_process_tree_ownership()
                try:
                    trace_subprocess(
                        command, cwd=custody.root, environment=child_environment
                    )
                    process = subprocess.Popen(
                        command,
                        cwd=custody.root,
                        env=child_environment,
                        stdin=subprocess.DEVNULL,
                        stdout=stdout,
                        stderr=stderr,
                        **ownership.popen_options,
                    )
                except OSError as exc:
                    ownership.release()
                    raise LocalStandardLifecycleError(
                        "persistent-service acceptance process could not start"
                    ) from exc
                ownership.bind(process.pid)
                monitor_stop = threading.Event()
                monitor_error: list[str] = []

                def monitor() -> None:
                    while not monitor_stop.wait(0.02):
                        if (
                            os.fstat(stdout.fileno()).st_size
                            > contract.stdout_limit_bytes
                        ):
                            monitor_error.append(
                                "persistent-service stdout exceeded its byte budget"
                            )
                        elif (
                            os.fstat(stderr.fileno()).st_size
                            > contract.stderr_limit_bytes
                        ):
                            monitor_error.append(
                                "persistent-service stderr exceeded its byte budget"
                            )
                        elif (
                            time.monotonic() - started
                            > contract.process_timeout_seconds
                        ):
                            monitor_error.append(
                                "persistent-service acceptance exceeded its "
                                "process deadline"
                            )
                        if monitor_error:
                            terminate_process_tree(
                                process,
                                environment=child_environment,
                                ownership=ownership,
                            )
                            return

                monitor_thread = threading.Thread(target=monitor, daemon=True)
                monitor_thread.start()
                try:
                    readiness_deadline = started + contract.startup_timeout_seconds
                    while True:
                        self._check_service_process(
                            process,
                            stdout,
                            stderr,
                            contract,
                            started,
                            phase="readiness",
                        )
                        remaining = readiness_deadline - time.monotonic()
                        if remaining <= 0:
                            raise LocalStandardLifecycleError(
                                "persistent-service readiness probe did not pass "
                                "before its deadline"
                            )
                        try:
                            self._observe_service_request(
                                contract.readiness,
                                base_url,
                                observations,
                                timeout_seconds=min(1.0, remaining),
                            )
                            break
                        except (
                            OSError,
                            urllib.error.URLError,
                            LocalStandardLifecycleError,
                        ) as exc:
                            if time.monotonic() >= readiness_deadline:
                                raise LocalStandardLifecycleError(
                                    "persistent-service readiness probe did not pass "
                                    "before its deadline"
                                ) from exc
                            time.sleep(0.05)
                    for request in contract.requests:
                        self._check_service_process(
                            process,
                            stdout,
                            stderr,
                            contract,
                            started,
                            phase="requests",
                        )
                        self._observe_service_request(request, base_url, observations)
                finally:
                    monitor_stop.set()
                    self._stop_service_process(
                        process,
                        contract.shutdown_timeout_seconds,
                        child_environment,
                        ownership,
                    )
                    ownership.release()
                    monitor_thread.join(timeout=1)
                    self._check_service_output(stdout, stderr, contract)
                if monitor_error:
                    raise LocalStandardLifecycleError(monitor_error[0])
        if contract.identity != contract_identity:
            raise LocalStandardLifecycleError(
                "persistent-service acceptance contract changed"
            )
        if _call_local_tree_identity(custody.root) != custody.tree_identity:
            raise LocalStandardLifecycleError(
                "persistent-service acceptance mutated immutable package custody"
            )
        return self._service_acceptance_identity(
            {
                "schema": "literate-ai/local-persistent-service-acceptance@1",
                "package_plan_identity": package_plan.identity.uri,
                "package_result_identity": package_result.identity.uri,
                "root_integration_test_identity": root_integration_test_identity.uri,
                "packaged_execution_identity": packaged_execution_identity.uri,
                "contract_identity": contract.identity.uri,
                "observations": observations,
            },
            scope,
        )

    @staticmethod
    def _bounded_child_text(stream, limit: int) -> str:
        stream.flush()
        position = stream.tell()
        try:
            stream.seek(0)
            payload = stream.read(min(limit, _CHILD_DIAGNOSTIC_BYTES))
        finally:
            stream.seek(position)
        if isinstance(payload, bytes):
            text = payload.decode("utf-8", "replace")
        else:
            text = str(payload)
        return _PRIVATE_CHILD_PATH.sub(
            "<private-path>", text.replace("\x00", "")
        ).strip()

    @staticmethod
    def _check_service_output(stdout, stderr, contract: object) -> None:
        stdout.flush()
        stderr.flush()
        if os.fstat(stdout.fileno()).st_size > contract.stdout_limit_bytes:
            raise LocalStandardLifecycleError(
                "persistent-service stdout exceeded its byte budget"
            )
        if os.fstat(stderr.fileno()).st_size > contract.stderr_limit_bytes:
            raise LocalStandardLifecycleError(
                "persistent-service stderr exceeded its byte budget"
            )

    def _check_service_process(
        self,
        process,
        stdout,
        stderr,
        contract: object,
        started: float,
        *,
        phase: str = "acceptance",
    ) -> None:
        self._check_service_output(stdout, stderr, contract)
        status = process.poll()
        if status is not None:
            stdout_text = self._bounded_child_text(stdout, contract.stdout_limit_bytes)
            stderr_text = self._bounded_child_text(stderr, contract.stderr_limit_bytes)
            contract_identity = getattr(
                getattr(contract, "identity", None), "uri", None
            )
            detail = stderr_text or stdout_text or "(no child output)"
            message = (
                "persistent-service exited before acceptance completed "
                f"(phase={phase}, status={status}"
                + (
                    f", contract={contract_identity}"
                    if isinstance(contract_identity, str)
                    else ""
                )
                + f"): {detail}"
            )
            raise PersistentServiceAcceptanceError(
                "lifecycle.persistent-service.exited",
                message,
                phase=phase,
                returncode=status,
                stdout=stdout_text,
                stderr=stderr_text,
                contract_identity=contract_identity
                if isinstance(contract_identity, str)
                else None,
            )
        if time.monotonic() - started > contract.process_timeout_seconds:
            raise LocalStandardLifecycleError(
                "persistent-service acceptance exceeded its process deadline"
            )

    @staticmethod
    def _stop_service_process(
        process,
        shutdown_timeout_seconds: float,
        environment: Mapping[str, str],
        ownership: ProcessTreeOwnership | None = None,
    ) -> None:
        try:
            if process.poll() is not None:
                return
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGTERM)
            else:
                # CREATE_NEW_PROCESS_GROUP is set at spawn. CTRL_BREAK is the
                # graceful Windows analogue of SIGTERM; process.terminate() is
                # TerminateProcess and cannot run a Python signal handler.
                os.kill(process.pid, signal.CTRL_BREAK_EVENT)
            process.wait(timeout=shutdown_timeout_seconds)
        except (OSError, ProcessLookupError, subprocess.TimeoutExpired):
            pass
        finally:
            # The root may exit while descendants keep serving or holding SDK
            # files. Always retire the owned group/job before releasing custody.
            terminate_process_tree(
                process, environment=environment, ownership=ownership
            )
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=5)

    @staticmethod
    def _observe_service_request(
        probe: object,
        base_url: str,
        observations: list[dict[str, object]],
        *,
        timeout_seconds: float | None = None,
    ) -> None:
        from literate_ai.adapters.component_acceptance import ServiceHttpProbe

        if not isinstance(probe, ServiceHttpProbe):
            raise LocalStandardLifecycleError(
                "persistent-service HTTP probe is not typed"
            )
        outbound = urllib.request.Request(
            base_url + probe.path,
            data=probe.body,
            headers=dict(probe.headers),
            method=probe.method,
        )
        request_timeout = (
            probe.timeout_seconds
            if timeout_seconds is None
            else min(probe.timeout_seconds, timeout_seconds)
        )
        try:
            response = open_service_request(outbound, timeout=request_timeout)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = response.read(probe.response_limit_bytes + 1)
            status = response.status
            headers = {
                name.casefold(): value for name, value in response.headers.items()
            }
        if len(body) > probe.response_limit_bytes:
            raise LocalStandardLifecycleError(
                "persistent-service HTTP response exceeded its byte budget"
            )
        if status != probe.expected_status:
            raise LocalStandardLifecycleError(
                f"persistent-service HTTP status differed: expected "
                f"{probe.expected_status}, observed {status}"
            )
        for name, expected in probe.expected_headers:
            if headers.get(name.casefold()) != expected:
                raise LocalStandardLifecycleError(
                    f"persistent-service HTTP header differed: {name}"
                )
        text: str | None = None
        if probe.expected_text_contains or probe.expected_sse_events:
            try:
                text = body.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise LocalStandardLifecycleError(
                    "persistent-service HTTP response was not valid UTF-8"
                ) from exc
        for expected in probe.expected_text_contains:
            assert text is not None
            if expected not in text:
                raise LocalStandardLifecycleError(
                    "persistent-service HTTP response omitted expected text"
                )
        result_identity: str | None = None
        if probe.expected_json_present:
            try:
                result = json.loads(body)
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise LocalStandardLifecycleError(
                    "persistent-service HTTP response was not valid JSON"
                ) from exc
            try:
                matches = product_json_values_equal(result, probe.expected_json)
            except ValueError as exc:
                raise LocalStandardLifecycleError(
                    "persistent-service HTTP response or expectation is not finite JSON"
                ) from exc
            if not matches:
                raise LocalStandardLifecycleError(
                    "persistent-service HTTP JSON response differed; "
                    f"expected={product_json_identity(probe.expected_json).uri}; "
                    f"actual={product_json_identity(result).uri}"
                )
            result_identity = product_json_identity(result).uri
        if probe.expected_sse_events:
            assert text is not None
            events = _parse_sse_events(text)
            expected_events = tuple(dict(item) for item in probe.expected_sse_events)
            if events[: len(expected_events)] != expected_events:
                raise LocalStandardLifecycleError(
                    "persistent-service SSE events differed from the expected prefix"
                )
        observations.append(
            {
                "request_identity": canonical_identity(
                    {
                        "method": probe.method,
                        "path": probe.path,
                        "headers": dict(probe.headers),
                        "body_identity": (
                            None
                            if probe.body is None
                            else f"sha256:{hashlib.sha256(probe.body).hexdigest()}"
                        ),
                    }
                ).uri,
                "status": status,
                "headers_identity": canonical_identity(headers).uri,
                "body_identity": f"sha256:{hashlib.sha256(body).hexdigest()}",
                "result_identity": result_identity,
            }
        )
        return body

    def _resolve_browser_driver(self) -> object:
        """Return the injected driver, or lazily build the Playwright adapter.

        Importing the Playwright adapter here (not at module top) keeps
        ``standard_local`` importable without Playwright installed; a missing
        engine surfaces later as a typed ``BrowserAcceptanceError`` when the
        driver actually launches, so acceptance fails closed rather than skips.
        """

        if self.browser_driver is not None:
            return self.browser_driver
        from literate_ai.adapters.browser_acceptance import PlaywrightPageDriver

        return PlaywrightPageDriver()

    def _accept_browser_frontend(
        self,
        custody: LocalProjectPackageCustody,
        package_plan: PackagePlan,
        package_result: PackageResult,
        contract: object,
        root_integration_test_identity: ContentIdentity,
        packaged_execution_identity: ContentIdentity,
        package_entrypoint: PackageEntrypoint | None = None,
    ) -> ContentIdentity:
        """Launch a served frontend and drive it in a real browser (ADR-0028).

        The deployment unit is launched via the same ``--litai-serve`` path as a
        persistent service, but instead of text/HTTP probes a browser-tool-neutral
        driver opens the page at each declared viewport and reports what the
        browser observed; the pure decision in ``decide_browser_acceptance`` fails
        closed on any rejected observation. The evidence receipt binds viewport,
        interaction-contract identity, browser/tool identity, screenshots,
        captured console failures, and outcome.
        """

        from literate_ai.adapters.browser_acceptance import (
            BrowserAcceptanceError,
            decide_browser_acceptance,
        )
        from literate_ai.adapters.component_acceptance import (
            BrowserInteractionAcceptance,
        )

        if not isinstance(contract, BrowserInteractionAcceptance):
            raise LocalStandardLifecycleError(
                "browser-interaction contract is not typed"
            )
        driver = self._resolve_browser_driver()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        base_url = f"http://127.0.0.1:{port}"

        def expand(value: str) -> str:
            return value.replace("{port}", str(port)).replace("{base_url}", base_url)

        with self._packaged_service_command(
            custody,
            package_entrypoint,
            arguments=tuple(expand(value) for value in contract.arguments),
            environment={name: expand(value) for name, value in contract.environment},
        ) as scope:
            command = scope.argv
            child_environment = dict(scope.environment)
            viewport_evidence: list[dict[str, object]] = []
            started = time.monotonic()
            with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
                ownership = create_process_tree_ownership()
                try:
                    trace_subprocess(
                        command, cwd=custody.root, environment=child_environment
                    )
                    process = subprocess.Popen(
                        command,
                        cwd=custody.root,
                        env=child_environment,
                        stdin=subprocess.DEVNULL,
                        stdout=stdout,
                        stderr=stderr,
                        **ownership.popen_options,
                    )
                except OSError as exc:
                    ownership.release()
                    raise LocalStandardLifecycleError(
                        "browser-frontend acceptance process could not start"
                    ) from exc
                ownership.bind(process.pid)
                try:
                    readiness_deadline = started + contract.startup_timeout_seconds
                    while True:
                        self._check_service_process(
                            process,
                            stdout,
                            stderr,
                            contract,
                            started,
                            phase="readiness",
                        )
                        if self._frontend_is_ready(base_url + contract.readiness_path):
                            break
                        if time.monotonic() >= readiness_deadline:
                            raise LocalStandardLifecycleError(
                                "browser-frontend readiness probe did not pass before "
                                "its deadline"
                            )
                        time.sleep(0.05)
                    for viewport in contract.viewports:
                        self._check_service_process(
                            process,
                            stdout,
                            stderr,
                            contract,
                            started,
                            phase="browser",
                        )
                        try:
                            observation = driver.observe(base_url, viewport, contract)
                            decision = decide_browser_acceptance(
                                contract, viewport, observation
                            )
                        except BrowserAcceptanceError as exc:
                            raise LocalStandardLifecycleError(
                                f"{exc.code}: {exc.message}"
                            ) from exc
                        viewport_evidence.append(decision)
                finally:
                    self._stop_service_process(
                        process,
                        contract.shutdown_timeout_seconds,
                        child_environment,
                        ownership,
                    )
                    ownership.release()
                    self._check_service_output(stdout, stderr, contract)
        if _call_local_tree_identity(custody.root) != custody.tree_identity:
            raise LocalStandardLifecycleError(
                "browser-frontend acceptance mutated immutable package custody"
            )
        tool_identity = driver.tool_identity
        if not isinstance(tool_identity, ContentIdentity):
            raise LocalStandardLifecycleError(
                "browser driver has no typed tool identity"
            )
        return self._service_acceptance_identity(
            {
                "schema": "literate-ai/local-browser-interaction-acceptance@1",
                "package_plan_identity": package_plan.identity.uri,
                "package_result_identity": package_result.identity.uri,
                "root_integration_test_identity": root_integration_test_identity.uri,
                "packaged_execution_identity": packaged_execution_identity.uri,
                "contract_identity": contract.identity.uri,
                "browser_tool_identity": tool_identity.uri,
                "viewport_observations": viewport_evidence,
            },
            scope,
        )

    @staticmethod
    def _frontend_is_ready(readiness_url: str) -> bool:
        try:
            with open_service_request(readiness_url, timeout=2) as response:
                response.read(1024)
                return response.status < 400
        except urllib.error.HTTPError as error:
            error.close()
            return False
        except (OSError, urllib.error.URLError):
            return False

    def _accept_ipc_surface_conformance(
        self,
        custody: LocalProjectPackageCustody,
        package_plan: PackagePlan,
        package_result: PackageResult,
        contract: object,
        root_integration_test_identity: ContentIdentity,
        packaged_execution_identity: ContentIdentity,
        package_entrypoint: PackageEntrypoint | None = None,
    ) -> ContentIdentity:
        """Launch a served IPC surface, fetch its description, decide conformance.

        ADR-0029: an IPC surface is served by a ``persistent-service`` deployment
        unit launched via the same ``--litai-serve`` path as a plain service, but
        instead of asserting text/HTTP probes directly the verifier fetches the
        surface's served self-description and drives the declared request cases,
        then hands the observation to the protocol-neutral, engine-free decision in
        ``decide_ipc_surface_conformance``. That decision fails closed when the
        served description does not match the declared schema identity or a response
        did not validate against the declared schema. The evidence receipt binds the
        protocol tag, the declared-schema and served-description identities, the
        surface version + compatibility promise, and the per-case outcomes.
        """

        from literate_ai.adapters._grpc_oracle import GrpcReflectionProbe
        from literate_ai.adapters.component_acceptance import (
            IpcSurfaceConformanceAcceptance,
        )
        from literate_ai.adapters.ipc_surface_acceptance import (
            HttpIpcSurfaceProbe,
            IpcSurfaceAcceptanceError,
            IpcSurfaceProbe,
            decide_ipc_surface_conformance,
        )

        if not isinstance(contract, IpcSurfaceConformanceAcceptance):
            raise LocalStandardLifecycleError(
                "ipc-surface conformance contract is not typed"
            )
        probe = self.ipc_surface_probe
        if probe is None:
            if contract.protocol == "grpc" and isinstance(
                contract.description_probe, GrpcReflectionProbe
            ):
                from literate_ai.adapters.grpc_surface_acceptance import (
                    GrpcIpcSurfaceProbe,
                )

                try:
                    probe = GrpcIpcSurfaceProbe()
                except IpcSurfaceAcceptanceError as exc:
                    raise LocalStandardLifecycleError(
                        f"{exc.code}: {exc.message}"
                    ) from exc
            elif contract.protocol == "rest":
                probe = HttpIpcSurfaceProbe(fetch=self._http_get_body)
            else:
                raise LocalStandardLifecycleError(
                    "IPC conformance requires an explicit protocol probe "
                    "for this protocol"
                )
        protocol_readiness = (
            callable(getattr(probe, "is_ready", None))
            and getattr(type(probe), "is_ready", None) is not IpcSurfaceProbe.is_ready
        )
        if contract.protocol != "rest" and not protocol_readiness:
            raise LocalStandardLifecycleError(
                "non-REST IPC probe requires explicit protocol readiness"
            )
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        base_url = f"http://127.0.0.1:{port}"

        def expand(value: str) -> str:
            return value.replace("{port}", str(port)).replace("{base_url}", base_url)

        with self._packaged_service_command(
            custody,
            package_entrypoint,
            arguments=tuple(expand(value) for value in contract.arguments),
            environment={name: expand(value) for name, value in contract.environment},
        ) as scope:
            command = scope.argv
            child_environment = dict(scope.environment)
            started = time.monotonic()
            with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
                ownership = create_process_tree_ownership()
                try:
                    trace_subprocess(
                        command, cwd=custody.root, environment=child_environment
                    )
                    process = subprocess.Popen(
                        command,
                        cwd=custody.root,
                        env=child_environment,
                        stdin=subprocess.DEVNULL,
                        stdout=stdout,
                        stderr=stderr,
                        **ownership.popen_options,
                    )
                except OSError as exc:
                    ownership.release()
                    raise LocalStandardLifecycleError(
                        "ipc-surface acceptance process could not start"
                    ) from exc
                ownership.bind(process.pid)
                try:
                    readiness_timeout = min(
                        contract.startup_timeout_seconds,
                        contract.process_timeout_seconds,
                    )
                    readiness_deadline = started + readiness_timeout
                    while True:
                        self._check_service_process(
                            process,
                            stdout,
                            stderr,
                            contract,
                            started,
                            phase="readiness",
                        )
                        remaining = min(
                            readiness_timeout,
                            readiness_deadline - time.monotonic(),
                        )
                        if remaining <= 0:
                            raise LocalStandardLifecycleError(
                                "ipc-surface readiness exceeded its deadline"
                            )
                        try:
                            if protocol_readiness:
                                ready = probe.is_ready(
                                    base_url, contract, timeout_seconds=remaining
                                )
                            else:
                                ready = (
                                    self._http_get_body(
                                        base_url,
                                        replace(
                                            contract.description_probe,
                                            timeout_seconds=min(
                                                contract.description_probe.timeout_seconds,
                                                remaining,
                                            ),
                                        ),
                                    )
                                    is not None
                                )
                        except IpcSurfaceAcceptanceError as exc:
                            raise LocalStandardLifecycleError(
                                f"{exc.code}: {exc.message}"
                            ) from exc
                        if type(ready) is not bool:
                            raise LocalStandardLifecycleError(
                                "ipc-surface readiness must return a boolean"
                            )
                        if time.monotonic() >= readiness_deadline:
                            raise LocalStandardLifecycleError(
                                "ipc-surface readiness exceeded its deadline"
                            )
                        if ready:
                            break
                        time.sleep(
                            max(0.0, min(0.05, readiness_deadline - time.monotonic()))
                        )
                    self._check_service_process(
                        process,
                        stdout,
                        stderr,
                        contract,
                        started,
                        phase="ipc",
                    )
                    try:
                        remaining = contract.process_timeout_seconds - (
                            time.monotonic() - started
                        )
                        if remaining <= 0:
                            raise LocalStandardLifecycleError(
                                "persistent-service acceptance exceeded "
                                "its process deadline"
                            )
                        bounded_observe = getattr(probe, "observe_with_timeout", None)
                        if callable(bounded_observe):
                            observation = bounded_observe(
                                base_url, contract, timeout_seconds=remaining
                            )
                        else:
                            observation = probe.observe(base_url, contract)
                        self._check_service_process(
                            process,
                            stdout,
                            stderr,
                            contract,
                            started,
                            phase="ipc",
                        )
                        decision = decide_ipc_surface_conformance(contract, observation)
                    except IpcSurfaceAcceptanceError as exc:
                        raise LocalStandardLifecycleError(
                            f"{exc.code}: {exc.message}"
                        ) from exc
                finally:
                    self._stop_service_process(
                        process,
                        contract.shutdown_timeout_seconds,
                        child_environment,
                        ownership,
                    )
                    ownership.release()
                    self._check_service_output(stdout, stderr, contract)
        if _call_local_tree_identity(custody.root) != custody.tree_identity:
            raise LocalStandardLifecycleError(
                "ipc-surface acceptance mutated immutable package custody"
            )
        tool_identity = probe.tool_identity
        if not isinstance(tool_identity, ContentIdentity):
            raise LocalStandardLifecycleError(
                "ipc-surface probe has no typed tool identity"
            )
        native_observation = {}
        if isinstance(contract.description_probe, GrpcReflectionProbe):
            description_hex = observation.served_description_bytes.hex()
            native_observation = {
                "native_observation": {
                    "served_description_hex": description_hex,
                    "protocol_detail": observation.protocol_detail,
                }
            }
        return self._service_acceptance_identity(
            {
                **native_observation,
                "schema": "literate-ai/local-ipc-surface-conformance-acceptance@1",
                "package_plan_identity": package_plan.identity.uri,
                "package_result_identity": package_result.identity.uri,
                "root_integration_test_identity": root_integration_test_identity.uri,
                "packaged_execution_identity": packaged_execution_identity.uri,
                "contract_identity": contract.identity.uri,
                "ipc_surface_probe_identity": tool_identity.uri,
                "conformance": decision,
            },
            scope,
        )

    @classmethod
    def _http_get_body(cls, base_url: str, probe: object) -> bytes | None:
        """Return bytes only after the declared HTTP expectations pass.

        An unavailable connection remains a readiness observation. A served
        response that violates the verifier's contract fails closed through the
        same bounded checks used by persistent-service acceptance.
        """
        try:
            return cls._observe_service_request(probe, base_url, [])
        except (OSError, urllib.error.URLError):
            return None
