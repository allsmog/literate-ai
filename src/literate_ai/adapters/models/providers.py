"""Provider specification registry for supported coding CLIs.

Consolidates per-provider isolation claims, environment allowlists, credential
probes, login guidance, failure/quota phrases, workspace behavior, and command
construction into one frozen ``CodingCliProviderSpec`` table indexed by
``CODING_CLI_NAMES``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from literate_ai.contracts.coding_cli import CODING_CLI_NAMES

PI_RESOURCE_FLAGS: tuple[str, ...] = (
    "--no-extensions",
    "--no-mcp",
    "--no-approve",
    "--no-context-files",
    "--no-skills",
    "--no-prompt-templates",
)
PI_FLAGS: tuple[str, ...] = ("--print", "--no-session", *PI_RESOURCE_FLAGS)
PI_CREDENTIALS: tuple[str, ...] = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
)


@dataclass(frozen=True, slots=True)
class CodingCliIsolation:
    """Honest provider-specific isolation claim for one coding CLI invocation."""

    profile: str
    clean_configuration: bool
    filesystem_boundary: str
    hermetic: bool
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "profile": self.profile,
            "clean_configuration": self.clean_configuration,
            "filesystem_boundary": self.filesystem_boundary,
            "hermetic": self.hermetic,
            "limitations": list(self.limitations),
        }


CODEX_WINDOWS_VM_ISOLATION = CodingCliIsolation(
    "codex-danger-full-access-external-vm",
    True,
    "external-runner-vm",
    False,
    (
        "Codex host filesystem sandboxing is disabled for this invocation",
        "the caller must supply and attest the disposable VM boundary",
        "network egress and provider internals are not attested",
        "authentication state remains outside the generated workspace",
    ),
)


@dataclass(frozen=True, slots=True)
class CodingCliCommandInputs:
    """Inputs required to build a single coding-CLI provider argv."""

    executable: str
    workspace: Path
    codex_sandbox_mode: str | None = None
    codex_runtime_arguments: tuple[str, ...] = ()
    opencode_interface: str | None = None


def _build_codex_command(inputs: CodingCliCommandInputs) -> list[str]:
    sandbox_mode = inputs.codex_sandbox_mode or "workspace-write"
    return [
        inputs.executable,
        "--ask-for-approval",
        "never",
        *inputs.codex_runtime_arguments,
        "exec",
        "--ephemeral",
        "--sandbox",
        sandbox_mode,
        "--ignore-user-config",
        "--ignore-rules",
        "--skip-git-repo-check",
        "-C",
        str(inputs.workspace),
    ]


def _build_claude_command(inputs: CodingCliCommandInputs) -> list[str]:
    return [
        inputs.executable,
        "--print",
        "--safe-mode",
        "--no-session-persistence",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-chrome",
        "--permission-mode",
        "acceptEdits",
        "--tools",
        "Read,Write,Edit",
        "--output-format",
        "text",
    ]


def _build_cursor_agent_command(inputs: CodingCliCommandInputs) -> list[str]:
    return [
        inputs.executable,
        "--print",
        "--yolo",
        "--output-format",
        "text",
        "--sandbox",
        "enabled",
        "--trust",
        "--workspace",
        str(inputs.workspace),
    ]


def _build_pi_command(inputs: CodingCliCommandInputs) -> list[str]:
    return [inputs.executable, *PI_FLAGS, "--tools", "read,write,edit"]


def _build_opencode_command(inputs: CodingCliCommandInputs) -> list[str]:
    if inputs.opencode_interface == "v2":
        # The subprocess cwd selects the project. A private server inherits
        # this invocation's credentials/configuration and owns its log stream.
        return [
            inputs.executable,
            "run",
            "--standalone",
            "--print-logs",
            "--log-level",
            "error",
            "--agent",
            "build",
            "--format",
            "default",
        ]
    if inputs.opencode_interface in (None, "v1"):
        return [
            inputs.executable,
            "--pure",
            "run",
            "--print-logs",
            "--log-level",
            "ERROR",
            "--dir",
            str(inputs.workspace),
            "--agent",
            "build",
            "--format",
            "default",
            "--title",
            "literate-ai",
        ]
    raise ValueError(f"unsupported opencode interface: {inputs.opencode_interface!r}")


@dataclass(frozen=True, slots=True)
class CodingCliProviderSpec:
    """Declarative specification for one supported coding CLI provider."""

    name: str
    isolation: CodingCliIsolation
    auth_environment: frozenset[str]
    direct_credential_environment: tuple[str, ...]
    interactive_login_command: str
    authentication_status_arguments: tuple[str, ...] | None
    authentication_failure_phrases: tuple[str, ...]
    quota_denial_phrases: tuple[str, ...]
    uses_detached_workspace: bool
    transient_root_directories: tuple[str, ...]
    extra_process_environment: tuple[tuple[str, str], ...]
    command_builder: Callable[[CodingCliCommandInputs], list[str]]
    authentication_message_override: str | None = None
    interactive_login_phrase: str | None = None

    def authentication_required_message(self) -> str:
        if self.authentication_message_override is not None:
            return self.authentication_message_override
        credentials = ", ".join(self.direct_credential_environment)
        login = (
            self.interactive_login_phrase
            if self.interactive_login_phrase is not None
            else f"with `{self.interactive_login_command}`"
        )
        return (
            f"{self.name} authentication is required. Log in interactively on this "
            f"machine {login} before using "
            "Literate AI, or pass a supported access token/API key through the "
            f"environment ({credentials})."
        )


_RAW_PROVIDER_SPECS: dict[str, CodingCliProviderSpec] = {
    "codex": CodingCliProviderSpec(
        name="codex",
        isolation=CodingCliIsolation(
            "codex-workspace-sandbox-clean-config",
            True,
            "provider-enforced-workspace-write",
            False,
            (
                "network egress and provider internals are not attested",
                "authentication state remains outside the generated workspace",
            ),
        ),
        auth_environment=frozenset(
            {
                "AZURE_OPENAI_API_KEY",
                "AZURE_OPENAI_ENDPOINT",
                "CODEX_ACCESS_TOKEN",
                "CODEX_API_KEY",
                "CODEX_CA_CERTIFICATE",
                "CODEX_HOME",
                "OPENAI_API_KEY",
                "OPENAI_BASE_URL",
                "OPENAI_ORGANIZATION",
                "OPENAI_PROJECT",
            }
        ),
        direct_credential_environment=(
            "OPENAI_API_KEY",
            "CODEX_ACCESS_TOKEN",
            "CODEX_API_KEY",
        ),
        interactive_login_command="codex login",
        authentication_status_arguments=("login", "status"),
        authentication_failure_phrases=(
            "responses_websocket: failed to connect to websocket: "
            "http error: 401 unauthorized",
            "run codex login",
            "run `codex login`",
            "run 'codex login'",
            "codex_api_key is missing",
            "codex_api_key is invalid",
            "missing codex_api_key",
            "codex_access_token is invalid",
            "openai_api_key is missing",
            "missing openai_api_key",
            "refresh token was already used",
        ),
        # Only phrases observed verbatim during real release cuts are admitted.
        # Unevidenced CLIs remain empty rather than guessing; an empty tuple never
        # matches, so they get no automatic fallback until a denial is observed
        # (GENERATION-008).
        quota_denial_phrases=("you hit your spend cap",),
        uses_detached_workspace=False,
        transient_root_directories=(),
        extra_process_environment=(),
        command_builder=_build_codex_command,
    ),
    "claude": CodingCliProviderSpec(
        name="claude",
        isolation=CodingCliIsolation(
            "claude-safe-mode-tool-policy",
            True,
            "provider-tool-policy-only",
            False,
            (
                "tool permissions are not an operating-system filesystem sandbox",
                "network egress and provider internals are not attested",
            ),
        ),
        auth_environment=frozenset(
            {
                "ANTHROPIC_API_KEY",
                "ANTHROPIC_AUTH_TOKEN",
                "ANTHROPIC_BASE_URL",
                "ANTHROPIC_BEDROCK_BASE_URL",
                "ANTHROPIC_CUSTOM_HEADERS",
                "ANTHROPIC_FOUNDRY_API_KEY",
                "ANTHROPIC_FOUNDRY_BASE_URL",
                "ANTHROPIC_VERTEX_BASE_URL",
                "ANTHROPIC_VERTEX_PROJECT_ID",
                "AWS_ACCESS_KEY_ID",
                "AWS_BEARER_TOKEN_BEDROCK",
                "AWS_CONFIG_FILE",
                "AWS_DEFAULT_REGION",
                "AWS_PROFILE",
                "AWS_REGION",
                "AWS_ROLE_ARN",
                "AWS_SECRET_ACCESS_KEY",
                "AWS_SESSION_TOKEN",
                "AWS_SHARED_CREDENTIALS_FILE",
                "AWS_WEB_IDENTITY_TOKEN_FILE",
                "CLAUDE_CODE_API_KEY_HELPER_TTL_MS",
                "CLAUDE_CODE_OAUTH_REFRESH_TOKEN",
                "CLAUDE_CODE_OAUTH_SCOPES",
                "CLAUDE_CODE_USE_BEDROCK",
                "CLAUDE_CODE_USE_FOUNDRY",
                "CLAUDE_CODE_USE_VERTEX",
                "CLAUDE_CODE_OAUTH_TOKEN",
                "CLAUDE_CONFIG_DIR",
                "CLOUD_ML_REGION",
                "GOOGLE_APPLICATION_CREDENTIALS",
            }
        ),
        direct_credential_environment=(
            "CLAUDE_CODE_OAUTH_TOKEN",
            "ANTHROPIC_API_KEY",
            "ANTHROPIC_AUTH_TOKEN",
        ),
        interactive_login_command="claude auth login",
        authentication_status_arguments=None,
        authentication_failure_phrases=(
            "please run /login",
            "run claude auth login",
            "run `claude auth login`",
            "run 'claude auth login'",
            "anthropic_api_key is missing",
            "anthropic_api_key is invalid",
            "missing anthropic_api_key",
            "claude_code_oauth_token is missing",
            "claude_code_oauth_token is invalid",
            "missing claude_code_oauth_token",
        ),
        quota_denial_phrases=("you've hit your individual spend limit",),
        uses_detached_workspace=False,
        transient_root_directories=(),
        extra_process_environment=(),
        command_builder=_build_claude_command,
    ),
    "cursor-agent": CodingCliProviderSpec(
        name="cursor-agent",
        isolation=CodingCliIsolation(
            "cursor-provider-sandbox",
            False,
            "provider-sandbox-unattested",
            False,
            (
                "the CLI exposes no clean mode that disables ambient user "
                "configuration",
                "sandbox scope, network egress, and provider internals are not "
                "attested",
            ),
        ),
        auth_environment=frozenset({"CURSOR_API_KEY"}),
        direct_credential_environment=("CURSOR_API_KEY",),
        interactive_login_command="cursor-agent login",
        authentication_status_arguments=None,
        authentication_failure_phrases=(
            "run cursor-agent login",
            "run `cursor-agent login`",
            "run 'cursor-agent login'",
            "cursor_api_key is missing",
            "cursor_api_key is invalid",
            "missing cursor_api_key",
        ),
        quota_denial_phrases=(),
        uses_detached_workspace=False,
        transient_root_directories=(".vibe",),
        extra_process_environment=(),
        command_builder=_build_cursor_agent_command,
    ),
    "opencode": CodingCliProviderSpec(
        name="opencode",
        isolation=CodingCliIsolation(
            "opencode-versioned-private-state-tools-v4",
            True,
            "provider-tool-policy-on-detached-workspace",
            False,
            (
                "tool permissions are not an operating-system filesystem sandbox",
                "private state uses version-specific supported credential profiles",
                "network egress and provider internals are not attested",
            ),
        ),
        auth_environment=frozenset(
            {
                "AICORE_DEPLOYMENT_ID",
                "AICORE_RESOURCE_GROUP",
                "AICORE_SERVICE_KEY",
                "ANTHROPIC_API_KEY",
                "AWS_ACCESS_KEY_ID",
                "AWS_BEARER_TOKEN_BEDROCK",
                "AWS_CONFIG_FILE",
                "AWS_DEFAULT_REGION",
                "AWS_PROFILE",
                "AWS_REGION",
                "AWS_ROLE_ARN",
                "AWS_SECRET_ACCESS_KEY",
                "AWS_SESSION_TOKEN",
                "AWS_SHARED_CREDENTIALS_FILE",
                "AWS_WEB_IDENTITY_TOKEN_FILE",
                "AZURE_API_KEY",
                "AZURE_RESOURCE_NAME",
                "CEREBRAS_API_KEY",
                "CLOUDFLARE_ACCOUNT_ID",
                "CLOUDFLARE_API_KEY",
                "CLOUDFLARE_API_TOKEN",
                "CLOUDFLARE_GATEWAY_ID",
                "COHERE_API_KEY",
                "DEEPSEEK_API_KEY",
                "FIREWORKS_API_KEY",
                "GEMINI_API_KEY",
                "GOOGLE_APPLICATION_CREDENTIALS",
                "GOOGLE_CLOUD_PROJECT",
                "GOOGLE_CLOUD_REGION",
                "GOOGLE_GENERATIVE_AI_API_KEY",
                "GROQ_API_KEY",
                "MISTRAL_API_KEY",
                "NVIDIA_API_KEY",
                "OPENCODE_API_KEY",
                "OPENCODE_AUTH_CONTENT",
                "OPENAI_API_KEY",
                "OPENROUTER_API_KEY",
                "PERPLEXITY_API_KEY",
                "SNOWFLAKE_ACCOUNT",
                "SNOWFLAKE_CORTEX_PAT",
                "SNOWFLAKE_CORTEX_TOKEN",
                "XAI_API_KEY",
            }
        ),
        direct_credential_environment=(
            "OPENCODE_API_KEY",
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
            "GEMINI_API_KEY",
            "OPENROUTER_API_KEY",
        ),
        interactive_login_command="opencode auth login",
        authentication_status_arguments=None,
        authentication_failure_phrases=(
            "run opencode auth login",
            "run `opencode auth login`",
            "run 'opencode auth login'",
            "missing api key",
            "no api key found",
            # The AI SDK's provider loader: "<Provider> API key is missing. Pass it
            # using the 'apiKey' parameter or the <NAME>_API_KEY environment
            # variable." Remote gates rely on this, not on a key precheck.
            "api key is missing",
        ),
        quota_denial_phrases=(),
        uses_detached_workspace=True,
        transient_root_directories=(),
        extra_process_environment=(),
        command_builder=_build_opencode_command,
        authentication_message_override=(
            "opencode authentication is required. Configure the selected model "
            "provider on this machine with `opencode auth login` for v1; "
            "isolated v2 requires one of the selected provider's documented "
            "process environment credentials (for example OPENCODE_API_KEY, "
            "OPENAI_API_KEY, ANTHROPIC_API_KEY, GEMINI_API_KEY, or OPENROUTER_API_KEY)."
        ),
    ),
    "pi": CodingCliProviderSpec(
        name="pi",
        isolation=CodingCliIsolation(
            "pi-detached-file-tools-v1",
            False,
            "provider-tool-policy-on-detached-workspace",
            False,
            (
                "Pi user settings, models and authentication remain trusted",
                "file tools are not an operating-system filesystem sandbox",
                "network egress and provider internals are not attested",
            ),
        ),
        auth_environment=frozenset((*PI_CREDENTIALS, "PI_CODING_AGENT_DIR")),
        direct_credential_environment=PI_CREDENTIALS,
        interactive_login_command="pi (then /login)",
        authentication_status_arguments=None,
        authentication_failure_phrases=(
            "use /login to log into a provider",
            "no api key found for",
            "no auth found for",
        ),
        quota_denial_phrases=(),
        uses_detached_workspace=True,
        transient_root_directories=(),
        # Disable automatic catalog refresh, not explicit inference requests.
        extra_process_environment=(("PI_OFFLINE", "1"),),
        command_builder=_build_pi_command,
        interactive_login_phrase=(
            "by starting `pi` and running `/login` to select the model provider"
        ),
    ),
}

if tuple(_RAW_PROVIDER_SPECS) != CODING_CLI_NAMES:
    raise RuntimeError(
        "CODING_CLI_PROVIDER_SPECS keys must match CODING_CLI_NAMES in exact order"
    )

CODING_CLI_PROVIDER_SPECS: Mapping[str, CodingCliProviderSpec] = MappingProxyType(
    _RAW_PROVIDER_SPECS
)

ALL_CODING_CLI_AUTH_ENVIRONMENT: frozenset[str] = frozenset(
    key for spec in CODING_CLI_PROVIDER_SPECS.values() for key in spec.auth_environment
)


def coding_cli_provider_spec(name: str) -> CodingCliProviderSpec:
    """Return the registered ``CodingCliProviderSpec`` for ``name``."""

    spec = CODING_CLI_PROVIDER_SPECS.get(name)
    if spec is None:
        raise KeyError(f"Unsupported coding CLI provider: {name!r}")
    return spec


def build_provider_command(
    name: str,
    *,
    executable: str,
    workspace: Path,
    model: str | None,
    prompt: str,
    codex_sandbox_mode: str | None = None,
    codex_runtime_arguments: tuple[str, ...] = (),
    opencode_interface: str | None = None,
) -> list[str]:
    """Build the provider-specific argv for one coding-CLI execution."""

    spec = coding_cli_provider_spec(name)
    command = spec.command_builder(
        CodingCliCommandInputs(
            executable=executable,
            workspace=workspace,
            codex_sandbox_mode=codex_sandbox_mode,
            codex_runtime_arguments=codex_runtime_arguments,
            opencode_interface=opencode_interface,
        )
    )
    if model is not None:
        command.extend(("--model", model))
    command.append(prompt)
    return command


__all__ = (
    "ALL_CODING_CLI_AUTH_ENVIRONMENT",
    "CODEX_WINDOWS_VM_ISOLATION",
    "CODING_CLI_PROVIDER_SPECS",
    "CodingCliCommandInputs",
    "CodingCliIsolation",
    "CodingCliProviderSpec",
    "PI_CREDENTIALS",
    "PI_FLAGS",
    "PI_RESOURCE_FLAGS",
    "build_provider_command",
    "coding_cli_provider_spec",
)
