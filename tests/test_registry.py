from phistory.registry import AGENT_ORDER, agent_sort_key, get_agent, parse_agent_ids


def test_display_order_starts_with_dsh_in_third_position():
    assert AGENT_ORDER[:3] == ("claude-code", "codex", "dsh")


def test_catalog_places_claude_tag_fifth_without_adding_a_capture_agent():
    agent_ids = [*AGENT_ORDER, "claude-tag"]

    assert sorted(agent_ids, key=agent_sort_key)[4] == "claude-tag"
    assert "claude-tag" not in AGENT_ORDER


def test_parse_default_agents():
    assert parse_agent_ids(None) == [
        "claude-code",
        "codex",
        "dsh",
        "antigravity",
        "grok",
        "kimi-code",
        "qwen-code",
        "mimo",
        "openclaw",
        "hermes",
        "opencode",
        "pi",
        "omp",
    ]


def test_get_agent_has_capture_contract():
    agent = get_agent("codex")

    assert agent.package == "@openai/codex"
    assert agent.tap_client == "codex"
    assert agent.home_profile == "codex"
    assert agent.default_variant.dimensions["memory"] == "synthetic"
    assert [variant.id for variant in agent.variants] == ["gpt-5.5", "gpt-5.6"]
    for variant in agent.variants:
        assert variant.driver == "pty"
        assert variant.run_args[-2:] == ("--model", variant.dimensions["model"])


def test_claude_code_archives_the_terminal_surface_by_default():
    agent = get_agent("claude-code")
    headless = agent.variant("sdk")

    # The interactive terminal is what users actually run; -p reaches the Agent SDK surface.
    assert agent.default_variant.driver == "pty"
    assert agent.default_variant.pty_message
    assert "-p" not in agent.default_variant.run_args
    assert agent.home_profile == "claude"

    assert "-p" in headless.run_args
    assert "--no-session-persistence" in headless.run_args
    assert "--bare" not in headless.run_args
    assert "--exclude-dynamic-system-prompt-sections" not in headless.run_args


def test_new_agents_define_install_and_capture_profiles():
    antigravity = get_agent("antigravity")
    dsh = get_agent("dsh")
    grok = get_agent("grok")
    kimi_code = get_agent("kimi-code")
    mimo = get_agent("mimo")
    openclaw = get_agent("openclaw")
    hermes = get_agent("hermes")
    opencode = get_agent("opencode")
    pi = get_agent("pi")
    omp = get_agent("omp")

    assert antigravity.source == "github-release-asset"
    assert antigravity.package == "google-antigravity/antigravity-cli"
    assert antigravity.release_asset == "agy_cli_linux_x64.tar.gz"
    assert antigravity.release_asset_binary == "antigravity"
    assert antigravity.release_manifest_url
    assert antigravity.tap_client == "agy"
    assert antigravity.home_profile == "antigravity"
    assert antigravity.tap_mode == "forward"
    assert antigravity.default_variant.bootstrap_responses == "antigravity.json"
    assert "invoke_subagent" in antigravity.default_variant.required_tools

    assert dsh.source == "npm"
    assert dsh.package == "@deepseek-ai/dsh"
    assert dsh.tap_client == "dsh"
    assert dsh.home_profile == "dsh"
    assert dsh.tap_mode == "forward"
    assert dsh.default_variant.id == "default"
    assert dsh.default_variant.driver == "dsh-web"
    assert dsh.default_variant.dimensions == {"surface": "web"}
    assert [variant.id for variant in dsh.variants] == ["headless", "standard", "code", "minimal", "cordis"]

    assert grok.source == "grok-unified"
    assert grok.package == "grok-unified"
    assert grok.tap_client == "grok"
    assert grok.fake_env == {
        "XAI_API_KEY": "phistory-fake-api-key",
        "GROK_CODE_XAI_API_KEY": "phistory-fake-api-key",
    }
    assert grok.home_profile == "grok"
    assert "--no-auto-update" in grok.default_variant.run_args

    assert kimi_code.source == "npm"
    assert kimi_code.package == "@moonshot-ai/kimi-code"
    assert kimi_code.tap_client == "kimi-code"
    assert kimi_code.node_runtime == "node@24"
    assert kimi_code.executable == "kimi"
    assert kimi_code.home_profile == "kimi-code"

    assert mimo.source == "npm"
    assert mimo.package == "@mimo-ai/cli"
    assert mimo.tap_client == "mimo"
    assert mimo.home_profile == "mimo"
    assert mimo.tap_mode == "reverse"

    assert openclaw.source == "npm"
    assert openclaw.home_profile == "openclaw"
    assert openclaw.node_runtime == "node@24"
    assert "tui" in openclaw.default_variant.run_args

    assert hermes.source == "github-release"
    assert hermes.package == "NousResearch/hermes-agent"
    assert hermes.home_profile == "hermes"
    assert hermes.python_version == "3.14"
    assert "chat" in hermes.default_variant.run_args

    assert opencode.source == "npm"
    assert opencode.package == "opencode-ai"
    assert opencode.home_profile == "opencode"
    assert opencode.tap_mode == "reverse"

    assert pi.source == "npm"
    assert pi.package == "@earendil-works/pi-coding-agent"
    assert pi.home_profile == "pi"
    assert pi.node_runtime is None

    assert omp.source == "npm"
    assert omp.package == "@oh-my-pi/pi-coding-agent"
    assert omp.tap_client == "omp"
    assert omp.executable == "omp"
    assert omp.home_profile == "omp"
    assert omp.binary_release_repo == "can1357/oh-my-pi"
    assert omp.binary_release_asset == "omp-linux-x64"
    assert omp.binary_release_tag == "v{version}"


def test_interactive_defaults_use_the_terminal_without_batch_flags():
    batch = {"--print", "-p", "--single", "--yolo", "--dangerously-skip-permissions", "run", "-q", "--model"}
    for name in set(AGENT_ORDER) - {"dsh"}:
        variant = get_agent(name).default_variant
        assert variant.driver == "pty", name
        assert variant.dimensions["surface"] == "terminal"
        assert variant.pty_message
        assert batch.isdisjoint(variant.run_args), name


def test_qwen_uses_interactive_prompt_and_client_default_model():
    agent = get_agent("qwen-code")
    variant = agent.default_variant
    assert agent.executable == agent.tap_client == "qwen"
    assert agent.tap_mode == "forward"
    assert agent.fake_env["OPENAI_BASE_URL"] == "https://qwen.invalid/v1"
    assert "OPENAI_MODEL" not in agent.fake_env
    assert variant.driver == "pty"
    assert variant.run_args[-2:] == ("-i", variant.pty_message)
