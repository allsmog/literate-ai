"""Explicit retained-Cargo verification and package provisioning."""

import json
import os
import re
from contextlib import nullcontext
from pathlib import Path

from literate_ai.adapters.authored_retained_cargo import (
    AuthoredRetainedCargoCurrentInputs,
    admit_authored_retained_cargo_consumer,
    authored_retained_cargo_wrapper_context,
    materialize_authored_retained_cargo_archive,
    read_authored_retained_cargo_execution_inputs,
    read_authored_retained_cargo_files,
    read_authored_retained_cargo_retirement_authority,
    read_authored_retained_cargo_review,
    reserve_authored_retained_cargo_scratch,
    verify_authored_retained_cargo_archive,
)
from literate_ai.adapters.builders.cargo import discover_cargo_toolchain
from literate_ai.adapters.builders.make import discover_make_toolchain
from literate_ai.adapters.builders.rust import discover_rust_toolchain
from literate_ai.adapters.directory_artifacts import read_directory_export
from literate_ai.adapters.evidence_storage import HttpsEvidenceStore
from literate_ai.adapters.lifecycle.standard_local import LocalComponentToolBinding
from literate_ai.adapters.lifecycle_lock import project_lifecycle_lock
from literate_ai.adapters.retained_cargo_admission import (
    admit_retained_cargo_consumer,
    read_retained_cargo_retirement_authority,
)
from literate_ai.adapters.retained_cargo_admission_v2 import (
    admit_retained_cargo_consumer_v2,
    read_retained_cargo_retirement_authority_v2,
)
from literate_ai.adapters.retained_cargo_current import (
    compose_retained_cargo_current_inputs,
    read_retained_cargo_importer_authority,
)
from literate_ai.adapters.retained_cargo_current_v2 import (
    compose_retained_cargo_current_inputs_v2,
)
from literate_ai.adapters.retained_cargo_execution_inputs import (
    read_retained_cargo_execution_inputs,
)
from literate_ai.adapters.retained_cargo_execution_inputs_v2 import (
    read_retained_cargo_execution_inputs_v2,
)
from literate_ai.adapters.retained_cargo_files import (
    _unique_object,
    read_retained_cargo_files,
)
from literate_ai.adapters.retained_cargo_files_v2 import read_retained_cargo_files_v2
from literate_ai.adapters.retained_cargo_import import verify_retained_cargo_archive
from literate_ai.adapters.retained_cargo_import_v2 import (
    verify_retained_cargo_archive_v2,
)
from literate_ai.adapters.retained_cargo_materialization import (
    materialize_retained_cargo_archive,
)
from literate_ai.adapters.retained_cargo_materialization_v2 import (
    materialize_retained_cargo_archive_v2,
)
from literate_ai.adapters.retained_cargo_review_v2 import read_retained_cargo_review_v2
from literate_ai.adapters.retained_cargo_scratch_v2 import (
    reserve_retained_cargo_scratch_v2,
)
from literate_ai.adapters.retained_cargo_test_authority import (
    read_retained_cargo_test_authority,
)
from literate_ai.adapters.retained_cargo_wrapper_v2 import (
    retained_cargo_wrapper_context_v2,
)
from literate_ai.adapters.retained_package_tree import RetainedPackageTree
from literate_ai.adapters.retained_provider_authority import (
    read_retained_provider_authority,
)
from literate_ai.adapters.retained_provider_native import read_retained_provider_native
from literate_ai.application.generation_preparation import GenerationPreparationRequest
from literate_ai.contracts.blobs import BlobRef
from literate_ai.contracts.identity import ContentIdentity
from literate_ai.contracts.paths import canonical_relative_posix_path
from literate_ai.projects import PinnedInputClosure, discover_project
from literate_ai.security.evidence.storage import EvidenceReadLimits

from .errors import CliFailure

_FILE_LIMIT = 16 * 1024 * 1024
_ARCHIVE_LIMIT = 64 * 1024 * 1024
_RECORD_LIMIT = 10000
_V1_BINDING_SCHEMA = "literate-ai/retained-library-binding@1"
_V2_BINDING_SCHEMA = "literate-ai/retained-cargo-binding@2"
_AUTHORED_BINDING_SCHEMA = "literate-ai/authored-retained-cargo-binding@1"
_V2_EXCLUSION_AUTHORITY_SCHEMA = "literate-ai/retained-cargo-exclusion-authority@2"


def _reviewed_json(identity, size):
    selected = ContentIdentity.parse_uri(identity)
    if type(size) is not int or not 0 < size <= _FILE_LIMIT:
        raise ValueError("retained.cargo.review-size-invalid")
    return BlobRef(selected.digest, size, media_type="application/json")


def _binding_schema(root: Path, binding_path: str, reference: BlobRef) -> str:
    canonical_relative_posix_path(binding_path, label="retained Cargo binding")
    if len(binding_path) > 128:
        raise ValueError("retained.cargo.binding-path-too-long")
    inputs = PinnedInputClosure(
        maximum_files=1,
        maximum_file_bytes=_FILE_LIMIT,
        maximum_total_bytes=_FILE_LIMIT,
    )
    content = inputs.pin(
        root / binding_path,
        boundary=root,
        label=binding_path,
        expected_identity=reference.identity,
    )
    if len(content) != reference.size:
        raise ValueError("retained.cargo.binding-size-mismatch")
    document = json.loads(content, object_pairs_hook=_unique_object)
    schema = document.get("schema") if isinstance(document, dict) else None
    if schema not in {
        _V1_BINDING_SCHEMA,
        _V2_BINDING_SCHEMA,
        _AUTHORED_BINDING_SCHEMA,
    }:
        raise ValueError("retained.cargo.binding-schema-unsupported")
    return schema


def _parse_registry_sources(entries):
    sources = {}
    for entry in entries or ():
        if not isinstance(entry, str) or "=" not in entry:
            raise ValueError("retained.cargo.registry-source-invalid")
        name, url = entry.split("=", 1)
        if not name or not url or name in sources:
            raise ValueError("retained.cargo.registry-source-invalid")
        sources[name] = url
    return sources


def _read_exclusion_permission_reader(
    root: Path,
    *,
    reviewed,
    path: str,
    reference: BlobRef,
):
    canonical_relative_posix_path(
        path, label="retained Cargo exclusion permission authority"
    )
    if len(path) > 128:
        raise ValueError("retained.cargo.exclusion-authority-path-too-long")
    inputs = PinnedInputClosure(
        maximum_files=1,
        maximum_file_bytes=_FILE_LIMIT,
        maximum_total_bytes=_FILE_LIMIT,
    )
    content = inputs.pin(
        root / path,
        boundary=root,
        label=path,
        expected_identity=reference.identity,
    )
    if len(content) != reference.size:
        raise ValueError("retained.cargo.exclusion-authority-size-mismatch")
    document = json.loads(content, object_pairs_hook=_unique_object)
    if (
        not isinstance(document, dict)
        or set(document)
        != {
            "schema",
            "importer_project_id",
            "binding_identity",
            "gate_policy_identity",
            "permissions",
        }
        or document["schema"] != _V2_EXCLUSION_AUTHORITY_SCHEMA
        or document["importer_project_id"] != reviewed.project.definition.project_id
        or document["binding_identity"] != reviewed.binding.identity.uri
        or document["gate_policy_identity"] != reviewed.policy.identity.uri
        or not isinstance(document["permissions"], list)
        or not document["permissions"]
    ):
        raise ValueError("retained.cargo.exclusion-authority-invalid")
    authorized = set()
    for item in document["permissions"]:
        if (
            not isinstance(item, dict)
            or set(item) != {"permission_identity", "reason"}
            or not isinstance(item["permission_identity"], str)
            or not isinstance(item["reason"], str)
            or not item["reason"].strip()
        ):
            raise ValueError("retained.cargo.exclusion-authority-entry-invalid")
        identity = ContentIdentity.parse_uri(item["permission_identity"])
        if identity in authorized:
            raise ValueError("retained.cargo.exclusion-authority-duplicate")
        authorized.add(identity)

    def read_permission(identity: ContentIdentity) -> ContentIdentity:
        inputs.require_unchanged()
        reviewed.require_unchanged()
        if identity not in authorized:
            raise ValueError("retained.cargo.exclusion-permission-not-authorized")
        return identity

    return read_permission


def _discover_gate_tools(commands, environment):
    cargo = LocalComponentToolBinding.from_observed_toolchain(
        discover_cargo_toolchain(environment)
    )
    rustc = LocalComponentToolBinding.from_observed_toolchain(
        discover_rust_toolchain(environment)
    )
    gate_tools = {}
    for command in commands:
        name = command.argv[0]
        if name == "cargo":
            tool = cargo
        elif name in {"make", "gmake"}:
            tool = LocalComponentToolBinding.from_observed_toolchain(
                discover_make_toolchain(environment, pinned_command=name)
            )
        else:
            raise ValueError("retained.cargo.gate-tool-unsupported")
        gate_tools[name] = tool
    return cargo, rustc, gate_tools


def retained_cargo_from_args(args):
    """Check, provision, or explicitly admit an exact retained Cargo consumer.

    Review identities and provider selection are explicit operator inputs.
    Archive delivery uses only the explicit local file or HTTPS CAS endpoint.
    Native tool measurement may invoke installed tools, but never generated code.
    """
    try:
        return _run(args)
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        # Candidate paths/content and transport details must not enter diagnostics.
        raise CliFailure(
            "retained.cargo.refused",
            "Retained Cargo inputs failed current-authority, byte-custody, or "
            "package validation; no importer admission was issued.",
        ) from exc


def _run(args):
    if args.retained_cargo_command not in {"check", "materialize", "admit"}:
        raise ValueError("retained.cargo.operation-invalid")
    if args.retained_cargo_command == "admit" and (
        not args.allow_host_execution or not args.acknowledge_source_retirement
    ):
        raise ValueError("retained.cargo.admission-authorization-required")
    if bool(args.archive) == bool(args.archive_https):
        raise ValueError("retained.cargo.archive-selection-invalid")
    if args.offline and args.archive_https:
        raise ValueError("retained.cargo.offline")
    transport = None
    token = None
    if args.archive_token_env is not None:
        if not args.archive_https or not re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_]*", args.archive_token_env
        ):
            raise ValueError("retained.cargo.credentials-selection-invalid")
        token = os.environ.get(args.archive_token_env)
        if not token:
            raise ValueError("retained.cargo.credentials-required")
    if args.archive_https:
        transport = HttpsEvidenceStore(
            args.archive_https,
            bearer_token=token,
            limits=EvidenceReadLimits(_ARCHIVE_LIMIT, _ARCHIVE_LIMIT, 1),
        )
    binding_reference = _reviewed_json(args.reviewed_binding, args.binding_size)
    gate_reference = _reviewed_json(args.reviewed_gates, args.gate_size)
    root = Path(args.project).absolute()
    provider_root = Path(args.provider_project).absolute()
    archive_path = Path(args.archive).absolute() if args.archive else None
    archive_inputs = PinnedInputClosure(
        maximum_files=1,
        maximum_file_bytes=_ARCHIVE_LIMIT,
        maximum_total_bytes=_ARCHIVE_LIMIT,
    )
    limits = dict(
        max_plan_bytes=_FILE_LIMIT,
        max_archive_bytes=_ARCHIVE_LIMIT,
        max_records=_RECORD_LIMIT,
        max_package_bytes=_ARCHIVE_LIMIT,
    )
    schema = _binding_schema(root, args.binding, binding_reference)
    if schema == _AUTHORED_BINDING_SCHEMA:
        return _run_authored(
            args,
            root=root,
            provider_root=provider_root,
            archive_path=archive_path,
            archive_inputs=archive_inputs,
            transport=transport,
            binding_reference=binding_reference,
            gate_reference=gate_reference,
            limits=limits,
        )
    if schema == _V2_BINDING_SCHEMA:
        return _run_v2(
            args,
            root=root,
            provider_root=provider_root,
            archive_path=archive_path,
            archive_inputs=archive_inputs,
            transport=transport,
            binding_reference=binding_reference,
            gate_reference=gate_reference,
            limits=limits,
        )
    return _run_v1(
        args,
        root=root,
        provider_root=provider_root,
        archive_path=archive_path,
        archive_inputs=archive_inputs,
        transport=transport,
        binding_reference=binding_reference,
        gate_reference=gate_reference,
        limits=limits,
    )


def _archive_reader(args, *, archive_path, archive_inputs, transport):
    def archive(store, reference, maximum):
        if store != args.store_id or not 0 < reference.size <= maximum:
            raise ValueError("retained.cargo.archive-selection-invalid")
        if transport is not None:
            # The transport verifies exact bytes; qualification and package
            # admission still belong to the caller's archive verifier.
            return transport.get_bytes(reference)
        assert archive_path is not None
        content = archive_inputs.pin(
            archive_path,
            boundary=archive_path.parent,
            label="retained qualification archive",
            expected_identity=reference.identity,
        )
        if len(content) != reference.size:
            raise ValueError("retained.cargo.archive-size-mismatch")
        return content

    return archive


def _run_v1(
    args,
    *,
    root,
    provider_root,
    archive_path,
    archive_inputs,
    transport,
    binding_reference,
    gate_reference,
    limits,
):
    if getattr(args, "provider_flavor", ()):
        raise ValueError("retained.cargo.v1-unexpected-provider-flavor")
    if args.retained_cargo_command != "admit" and any(
        getattr(args, name, None) is not None
        for name in ("tests", "reviewed_tests", "tests_size")
    ):
        raise ValueError("retained.cargo.v1-unexpected-tests-option")
    if args.retained_cargo_command == "admit" and (
        getattr(args, "registry_source", None)
        or any(
            getattr(args, name, None) is not None
            for name in (
                "exclusion_permissions",
                "reviewed_exclusion_permissions",
                "exclusion_permissions_size",
            )
        )
    ):
        raise ValueError("retained.cargo.v1-unexpected-v2-option")
    context = (
        project_lifecycle_lock(
            root, operation="retained-cargo." + args.retained_cargo_command
        )
        if args.retained_cargo_command != "check"
        else nullcontext()
    )
    with context:
        # Check the reviewed importer files before measuring the provider's tools.
        files = read_retained_cargo_files(
            root,
            binding_path=args.binding,
            reviewed_binding=binding_reference,
            plan_path=args.plan,
            manifest_state="after",
            package_state="provision",
        )
        reviewed_identity = ContentIdentity.parse_uri(args.reviewed_binding)
        if files.binding.identity != reviewed_identity:
            raise ValueError("retained.cargo.canonical-binding-required")
        importer = read_retained_cargo_importer_authority(
            root,
            reviewed_binding_identity=reviewed_identity,
            configured_store_id=args.store_id,
            gate_plan_path=args.gates,
            reviewed_gate_plan=gate_reference,
        )
        provider = read_retained_provider_authority(
            provider_root,
            GenerationPreparationRequest(
                provider_root / args.provider_component, args.target
            ),
            provider_id=args.provider_id,
            profile_path=args.provider_profile,
            pipeline_model=args.model,
        )
        native = read_retained_provider_native(provider)

        def current():
            archive_inputs.require_unchanged()
            return compose_retained_cargo_current_inputs(importer, native)

        archive = _archive_reader(
            args,
            archive_path=archive_path,
            archive_inputs=archive_inputs,
            transport=transport,
        )

        if args.retained_cargo_command in {"materialize", "admit"}:
            materialized = materialize_retained_cargo_archive(
                files, read_current=current, read_archive=archive, **limits
            )
            materialized.require_unchanged()
            package_count = len(materialized.packages)
            missing = 0
        else:
            _, capture = verify_retained_cargo_archive(
                files.binding,
                files.plan_content,
                read_current=current,
                read_archive=archive,
                **limits,
            )
            destinations = dict(files.binding.destinations)
            blobs = dict(capture.blobs)
            trees = []
            missing = 0
            remaining_bytes, remaining_entries = _ARCHIVE_LIMIT, _RECORD_LIMIT
            for manifest in capture.exports.graph.manifests:
                for export in manifest.exports:
                    destination = root / destinations[export.identity]
                    if destinations[export.identity] in files.absent_paths:
                        missing += 1
                        continue
                    content = read_directory_export(
                        blobs[export.blob],
                        export.blob,
                        max_bytes=remaining_bytes,
                        max_entries=remaining_entries,
                    )
                    remaining_bytes -= export.blob.size
                    remaining_entries -= len(content)
                    trees.append(RetainedPackageTree.capture(destination, content))
            files.require_unchanged()
            for tree in trees:
                tree.require_unchanged()
            package_count = len(trees)
        importer.require_unchanged()
        native.require_unchanged()
        archive_inputs.require_unchanged()
        if args.retained_cargo_command in {"materialize", "admit"}:
            materialized.require_unchanged()
        else:
            files.require_unchanged()
            for tree in trees:
                tree.require_unchanged()
        result = {
            "schema": "literate-ai/retained-cargo-provisioning@1",
            "operation": args.retained_cargo_command,
            "binding_identity": files.binding.identity.uri,
            "plan_identity": files.plan.identity.uri,
            "qualification_identity": files.binding.qualification_identity.uri,
            "verified_present_packages": package_count,
            "missing_packages": missing,
            "consumer_gates_executed": False,
            "importer_admission": False,
            "source_retirement": False,
        }
        if args.retained_cargo_command == "admit":
            test_reference = _reviewed_json(args.reviewed_tests, args.tests_size)
            retirement_reference = _reviewed_json(
                args.reviewed_retirement, args.retirement_size
            )
            test_authority = read_retained_cargo_test_authority(
                materialized,
                importer,
                inventory_path=args.tests,
                reviewed_inventory=test_reference,
            )
            retirement_authority = read_retained_cargo_retirement_authority(
                materialized,
                retirement_path=args.retirement,
                reviewed_retirement=retirement_reference,
            )
            environment = dict(os.environ)
            cargo, rustc, gate_tools = _discover_gate_tools(
                importer.gates.commands, environment
            )
            consumer_inputs = read_retained_cargo_execution_inputs(
                materialized,
                environment=environment,
                gate_policy=importer.gates,
            )
            receipt = admit_retained_cargo_consumer(
                materialized,
                importer,
                retirement_authority=retirement_authority,
                test_authority=test_authority,
                cargo=cargo,
                rustc=rustc,
                gate_tools=gate_tools,
                environment=environment,
                consumer_inputs=consumer_inputs,
                allow_host_execution=args.allow_host_execution,
                acknowledge_source_retirement=args.acknowledge_source_retirement,
                offline=args.offline,
                timeout_seconds=args.timeout_seconds,
            )
            result.update(
                consumer_gates_executed=True,
                importer_admission=True,
                source_retirement=True,
                admission_receipt=receipt.to_dict(),
                admission_identity=receipt.identity.uri,
            )
        return result


def _run_v2(
    args,
    *,
    root,
    provider_root,
    archive_path,
    archive_inputs,
    transport,
    binding_reference,
    gate_reference,
    limits,
):
    if getattr(args, "provider_flavor", ()):
        raise ValueError("retained.cargo.v2-unexpected-provider-flavor")
    tests_path = getattr(args, "tests", None)
    if not isinstance(tests_path, str) or not tests_path:
        raise ValueError("retained.cargo.v2-tests-required")
    reviewed_tests = getattr(args, "reviewed_tests", None)
    tests_size = getattr(args, "tests_size", None)
    if (reviewed_tests is None) != (tests_size is None):
        raise ValueError("retained.cargo.v2-tests-review-incomplete")
    test_reference = (
        _reviewed_json(reviewed_tests, tests_size)
        if reviewed_tests is not None
        else None
    )
    registry_sources = _parse_registry_sources(getattr(args, "registry_source", ()))
    exclusion_fields = (
        getattr(args, "exclusion_permissions", None),
        getattr(args, "reviewed_exclusion_permissions", None),
        getattr(args, "exclusion_permissions_size", None),
    )
    if any(value is not None for value in exclusion_fields) and not all(
        value is not None for value in exclusion_fields
    ):
        raise ValueError("retained.cargo.v2-exclusion-authority-incomplete")
    exclusion_reference = (
        _reviewed_json(exclusion_fields[1], exclusion_fields[2])
        if exclusion_fields[0] is not None
        else None
    )

    reviewed = read_retained_cargo_review_v2(
        root,
        binding_path=args.binding,
        reviewed_binding=binding_reference,
        plan_path=args.plan,
        gate_policy_path=args.gates,
        test_inventory_path=tests_path,
        maximum_file_bytes=_FILE_LIMIT,
        maximum_total_bytes=_ARCHIVE_LIMIT,
    )
    reviewed_identity = ContentIdentity.parse_uri(args.reviewed_binding)
    if reviewed.binding.identity != reviewed_identity:
        raise ValueError("retained.cargo.v2-canonical-binding-required")
    if (
        reviewed.binding.gate_policy != gate_reference
        or reviewed.policy.identity.uri != gate_reference.identity
    ):
        raise ValueError("retained.cargo.v2-gate-review-mismatch")
    if test_reference is not None and (
        reviewed.binding.test_inventory != test_reference
        or reviewed.inventory.identity.uri != test_reference.identity
    ):
        raise ValueError("retained.cargo.v2-tests-review-mismatch")

    provider = read_retained_provider_authority(
        provider_root,
        GenerationPreparationRequest(
            provider_root / args.provider_component, args.target
        ),
        provider_id=args.provider_id,
        profile_path=args.provider_profile,
        pipeline_model=args.model,
    )
    native = read_retained_provider_native(provider)

    def current():
        archive_inputs.require_unchanged()
        return compose_retained_cargo_current_inputs_v2(
            reviewed,
            native,
            reviewed_binding_identity=reviewed_identity,
            configured_store_id=args.store_id,
        )

    archive = _archive_reader(
        args,
        archive_path=archive_path,
        archive_inputs=archive_inputs,
        transport=transport,
    )

    if args.retained_cargo_command == "check":
        files = read_retained_cargo_files_v2(
            reviewed,
            manifest_state="after",
            package_state="provision",
        )
        plan, capture = verify_retained_cargo_archive_v2(
            read_current=current,
            read_archive=archive,
            **limits,
        )
        if plan != reviewed.plan:
            raise ValueError("retained.cargo.v2-plan-changed")
        destinations = dict(reviewed.binding.common.destinations)
        blobs = dict(capture.blobs)
        trees = []
        missing = 0
        remaining_bytes, remaining_entries = _ARCHIVE_LIMIT, _RECORD_LIMIT
        for manifest in capture.exports.graph.manifests:
            for export in manifest.exports:
                destination = root / destinations[export.identity]
                if destinations[export.identity] in files.absent_paths:
                    missing += 1
                    continue
                content = read_directory_export(
                    blobs[export.blob],
                    export.blob,
                    max_bytes=remaining_bytes,
                    max_entries=remaining_entries,
                )
                remaining_bytes -= export.blob.size
                remaining_entries -= len(content)
                trees.append(RetainedPackageTree.capture(destination, content))
        files.require_unchanged()
        for tree in trees:
            tree.require_unchanged()
        native.require_unchanged()
        archive_inputs.require_unchanged()
        return {
            "schema": "literate-ai/retained-cargo-provisioning@2",
            "operation": "check",
            "binding_identity": reviewed.binding.identity.uri,
            "plan_identity": reviewed.plan.identity.uri,
            "gate_policy_identity": reviewed.policy.identity.uri,
            "test_inventory_identity": reviewed.inventory.identity.uri,
            "qualification_identity": (
                reviewed.binding.common.qualification_identity.uri
            ),
            "verified_present_packages": len(trees),
            "missing_packages": missing,
            "consumer_gates_executed": False,
            "importer_admission": False,
            "source_retirement": False,
        }

    with retained_cargo_wrapper_context_v2(reviewed) as wrapper:
        with reserve_retained_cargo_scratch_v2(wrapper) as scratch:
            files = read_retained_cargo_files_v2(
                reviewed,
                manifest_state="after",
                package_state="absent",
            )
            materialized = materialize_retained_cargo_archive_v2(
                files,
                scratch=scratch,
                read_current=current,
                read_archive=archive,
                **limits,
            )
            materialized.require_unchanged()
            native.require_unchanged()
            archive_inputs.require_unchanged()
            result = {
                "schema": "literate-ai/retained-cargo-provisioning@2",
                "operation": args.retained_cargo_command,
                "binding_identity": reviewed.binding.identity.uri,
                "plan_identity": reviewed.plan.identity.uri,
                "gate_policy_identity": reviewed.policy.identity.uri,
                "test_inventory_identity": reviewed.inventory.identity.uri,
                "qualification_identity": (
                    reviewed.binding.common.qualification_identity.uri
                ),
                "verified_present_packages": len(materialized.packages),
                "missing_packages": 0,
                "consumer_gates_executed": False,
                "importer_admission": False,
                "source_retirement": False,
            }
            if args.retained_cargo_command == "admit":
                retirement_reference = _reviewed_json(
                    args.reviewed_retirement, args.retirement_size
                )
                retirement_authority = read_retained_cargo_retirement_authority_v2(
                    materialized,
                    retirement_path=args.retirement,
                    reviewed_retirement=retirement_reference,
                )
                read_exclusion_permission = (
                    _read_exclusion_permission_reader(
                        root,
                        reviewed=reviewed,
                        path=exclusion_fields[0],
                        reference=exclusion_reference,
                    )
                    if exclusion_fields[0] is not None
                    else None
                )
                environment = dict(os.environ)
                cargo, rustc, gate_tools = _discover_gate_tools(
                    reviewed.policy.commands, environment
                )
                consumer_inputs = read_retained_cargo_execution_inputs_v2(
                    materialized,
                    environment=environment,
                )
                receipt = admit_retained_cargo_consumer_v2(
                    materialized,
                    retirement_authority=retirement_authority,
                    acknowledge_source_retirement=args.acknowledge_source_retirement,
                    consumer_inputs=consumer_inputs,
                    cargo=cargo,
                    rustc=rustc,
                    gate_tools=gate_tools,
                    environment=environment,
                    allow_host_execution=args.allow_host_execution,
                    read_exclusion_permission=read_exclusion_permission,
                    registry_sources=registry_sources or None,
                    offline=args.offline,
                    timeout_seconds=args.timeout_seconds,
                )
                result.update(
                    consumer_gates_executed=True,
                    importer_admission=True,
                    source_retirement=True,
                    admission_receipt=receipt.to_dict(),
                    admission_identity=receipt.identity.uri,
                )
            return result


def _run_authored(
    args,
    *,
    root,
    provider_root,
    archive_path,
    archive_inputs,
    transport,
    binding_reference,
    gate_reference,
    limits,
):
    tests_path = getattr(args, "tests", None)
    if not isinstance(tests_path, str) or not tests_path:
        raise ValueError("retained.cargo.authored-tests-required")
    reviewed_tests = getattr(args, "reviewed_tests", None)
    tests_size = getattr(args, "tests_size", None)
    if (reviewed_tests is None) != (tests_size is None):
        raise ValueError("retained.cargo.authored-tests-review-incomplete")
    test_reference = (
        _reviewed_json(reviewed_tests, tests_size)
        if reviewed_tests is not None
        else None
    )
    registry_sources = _parse_registry_sources(getattr(args, "registry_source", ()))
    exclusion_fields = (
        getattr(args, "exclusion_permissions", None),
        getattr(args, "reviewed_exclusion_permissions", None),
        getattr(args, "exclusion_permissions_size", None),
    )
    if any(value is not None for value in exclusion_fields) and not all(
        value is not None for value in exclusion_fields
    ):
        raise ValueError("retained.cargo.authored-exclusion-authority-incomplete")
    exclusion_reference = (
        _reviewed_json(exclusion_fields[1], exclusion_fields[2])
        if exclusion_fields[0] is not None
        else None
    )

    reviewed = read_authored_retained_cargo_review(
        root,
        binding_path=args.binding,
        reviewed_binding=binding_reference,
        plan_path=args.plan,
        gate_policy_path=args.gates,
        test_inventory_path=tests_path,
        maximum_file_bytes=_FILE_LIMIT,
        maximum_total_bytes=_ARCHIVE_LIMIT,
    )
    reviewed_identity = ContentIdentity.parse_uri(args.reviewed_binding)
    if reviewed.binding.identity != reviewed_identity:
        raise ValueError("retained.cargo.authored-canonical-binding-required")
    if (
        reviewed.binding.gate_policy != gate_reference
        or reviewed.policy.identity.uri != gate_reference.identity
    ):
        raise ValueError("retained.cargo.authored-gate-review-mismatch")
    if test_reference is not None and (
        reviewed.binding.test_inventory != test_reference
        or reviewed.inventory.identity.uri != test_reference.identity
    ):
        raise ValueError("retained.cargo.authored-tests-review-mismatch")

    provider_project = discover_project(provider_root)
    if provider_project is None or provider_project.root != provider_root.resolve():
        raise ValueError("retained.cargo.authored-provider-project-required")
    provider_selection = GenerationPreparationRequest(
        component_root=provider_root / args.provider_component,
        target_name=args.target,
        flavor_selectors=tuple(getattr(args, "provider_flavor", ())),
        flavor_roots=provider_project.roots("flavor"),
    )

    def current():
        archive_inputs.require_unchanged()
        return AuthoredRetainedCargoCurrentInputs(
            reviewed=reviewed,
            reviewed_binding_identity=reviewed_identity,
            configured_store_id=args.store_id,
            provider_root=provider_root,
            provider_selection=provider_selection,
            provider_id=args.provider_id,
            provider_profile=args.provider_profile,
            pipeline_model=args.model,
        )

    archive = _archive_reader(
        args,
        archive_path=archive_path,
        archive_inputs=archive_inputs,
        transport=transport,
    )
    reference = reviewed.binding.provider_reference

    if args.retained_cargo_command == "check":
        files = read_authored_retained_cargo_files(
            reviewed,
            manifest_state="after",
            package_state="provision",
        )
        plan, capture = verify_authored_retained_cargo_archive(
            read_current=current,
            read_archive=archive,
            **limits,
        )
        if plan != reviewed.plan:
            raise ValueError("retained.cargo.authored-plan-changed")
        destinations = dict(reviewed.binding.destinations)
        blobs = dict(capture.blobs)
        trees = []
        missing = 0
        remaining_bytes, remaining_entries = _ARCHIVE_LIMIT, _RECORD_LIMIT
        for manifest in capture.exports.graph.manifests:
            for export in manifest.exports:
                destination = root / destinations[export.identity]
                if destinations[export.identity] in files.absent_paths:
                    missing += 1
                    continue
                content = read_directory_export(
                    blobs[export.blob],
                    export.blob,
                    max_bytes=remaining_bytes,
                    max_entries=remaining_entries,
                )
                remaining_bytes -= export.blob.size
                remaining_entries -= len(content)
                trees.append(RetainedPackageTree.capture(destination, content))
        files.require_unchanged()
        for tree in trees:
            tree.require_unchanged()
        capture.receiving.require_unchanged()
        archive_inputs.require_unchanged()
        return {
            "schema": "literate-ai/authored-retained-cargo-provisioning@1",
            "origin": "authored",
            "operation": "check",
            "binding_identity": reviewed.binding.identity.uri,
            "provider_reference_identity": reference.identity.uri,
            "plan_identity": reviewed.plan.identity.uri,
            "gate_policy_identity": reviewed.policy.identity.uri,
            "test_inventory_identity": reviewed.inventory.identity.uri,
            "qualification_identity": reference.qualification_identity.uri,
            "products_identity": reference.products_identity.uri,
            "selected_run_identity": reviewed.binding.selected_run_identity.uri,
            "verified_present_packages": len(trees),
            "missing_packages": missing,
            "consumer_gates_executed": False,
            "importer_admission": False,
            "source_retirement": False,
        }

    with authored_retained_cargo_wrapper_context(reviewed) as wrapper:
        with reserve_authored_retained_cargo_scratch(wrapper) as scratch:
            files = read_authored_retained_cargo_files(
                reviewed,
                manifest_state="after",
                package_state="absent",
            )
            materialized = materialize_authored_retained_cargo_archive(
                files,
                scratch=scratch,
                read_current=current,
                read_archive=archive,
                **limits,
            )
            materialized.require_unchanged()
            archive_inputs.require_unchanged()
            result = {
                "schema": "literate-ai/authored-retained-cargo-provisioning@1",
                "origin": "authored",
                "operation": args.retained_cargo_command,
                "binding_identity": reviewed.binding.identity.uri,
                "provider_reference_identity": reference.identity.uri,
                "plan_identity": reviewed.plan.identity.uri,
                "gate_policy_identity": reviewed.policy.identity.uri,
                "test_inventory_identity": reviewed.inventory.identity.uri,
                "qualification_identity": reference.qualification_identity.uri,
                "products_identity": reference.products_identity.uri,
                "selected_run_identity": reviewed.binding.selected_run_identity.uri,
                "verified_present_packages": len(materialized.packages),
                "missing_packages": 0,
                "consumer_gates_executed": False,
                "importer_admission": False,
                "source_retirement": False,
            }
            if args.retained_cargo_command == "admit":
                retirement_reference = _reviewed_json(
                    args.reviewed_retirement, args.retirement_size
                )
                retirement_authority = (
                    read_authored_retained_cargo_retirement_authority(
                        materialized,
                        retirement_path=args.retirement,
                        reviewed_retirement=retirement_reference,
                    )
                )
                read_exclusion_permission = (
                    _read_exclusion_permission_reader(
                        root,
                        reviewed=reviewed,
                        path=exclusion_fields[0],
                        reference=exclusion_reference,
                    )
                    if exclusion_fields[0] is not None
                    else None
                )
                environment = dict(os.environ)
                cargo, rustc, gate_tools = _discover_gate_tools(
                    reviewed.policy.commands, environment
                )
                consumer_inputs = read_authored_retained_cargo_execution_inputs(
                    materialized,
                    environment=environment,
                )
                receipt = admit_authored_retained_cargo_consumer(
                    materialized,
                    retirement_authority=retirement_authority,
                    acknowledge_source_retirement=args.acknowledge_source_retirement,
                    consumer_inputs=consumer_inputs,
                    cargo=cargo,
                    rustc=rustc,
                    gate_tools=gate_tools,
                    environment=environment,
                    allow_host_execution=args.allow_host_execution,
                    read_exclusion_permission=read_exclusion_permission,
                    registry_sources=registry_sources or None,
                    offline=args.offline,
                    timeout_seconds=args.timeout_seconds,
                )
                result.update(
                    consumer_gates_executed=True,
                    importer_admission=True,
                    source_retirement=True,
                    admission_receipt=receipt.to_dict(),
                    admission_identity=receipt.identity.uri,
                )
            return result
