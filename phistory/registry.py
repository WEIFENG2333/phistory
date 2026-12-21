from __future__ import annotations

from phistory.models import AgentSpec, CaptureDriver, CaptureVariant

_MESSAGE = "Reply with one short sentence."


def _terminal(
    *args: str,
    variant_id: str = "default",
    label: str = "Terminal",
    dimensions: dict[str, str] | None = None,
    ready_text: str = "",
    startup_choice: tuple[str, int] | None = None,
    bootstrap_responses: str | None = None,
    required_tools: tuple[str, ...] = (),
) -> CaptureVariant:
    return CaptureVariant(
        id=variant_id,
        label=label,
        driver="pty",
        dimensions={"surface": "terminal", **(dimensions or {})},
        run_args=("--no-yolo", "--", *args) if args else ("--no-yolo",),
        pty_message=_MESSAGE,
        ready_text=ready_text,
        startup_choice=startup_choice,
        bootstrap_responses=bootstrap_responses,
        required_tools=required_tools,
    )


def _variant(
    variant_id: str,
    label: str,
    run_args: tuple[str, ...],
    *,
    driver: CaptureDriver = "oneshot",
    dimensions: dict[str, str] | None = None,
) -> CaptureVariant:
    return CaptureVariant(
        id=variant_id,
        label=label,
        run_args=run_args,
        driver=driver,
        dimensions=dimensions or {},
    )


CLAUDE_CODE = AgentSpec(
    id="claude-code",
    display_name="Claude Code",
    package="@anthropic-ai/claude-code",
    tap_client="claude",
    fake_env={"ANTHROPIC_API_KEY": "fake"},
    extra_env={
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_UPDATES": "1",
    },
    home_profile="claude",
    default_variant=_terminal(),
    variants=(
        _variant(
            "sdk",
            "Headless (-p)",
            (
                "--no-yolo",
                "--",
                "--no-session-persistence",
                "-p",
                _MESSAGE,
            ),
            dimensions={"surface": "headless"},
        ),
        CaptureVariant(
            id="code-mode",
            label="Code Mode",
            run_args=("--no-yolo",),
            driver="pty",
            dimensions={"surface": "terminal", "mode": "code"},
            extra_env={"CLAUDE_CODE_EXPERIMENTAL_CODE_MODE": "1"},
            pty_message=_MESSAGE,
            tap_mode="forward",
            bootstrap_responses="claude-code-mode.json",
            required_tools=("REPL",),
        ),
    ),
)

CODEX = AgentSpec(
    id="codex",
    display_name="Codex CLI",
    package="@openai/codex",
    tap_client="codex",
    fake_env={"OPENAI_API_KEY": "phistory-fake-api-key"},
    extra_env={
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_UPDATES": "1",
        "CI": "1",
    },
    home_profile="codex",
    default_variant=_terminal(dimensions={"memory": "synthetic"}),
    variants=tuple(
        _terminal(
            "--model",
            model,
            variant_id=model,
            label=model.upper(),
            dimensions={"model": model},
            startup_choice=("Use existing model", 2),
        )
        for model in ("gpt-5.5", "gpt-5.6")
    ),
)

ANTIGRAVITY = AgentSpec(
    id="antigravity",
    display_name="Antigravity CLI",
    package="google-antigravity/antigravity-cli",
    source="github-release-asset",
    release_asset="agy_cli_linux_x64.tar.gz",
    release_asset_binary="antigravity",
    release_manifest_url="https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/linux_amd64.json",
    tap_client="agy",
    fake_env={},
    extra_env={
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_UPDATES": "1",
        "CI": "1",
    },
    home_profile="antigravity",
    tap_mode="forward",
    default_variant=_terminal(
        startup_choice=("Yes, I trust this folder", 1),
        bootstrap_responses="antigravity.json",
        required_tools=("invoke_subagent", "swarm", "run_workflow", "update_steps"),
    ),
)

DSH = AgentSpec(
    id="dsh",
    display_name="DeepSeek Harness",
    package="@deepseek-ai/dsh",
    tap_client="dsh",
    fake_env={"DEEPSEEK_API_KEY": "phistory-fake-api-key"},
    extra_env={
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_UPDATES": "1",
        "DSH_TELEMETRY_DISABLED": "1",
        "CI": "1",
    },
    home_profile="dsh",
    tap_mode="forward",
    default_variant=_variant(
        "default",
        "Default",
        ("--no-yolo", "--", "web"),
        driver="dsh-web",
        dimensions={"surface": "web"},
    ),
    variants=(
        _variant(
            "headless",
            "Headless",
            ("--no-yolo", "--", "--profile", "headless", _MESSAGE),
            dimensions={"surface": "headless"},
        ),
        _variant(
            "standard",
            "Standard",
            ("--no-yolo", "--", "web"),
            driver="dsh-web",
            dimensions={"surface": "web", "mode": "standard"},
        ),
        _variant(
            "code",
            "PTC",
            ("--no-yolo", "--", "web"),
            driver="dsh-web",
            dimensions={"surface": "web", "mode": "ptc"},
        ),
        _variant(
            "minimal",
            "Minimal",
            ("--no-yolo", "--", "web"),
            driver="dsh-web",
            dimensions={"surface": "web", "mode": "minimal"},
        ),
        _variant(
            "cordis",
            "Creator",
            ("--no-yolo", "--", "web"),
            driver="dsh-web",
            dimensions={"surface": "web", "mode": "cordis"},
        ),
    ),
)

GROK = AgentSpec(
    id="grok",
    display_name="Grok Build",
    package="grok-unified",
    source="grok-unified",
    tap_client="grok",
    fake_env={
        "XAI_API_KEY": "phistory-fake-api-key",
        "GROK_CODE_XAI_API_KEY": "phistory-fake-api-key",
    },
    extra_env={
        "GROK_DISABLE_AUTOUPDATER": "1",
        "GROK_TELEMETRY_ENABLED": "false",
        "GROK_FEEDBACK_ENABLED": "false",
        "GROK_TRACE_UPLOAD": "false",
        "GROK_INSTRUMENTATION": "disabled",
        "CI": "1",
    },
    home_profile="grok",
    default_variant=_terminal("--no-auto-update", required_tools=("Read",)),
)

KIMI_CODE = AgentSpec(
    id="kimi-code",
    display_name="Kimi Code",
    package="@moonshot-ai/kimi-code",
    tap_client="kimi-code",
    executable="kimi",
    fake_env={
        "KIMI_API_KEY": "phistory-fake-api-key",
        "MOONSHOT_API_KEY": "phistory-fake-api-key",
    },
    extra_env={
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_UPDATES": "1",
        "KIMI_TELEMETRY_DISABLED": "1",
        "CI": "1",
    },
    node_runtime="node@24",
    home_profile="kimi-code",
    default_variant=_terminal(startup_choice=("Trust and continue", 1)),
)

MIMO = AgentSpec(
    id="mimo",
    display_name="MiMo Code",
    package="@mimo-ai/cli",
    tap_client="mimo",
    fake_env={
        "OPENAI_API_KEY": "phistory-fake-api-key",
    },
    extra_env={
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_UPDATES": "1",
        "CI": "1",
    },
    home_profile="mimo",
    tap_mode="reverse",
    default_variant=_terminal(
        "--prompt",
        _MESSAGE,
        startup_choice=("Yes, I trust this folder", 1),
        required_tools=("question",),
    ),
)

OPENCLAW = AgentSpec(
    id="openclaw",
    display_name="OpenClaw",
    package="openclaw",
    tap_client="openclaw",
    fake_env={"OPENAI_API_KEY": "phistory-fake-api-key"},
    extra_env={
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_UPDATES": "1",
        "CI": "1",
    },
    node_runtime="node@24",
    home_profile="openclaw",
    default_variant=_terminal("tui", "--local", "--message", _MESSAGE),
)

HERMES = AgentSpec(
    id="hermes",
    display_name="Hermes Agent",
    package="NousResearch/hermes-agent",
    source="github-release",
    github_release_install="editable",
    python_version="3.14",
    tap_client="hermes",
    fake_env={
        "OPENAI_API_KEY": "phistory-fake-api-key",
        "OPENROUTER_API_KEY": "phistory-fake-api-key",
    },
    extra_env={
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_UPDATES": "1",
        "HERMES_ACCEPT_HOOKS": "1",
    },
    home_profile="hermes",
    tap_mode="reverse",
    default_variant=_terminal("chat", ready_text="❯"),
)

KIMI = AgentSpec(
    id="kimi",
    display_name="Kimi CLI",
    package="MoonshotAI/kimi-cli",
    source="github-release",
    tap_client="kimi",
    fake_env={
        "OPENAI_API_KEY": "phistory-fake-api-key",
        "KIMI_API_KEY": "phistory-fake-api-key",
        "MOONSHOT_API_KEY": "phistory-fake-api-key",
    },
    extra_env={
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_UPDATES": "1",
        "KIMI_TELEMETRY_DISABLED": "1",
    },
    home_profile="kimi",
    # 1.52.0 replaces the CLI with an end-of-life notice and emits no request.
    last_supported_version="1.51.0",
    default_variant=_terminal(),
)

OPENCODE = AgentSpec(
    id="opencode",
    display_name="opencode",
    package="opencode-ai",
    tap_client="opencode",
    fake_env={"OPENAI_API_KEY": "phistory-fake-api-key"},
    extra_env={
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_UPDATES": "1",
        "CI": "1",
    },
    home_profile="opencode",
    tap_mode="reverse",
    default_variant=_terminal("--prompt", _MESSAGE, required_tools=("question",)),
)

PI = AgentSpec(
    id="pi",
    display_name="Pi",
    package="@earendil-works/pi-coding-agent",
    tap_client="pi",
    fake_env={"OPENAI_API_KEY": "phistory-fake-api-key"},
    extra_env={
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_UPDATES": "1",
        "CI": "1",
    },
    home_profile="pi",
    default_variant=_terminal(_MESSAGE),
)

OMP = AgentSpec(
    id="omp",
    display_name="Oh My Pi",
    package="@oh-my-pi/pi-coding-agent",
    tap_client="omp",
    executable="omp",
    fake_env={"OPENAI_API_KEY": "phistory-fake-api-key"},
    extra_env={
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_UPDATES": "1",
        "CI": "1",
        "OMP_SKIP_SETUP": "1",
    },
    binary_release_repo="can1357/oh-my-pi",
    binary_release_asset="omp-linux-x64",
    binary_release_tag="v{version}",
    home_profile="omp",
    default_variant=_terminal(),
)

AGENTS: dict[str, AgentSpec] = {
    agent.id: agent
    for agent in (
        CLAUDE_CODE,
        CODEX,
        DSH,
        ANTIGRAVITY,
        GROK,
        KIMI_CODE,
        MIMO,
        OPENCLAW,
        HERMES,
        KIMI,
        OPENCODE,
        PI,
        OMP,
    )
}
AGENT_ORDER = tuple(AGENTS)
CATALOG_AGENT_ORDER = (*AGENT_ORDER[:4], "claude-tag", "grokbot", *AGENT_ORDER[4:])


def agent_sort_key(agent_id: str) -> tuple[int, str]:
    try:
        return (CATALOG_AGENT_ORDER.index(agent_id), "")
    except ValueError:
        return (len(CATALOG_AGENT_ORDER), agent_id)


def get_agent(agent_id: str) -> AgentSpec:
    try:
        return AGENTS[agent_id]
    except KeyError as exc:
        known = ", ".join(sorted(AGENTS))
        raise ValueError(f"unknown agent {agent_id!r}; known agents: {known}") from exc


def parse_agent_ids(value: str | None) -> list[str]:
    if not value:
        return list(AGENT_ORDER)
    ids = [item.strip() for item in value.split(",") if item.strip()]
    for agent_id in ids:
        get_agent(agent_id)
    return ids
