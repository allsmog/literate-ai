"""Windows PE API-set v6 schema binary parsing and CycloneDX component projection."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from literate_ai.contracts import canonical_identity

from .observation_common import (
    _MAX_OBSERVED_FILES,
    _file_digest,
    _stable_file_bytes,
)
from .types import DependencyObservationError


@dataclass(frozen=True, slots=True)
class _WindowsApiSetResolution:
    schema_contract: str
    host: str


@dataclass(frozen=True, slots=True)
class _WindowsApiSetSchema:
    path: str
    digest: str
    namespace_version: int
    contracts: tuple[tuple[str, tuple[tuple[str, str], ...]], ...]
    lookup_prefixes: tuple[tuple[str, str], ...]
    mapping_identity: str

    def resolve(self, contract: str, *, importer: str) -> _WindowsApiSetResolution:
        normalized = contract.casefold()
        inventory = dict(self.contracts)
        schema_contract = normalized if normalized in inventory else None
        if schema_contract is None:
            lookup_name = normalized.removesuffix(".dll")
            matches = [
                candidate
                for candidate, prefix in self.lookup_prefixes
                if lookup_name == prefix or lookup_name.startswith(f"{prefix}-")
            ]
            if matches:
                longest = max(
                    len(prefix)
                    for candidate, prefix in self.lookup_prefixes
                    if candidate in matches
                    and (lookup_name == prefix or lookup_name.startswith(f"{prefix}-"))
                )
                matches = [
                    candidate
                    for candidate, prefix in self.lookup_prefixes
                    if len(prefix) == longest
                    and (lookup_name == prefix or lookup_name.startswith(f"{prefix}-"))
                ]
            if len(set(matches)) == 1:
                schema_contract = matches[0]
        if schema_contract is None:
            raise DependencyObservationError(
                "dependencies.pe-api-set-unresolved",
                f"Windows API-set contract {contract!r} is absent from the "
                "bound schema",
            )
        values = inventory[schema_contract]
        importer_name = PureWindowsPath(importer).name.casefold()
        aliases = [
            host
            for alias, host in values
            if alias and alias.casefold() == importer_name
        ]
        selected = aliases or [host for alias, host in values if not alias]
        if len(set(selected)) != 1:
            raise DependencyObservationError(
                "dependencies.pe-api-set-ambiguous",
                f"Windows API-set contract {contract!r} has no exact host mapping",
            )
        if not selected[0]:
            raise DependencyObservationError(
                "dependencies.pe-api-set-unresolved",
                f"Windows API-set contract {contract!r} is unavailable on this host",
            )
        return _WindowsApiSetResolution(schema_contract, selected[0])


@dataclass(frozen=True, slots=True)
class _PeApiSetBinding:
    importer_path: str
    contract: str
    schema_contract: str | None
    expected_host: str
    target_path: str | None
    delayed: bool


def _is_windows_api_set_contract(name: str) -> bool:
    normalized = name.casefold()
    return normalized.endswith(".dll") and normalized.startswith(("api-ms-", "ext-ms-"))


def _load_windows_api_set_schema(path: Path) -> _WindowsApiSetSchema:
    if path.is_symlink() or not path.is_file():
        raise DependencyObservationError(
            "dependencies.pe-api-set-missing",
            "the authoritative Windows API-set schema is unavailable",
        )
    try:
        exact = path.resolve(strict=True)
    except OSError as exc:
        raise DependencyObservationError(
            "dependencies.pe-api-set-missing",
            "the authoritative Windows API-set schema cannot be resolved",
        ) from exc
    content = _stable_file_bytes(exact)
    digest = f"sha256:{hashlib.sha256(content).hexdigest()}"
    namespace = _pe_section_bytes(content, name=".apiset")
    namespace_version, contracts, lookup_prefixes = _parse_windows_api_set_namespace(
        namespace
    )
    mapping_identity = canonical_identity(
        {
            "schema": "urn:literate-ai:windows-api-set-map@1",
            "namespace_version": namespace_version,
            "contracts": [
                {
                    "contract": contract,
                    "lookup_prefix": dict(lookup_prefixes)[contract],
                    "values": [
                        {"alias": alias, "host": host} for alias, host in values
                    ],
                }
                for contract, values in contracts
            ],
        }
    ).uri
    if _file_digest(exact) != digest:
        raise DependencyObservationError(
            "dependencies.pe-api-set-changed",
            "the Windows API-set schema changed while it was parsed",
        )
    return _WindowsApiSetSchema(
        path=str(exact),
        digest=digest,
        namespace_version=namespace_version,
        contracts=contracts,
        lookup_prefixes=lookup_prefixes,
        mapping_identity=mapping_identity,
    )


def _pe_section_bytes(content: bytes, *, name: str) -> bytes:
    if content[:2] != b"MZ" or len(content) < 0x40:
        raise DependencyObservationError(
            "dependencies.pe-api-set-image-invalid",
            "Windows API-set material is not a valid PE image",
        )
    pe_offset = int.from_bytes(content[0x3C:0x40], "little")
    if pe_offset + 24 > len(content) or content[pe_offset : pe_offset + 4] != b"PE\0\0":
        raise DependencyObservationError(
            "dependencies.pe-api-set-image-invalid",
            "Windows API-set material has an invalid PE header",
        )
    coff_offset = pe_offset + 4
    section_count = int.from_bytes(content[coff_offset + 2 : coff_offset + 4], "little")
    optional_size = int.from_bytes(
        content[coff_offset + 16 : coff_offset + 18], "little"
    )
    if not 0 < section_count <= 96:
        raise DependencyObservationError(
            "dependencies.pe-api-set-image-invalid",
            "Windows API-set material has an invalid PE section count",
        )
    table_offset = coff_offset + 20 + optional_size
    table_end = table_offset + section_count * 40
    if table_end > len(content):
        raise DependencyObservationError(
            "dependencies.pe-api-set-image-invalid",
            "Windows API-set material has a truncated PE section table",
        )
    matches: list[bytes] = []
    for index in range(section_count):
        offset = table_offset + index * 40
        raw_name = content[offset : offset + 8].split(b"\0", 1)[0]
        try:
            section_name = raw_name.decode("ascii")
        except UnicodeError as exc:
            raise DependencyObservationError(
                "dependencies.pe-api-set-image-invalid",
                "Windows API-set material has a non-ASCII PE section name",
            ) from exc
        if section_name != name:
            continue
        raw_size = int.from_bytes(content[offset + 16 : offset + 20], "little")
        raw_offset = int.from_bytes(content[offset + 20 : offset + 24], "little")
        if raw_size == 0 or raw_offset + raw_size > len(content):
            raise DependencyObservationError(
                "dependencies.pe-api-set-image-invalid",
                "Windows API-set material has an invalid schema section",
            )
        matches.append(content[raw_offset : raw_offset + raw_size])
    if len(matches) != 1:
        raise DependencyObservationError(
            "dependencies.pe-api-set-image-invalid",
            "Windows API-set material must contain exactly one .apiset section",
        )
    return matches[0]


def _parse_windows_api_set_namespace(
    content: bytes,
) -> tuple[
    int,
    tuple[tuple[str, tuple[tuple[str, str], ...]], ...],
    tuple[tuple[str, str], ...],
]:
    if len(content) < 28:
        raise DependencyObservationError(
            "dependencies.pe-api-set-schema-invalid",
            "Windows API-set namespace header is truncated",
        )
    namespace_version = _api_set_u32(content, 0, len(content))
    size = _api_set_u32(content, 4, len(content))
    count = _api_set_u32(content, 12, len(content))
    entry_offset = _api_set_u32(content, 16, len(content))
    if namespace_version != 6:
        raise DependencyObservationError(
            "dependencies.pe-api-set-schema-unsupported",
            f"Windows API-set namespace version {namespace_version} is unsupported",
        )
    if size < 28 or size > len(content) or count > _MAX_OBSERVED_FILES:
        raise DependencyObservationError(
            "dependencies.pe-api-set-schema-invalid",
            "Windows API-set namespace bounds are invalid",
        )
    if entry_offset > size or count * 24 > size - entry_offset:
        raise DependencyObservationError(
            "dependencies.pe-api-set-schema-invalid",
            "Windows API-set namespace entry table is truncated",
        )
    contracts: dict[str, tuple[tuple[str, str], ...]] = {}
    lookup_prefixes: dict[str, str] = {}
    for index in range(count):
        offset = entry_offset + index * 24
        name_offset = _api_set_u32(content, offset + 4, size)
        name_length = _api_set_u32(content, offset + 8, size)
        hashed_length = _api_set_u32(content, offset + 12, size)
        value_offset = _api_set_u32(content, offset + 16, size)
        value_count = _api_set_u32(content, offset + 20, size)
        name = _api_set_text(content, name_offset, name_length, size).casefold()
        contract = name if name.endswith(".dll") else f"{name}.dll"
        lookup_prefix = _api_set_text(
            content, name_offset, hashed_length, size
        ).casefold()
        if not _is_windows_api_set_contract(contract) or contract in contracts:
            raise DependencyObservationError(
                "dependencies.pe-api-set-schema-invalid",
                f"Windows API-set namespace contains invalid contract {contract!r}",
            )
        if (
            hashed_length > name_length
            or not name.startswith(lookup_prefix)
            or (
                lookup_prefix in lookup_prefixes
                and lookup_prefixes[lookup_prefix] != contract
            )
        ):
            raise DependencyObservationError(
                "dependencies.pe-api-set-schema-invalid",
                f"Windows API-set contract {contract!r} has an invalid lookup prefix",
            )
        if value_count == 0 or value_count > _MAX_OBSERVED_FILES:
            raise DependencyObservationError(
                "dependencies.pe-api-set-schema-invalid",
                f"Windows API-set contract {contract!r} has no bounded host mapping",
            )
        if value_offset > size or value_count * 20 > size - value_offset:
            raise DependencyObservationError(
                "dependencies.pe-api-set-schema-invalid",
                f"Windows API-set contract {contract!r} has a truncated value table",
            )
        values: dict[str, str] = {}
        for value_index in range(value_count):
            value_entry = value_offset + value_index * 20
            alias_offset = _api_set_u32(content, value_entry + 4, size)
            alias_length = _api_set_u32(content, value_entry + 8, size)
            host_offset = _api_set_u32(content, value_entry + 12, size)
            host_length = _api_set_u32(content, value_entry + 16, size)
            alias = _api_set_text(
                content, alias_offset, alias_length, size, allow_empty=True
            ).casefold()
            host = _api_set_text(
                content, host_offset, host_length, size, allow_empty=True
            ).casefold()
            if (
                (alias and re.fullmatch(r"[a-z0-9_.-]+\.[a-z0-9]+", alias) is None)
                or (host and re.fullmatch(r"[a-z0-9_.-]+\.[a-z0-9]+", host) is None)
                or alias in values
            ):
                raise DependencyObservationError(
                    "dependencies.pe-api-set-schema-invalid",
                    f"Windows API-set contract {contract!r} has invalid host map "
                    f"alias={alias!r}, host={host!r}",
                )
            values[alias] = host
        contracts[contract] = tuple(sorted(values.items()))
        lookup_prefixes[lookup_prefix] = contract
    if len(contracts) != count:
        raise DependencyObservationError(
            "dependencies.pe-api-set-schema-invalid",
            "Windows API-set namespace contract count is inconsistent",
        )
    return (
        namespace_version,
        tuple(sorted(contracts.items())),
        tuple(
            sorted((contract, prefix) for prefix, contract in lookup_prefixes.items())
        ),
    )


def _api_set_u32(content: bytes, offset: int, bound: int) -> int:
    if offset < 0 or offset + 4 > bound:
        raise DependencyObservationError(
            "dependencies.pe-api-set-schema-invalid",
            "Windows API-set namespace integer is out of bounds",
        )
    return int.from_bytes(content[offset : offset + 4], "little")


def _api_set_text(
    content: bytes,
    offset: int,
    length: int,
    bound: int,
    *,
    allow_empty: bool = False,
) -> str:
    if (
        offset < 0
        or length < 0
        or length % 2
        or offset > bound
        or length > bound - offset
        or (not allow_empty and length == 0)
    ):
        raise DependencyObservationError(
            "dependencies.pe-api-set-schema-invalid",
            "Windows API-set namespace string is out of bounds",
        )
    try:
        value = content[offset : offset + length].decode("utf-16-le")
    except UnicodeError as exc:
        raise DependencyObservationError(
            "dependencies.pe-api-set-schema-invalid",
            "Windows API-set namespace string is not valid UTF-16LE",
        ) from exc
    if (not allow_empty and not value) or "\x00" in value:
        raise DependencyObservationError(
            "dependencies.pe-api-set-schema-invalid",
            "Windows API-set namespace string is invalid",
        )
    return value


def _pe_api_set_ref(
    contract: str,
    *,
    schema: _WindowsApiSetSchema,
    schema_contract: str | None,
    expected_host: str,
    target_ref: str | None,
) -> str:
    identity = canonical_identity(
        {
            "schema": "urn:literate-ai:windows-api-set-resolution@1",
            "contract": contract,
            "schema_contract": schema_contract,
            "expected_host": expected_host,
            "api_set_mapping": schema.mapping_identity,
            "target_ref": target_ref,
        }
    )
    return f"urn:literate-ai:windows-api-set:{identity.digest}"


def _pe_api_set_component(
    contract: str,
    ref: str,
    *,
    schema: _WindowsApiSetSchema,
    schema_contract: str | None,
    expected_host: str,
    target_path: str | None,
    scopes: Sequence[str],
    delayed: bool,
) -> dict[str, object]:
    digest = schema.digest.removeprefix("sha256:")
    return {
        "type": "framework",
        "bom-ref": ref,
        "name": contract,
        "version": schema.digest.replace(":", "-"),
        "hashes": [{"alg": "SHA-256", "content": digest}],
        "properties": [
            {"name": "literate-ai:dependency-kind", "value": "system"},
            *(
                {"name": "literate-ai:dependency-scope", "value": scope}
                for scope in sorted(set(scopes) | {"runtime", "system"})
            ),
            {"name": "literate-ai:pe-api-set-contract", "value": contract},
            *(
                ()
                if schema_contract is None
                else (
                    {
                        "name": "literate-ai:pe-api-set-schema-contract",
                        "value": schema_contract,
                    },
                )
            ),
            *(
                ()
                if target_path is None
                else (
                    {
                        "name": "literate-ai:pe-api-set-resolved-host-path",
                        "value": target_path,
                    },
                )
            ),
            {
                "name": "literate-ai:pe-api-set-expected-host",
                "value": expected_host,
            },
            {
                "name": "literate-ai:pe-api-set-host-available",
                "value": str(target_path is not None).lower(),
            },
            {
                "name": "literate-ai:pe-delay-import-only",
                "value": str(delayed).lower(),
            },
            {
                "name": "literate-ai:pe-api-set-schema-path",
                "value": schema.path,
            },
            {
                "name": "literate-ai:pe-api-set-mapping-identity",
                "value": schema.mapping_identity,
            },
        ],
    }
