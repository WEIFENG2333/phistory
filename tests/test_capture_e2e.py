import json
import stat
import sys
from pathlib import Path

import pytest

from phistory.capture import (
    _binary_version,
    _capture_env,
    capture_target,
)
from phistory.drivers import CaptureRunContext, pty
from phistory.drivers.common import captured_prompt, tap_command
from phistory.models import AgentSpec, CaptureTarget, CaptureVariant, CommandResult, VersionInfo
from phistory.prompt import snapshot_from_trace
from phistory.registry import get_agent
from phistory.sanitize import sanitize


def _target(agent: AgentSpec, version: VersionInfo, root: Path) -> CaptureTarget:
    return CaptureTarget(agent, version, agent.default_variant, root)


def test_capture_target_runs_local_cli_through_tap(tmp_path: Path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_codex = bin_dir / "codex"
    fake_codex.write_text(_FAKE_CODEX, encoding="utf-8")
    fake_codex.chmod(fake_codex.stat().st_mode | stat.S_IXUSR)

    monkeypatch.setattr("phistory.packages.install_agent", lambda *_args, **_kwargs: bin_dir)

    agent = AgentSpec(
        id="fake-codex",
        display_name="Fake Codex",
        package="fake-codex",
        tap_client="codex",
        fake_env={"OPENAI_API_KEY": "fake"},
        default_variant=CaptureVariant("default", "Default", ("--no-yolo", "--", "exec", "hello", "--json")),
    )
    target = _target(agent, VersionInfo("1.0.0", "2026-05-22T00:00:00Z"), tmp_path / "captures")
    target.variant_dir.mkdir(parents=True)
    target.prompt_path.write_text("old prompt\n", encoding="utf-8")
    target.trace_path.write_text("old trace\n", encoding="utf-8")
    target.meta_path.write_text("old meta\n", encoding="utf-8")

    result = capture_target(target, cache_dir=tmp_path / "cache", force=True)

    assert result.status == "captured"
    assert target.prompt_path.exists()
    assert target.trace_path.exists()
    assert target.meta_path.exists()
    assert not (target.version_dir / ".home").exists()

    meta = json.loads(target.meta_path.read_text(encoding="utf-8"))
    assert meta["binary_version"] == "fake-codex 1.0.0"
    assert meta["target"] == "claude-tap capture-only"
    assert meta["observed"] == {"provider": "openai-responses", "model": "fake-model", "tool_count": 1}
    assert "-t" not in meta["command"]

    trace_records = [json.loads(line) for line in target.trace_path.read_text(encoding="utf-8").splitlines()]
    assert trace_records
    assert {record["response"]["status"] for record in trace_records} == {200}
    assert all(record["response"]["body"]["id"].startswith("resp_claude_tap_capture") for record in trace_records)

    prompt = target.prompt_path.read_text(encoding="utf-8")
    assert "Fake system prompt" in prompt
    assert str(tmp_path) not in prompt


def test_observation_selects_full_enveloped_request_and_keeps_routing_model(tmp_path):
    title = {
        "model": "title-model",
        "request": {"systemInstruction": {"parts": [{"text": "Summarize the session."}]}, "contents": []},
    }
    primary = {
        "model": "main-model",
        "request": {
            "systemInstruction": {"parts": [{"text": "You are a coding assistant."}]},
            "contents": [{"role": "user", "parts": [{"text": "Read the project."}]}],
            "tools": [{"functionDeclarations": [{"name": "read_file"}, {"name": "run_command"}]}],
        },
    }
    path = tmp_path / "trace.jsonl"
    path.write_text("\n".join(json.dumps({"request": {"body": body}}) for body in [title, primary]))
    assert snapshot_from_trace(path).observation == {"provider": "gemini", "model": "main-model", "tool_count": 2}


def test_observation_handles_direct_gemini_and_inner_model_precedence(tmp_path):
    body = {
        "model": "gemini-model",
        "system_instruction": {"parts": [{"text": "Read the project."}]},
        "tools": [{"function_declarations": [{"name": "read_file"}, {"name": "run_command"}]}],
    }
    path = tmp_path / "trace.jsonl"
    for request_body in [body, {"model": "routing-alias", "request": body}]:
        path.write_text(json.dumps({"request": {"body": request_body}}))
        assert snapshot_from_trace(path).observation == {
            "provider": "gemini",
            "model": "gemini-model",
            "tool_count": 2,
        }


def test_observation_counts_namespaced_and_additional_tools(tmp_path):
    body = {
        "model": "responses-model",
        "instructions": "Read the project.",
        "tools": [{"type": "namespace", "name": "files", "tools": [{"name": "read"}, {"name": "write"}]}],
        "input": [{"type": "additional_tools", "tools": [{"type": "function", "name": "search"}]}],
    }
    path = tmp_path / "trace.jsonl"
    path.write_text(json.dumps({"request": {"body": body}}))
    assert snapshot_from_trace(path).observation == {
        "provider": "openai-responses",
        "model": "responses-model",
        "tool_count": 3,
    }


def test_sanitize_normalizes_volatile_claude_headers():
    text = (
        "x-anthropic-billing-header: cc_version=2.1.146.6c9; cc_entrypoint=sdk-cli; cch=abc123;\n"
        " - OS Version: Linux 6.17.0-1013-azure\n"
        "Line with trailing whitespace. \t\n"
        "Today's date is 2026-05-21.\n"
        "Today's date: 2026-05-21\n"
        "Web UI: http://127.0.0.1:23013\n"
        "The current date and time in ISO format is `2026-05-23T07:26:17.532901+00:00`.\n"
        "The current local time is: 2026-06-27T13:47:31+08:00.\n"
        "Conversation started: Friday, June 05, 2026 08:07 PM\n"
        "Conversation ID: d6609428-853a-4f4d-80e5-229becf1fff5\n"
        "<current_date>2026-05-21</current_date>\n"
        "<timezone>Etc/UTC</timezone>\n"
        "$PHISTORY_HOME/.gemini/antigravity-cli/brain/d6609428-853a-4f4d-80e5-229becf1fff5\n"
        "$PHISTORY_HOME/.claude/projects/-tmp-phistory-work-abc123/memory/\n"
        "$PHISTORY_HOME/.local/share/mimocode/memory/sessions/ses_0e24f5112ffejtR0N23CyYMtYt/notes.md\n"
        "Authorization: Bearer phistory-fake-access-token\n"
        "\n"
        "\n"
        "```json"
    )

    assert sanitize(text) == (
        "x-anthropic-billing-header: cc_version=2.1.146.6c9; cc_entrypoint=sdk-cli; cch=<normalized>;\n"
        " - OS Version: $PHISTORY_OS_VERSION\n"
        "Line with trailing whitespace.\n"
        "Today's date is $PHISTORY_DATE.\n"
        "Today's date: $PHISTORY_DATE\n"
        "Web UI: http://127.0.0.1:$PHISTORY_PORT\n"
        "The current date and time in ISO format is `$PHISTORY_DATETIME`.\n"
        "The current local time is: $PHISTORY_DATETIME.\n"
        "Conversation started: $PHISTORY_DATETIME\n"
        "Conversation ID: $PHISTORY_CONVERSATION\n"
        "<current_date>$PHISTORY_DATE</current_date>\n"
        "<timezone>$PHISTORY_TIMEZONE</timezone>\n"
        "$PHISTORY_HOME/.gemini/antigravity-cli/brain/$PHISTORY_CONVERSATION\n"
        "$PHISTORY_HOME/.claude/projects/$PHISTORY_PROJECT/memory/\n"
        "$PHISTORY_HOME/.local/share/mimocode/memory/sessions/$PHISTORY_SESSION/notes.md\n"
        "Authorization: Bearer <redacted>\n"
        "\n"
        "```json"
    )


def test_capture_env_configures_isolated_codex_terminal(tmp_path: Path):
    target = _target(get_agent("codex"), VersionInfo("1.0.0"), tmp_path / "captures")
    home = tmp_path / "home"
    work = tmp_path / "work"
    env = _capture_env(target, tmp_path / "bin", home, work)
    codex = home / ".codex"
    auth = json.loads((codex / "auth.json").read_text(encoding="utf-8"))
    assert auth["auth_mode"] == "apikey"
    assert auth["OPENAI_API_KEY"] == env["OPENAI_API_KEY"] == "phistory-fake-api-key"
    assert str(work) in (codex / "config.toml").read_text()
    assert (codex / "memories" / "memory_summary.md").is_file()
    assert env["CI"] == "true"
    assert env["GITHUB_ACTIONS"] == "true"
    assert env["TZ"] == "Etc/UTC"


def test_capture_env_writes_agent_profile_configs(tmp_path: Path):
    antigravity = AgentSpec(
        id="antigravity",
        display_name="Antigravity",
        package="antigravity",
        tap_client="agy",
        fake_env={},
        home_profile="antigravity",
    )
    dsh = AgentSpec(
        id="dsh",
        display_name="DeepSeek Harness",
        package="@deepseek-ai/dsh",
        tap_client="dsh",
        fake_env={"DEEPSEEK_API_KEY": "fake"},
        home_profile="dsh",
    )
    openclaw = AgentSpec(
        id="openclaw",
        display_name="OpenClaw",
        package="openclaw",
        tap_client="openclaw",
        fake_env={},
        home_profile="openclaw",
    )
    hermes = AgentSpec(
        id="hermes",
        display_name="Hermes",
        package="hermes-agent",
        tap_client="hermes",
        fake_env={},
        home_profile="hermes",
    )
    grok = AgentSpec(
        id="grok",
        display_name="Grok Build",
        package="grok-unified",
        tap_client="grok",
        fake_env={"XAI_API_KEY": "fake"},
        home_profile="grok",
    )
    kimi_code = AgentSpec(
        id="kimi-code",
        display_name="Kimi Code",
        package="kimi-code",
        tap_client="kimi-code",
        fake_env={},
        home_profile="kimi-code",
    )
    mimo = AgentSpec(
        id="mimo",
        display_name="MiMo Code",
        package="mimo",
        tap_client="mimo",
        fake_env={},
        home_profile="mimo",
    )
    opencode = AgentSpec(
        id="opencode",
        display_name="opencode",
        package="opencode-ai",
        tap_client="opencode",
        fake_env={},
        home_profile="opencode",
    )
    omp = AgentSpec(
        id="omp",
        display_name="Oh My Pi",
        package="omp",
        tap_client="omp",
        fake_env={},
        home_profile="omp",
    )
    pi = AgentSpec(
        id="pi",
        display_name="Pi",
        package="pi",
        tap_client="pi",
        fake_env={},
        home_profile="pi",
    )

    antigravity_env = _capture_env(
        _target(antigravity, VersionInfo("1.0.0"), tmp_path), tmp_path / "bin", tmp_path / "ag"
    )
    dsh_env = _capture_env(_target(dsh, VersionInfo("0.0.1-rc.2"), tmp_path), tmp_path / "bin", tmp_path / "dsh")
    openclaw_env = _capture_env(_target(openclaw, VersionInfo("1.0.0"), tmp_path), tmp_path / "bin", tmp_path / "oc")
    hermes_env = _capture_env(_target(hermes, VersionInfo("1.0.0"), tmp_path), tmp_path / "bin", tmp_path / "hm")
    grok_env = _capture_env(_target(grok, VersionInfo("1.0.0"), tmp_path), tmp_path / "bin", tmp_path / "grok")
    kimi_code_env = _capture_env(_target(kimi_code, VersionInfo("1.0.0"), tmp_path), tmp_path / "bin", tmp_path / "kc")
    mimo_env = _capture_env(_target(mimo, VersionInfo("1.0.0"), tmp_path), tmp_path / "bin", tmp_path / "mm")
    opencode_env = _capture_env(_target(opencode, VersionInfo("1.0.0"), tmp_path), tmp_path / "bin", tmp_path / "op")
    omp_env = _capture_env(_target(omp, VersionInfo("1.0.0"), tmp_path), tmp_path / "bin", tmp_path / "omp")
    pi_env = _capture_env(_target(pi, VersionInfo("1.0.0"), tmp_path), tmp_path / "bin", tmp_path / "pi")

    agy_token = json.loads(
        (Path(antigravity_env["HOME"]) / ".gemini" / "antigravity-cli" / "antigravity-oauth-token").read_text(
            encoding="utf-8"
        )
    )
    openclaw_config = json.loads(Path(openclaw_env["OPENCLAW_CONFIG_PATH"]).read_text(encoding="utf-8"))
    kimi_code_config = (Path(kimi_code_env["KIMI_CODE_HOME"]) / "config.toml").read_text(encoding="utf-8")
    mimo_config = json.loads(Path(mimo_env["MIMOCODE_CONFIG"]).read_text(encoding="utf-8"))
    opencode_config = json.loads(Path(opencode_env["OPENCODE_CONFIG"]).read_text(encoding="utf-8"))
    omp_models = json.loads((Path(omp_env["PI_CODING_AGENT_DIR"]) / "models.json").read_text(encoding="utf-8"))
    pi_models = json.loads((Path(pi_env["PI_CODING_AGENT_DIR"]) / "models.json").read_text(encoding="utf-8"))
    assert antigravity_env["DBUS_SESSION_BUS_ADDRESS"].startswith("unix:path=" + antigravity_env["HOME"])
    assert Path(antigravity_env["XDG_RUNTIME_DIR"]).is_dir()
    assert Path(antigravity_env["XDG_RUNTIME_DIR"]).stat().st_mode & 0o777 == 0o700
    assert agy_token["auth_method"] == "consumer"
    assert agy_token["token"]["access_token"] == "phistory-fake-access-token"
    assert dsh_env["DSH_HOME"].endswith("/.dsh")
    assert dsh_env["DEEPSEEK_API_KEY"] == "fake"
    assert openclaw_config["models"]["providers"]["phistory"]["api"] == "openai-responses"
    assert "model:" in (Path(hermes_env["HERMES_HOME"]) / "config.yaml").read_text(encoding="utf-8")
    assert grok_env["GROK_HOME"].endswith(".grok")
    assert 'default_model = "kimi-code/kimi-for-coding"' in kimi_code_config
    assert kimi_code_env["KIMI_CODE_HOME"].endswith(".kimi-code")
    assert mimo_config["model"] == "openai/gpt-5.4"
    assert mimo_env["MIMOCODE_MIMO_ONLY"] == "false"
    assert opencode_config["model"] == "openai/gpt-5.4"
    assert omp_env["PI_CODING_AGENT_DIR"].endswith(".omp/agent")
    assert omp_models["providers"]["phistory"]["api"] == "openai-responses"
    assert pi_models["providers"]["phistory"]["api"] == "openai-responses"


def test_binary_version_excludes_local_diagnostics(tmp_path: Path, monkeypatch):
    target = _target(get_agent("hermes"), VersionInfo("1"), tmp_path)
    (tmp_path / "hermes").touch()
    result = CommandResult((), 0, "Hermes 1\nInstall directory: /home/private/tool\n", "")
    monkeypatch.setattr("phistory.capture.run", lambda *_args, **_kwargs: result)
    assert _binary_version(target, tmp_path) == "Hermes 1"


def test_binary_version_falls_back_to_package_version(tmp_path: Path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    executable = bin_dir / "openclaw"
    executable.write_text("#!/bin/sh\nsleep 60\n", encoding="utf-8")
    executable.chmod(executable.stat().st_mode | stat.S_IXUSR)

    def fail_version(*_args, **_kwargs):
        raise TimeoutError("version timed out")

    monkeypatch.setattr("phistory.capture.run", fail_version)
    agent = AgentSpec(
        id="openclaw",
        display_name="OpenClaw",
        package="openclaw",
        tap_client="openclaw",
        fake_env={},
    )
    target = _target(agent, VersionInfo("2026.6.11"), tmp_path)

    assert _binary_version(target, bin_dir) == "2026.6.11"


@pytest.mark.parametrize(("initial_prompt", "position"), [(True, 1), (False, 2)])
def test_terminal_handles_startup_choice_and_submits_once(tmp_path, monkeypatch, initial_prompt, position):
    agent = AgentSpec("test", "Test", "test", "test", {})
    variant = CaptureVariant(
        "default",
        "Terminal",
        driver="pty",
        pty_message="hello",
        ready_text="Ready",
        startup_choice=("Use existing", position),
    )
    target = CaptureTarget(agent, VersionInfo("1"), variant, tmp_path)
    context = CaptureRunContext(target, tmp_path / "tap", tmp_path, {"CI": "true"})
    script = """
import json, os, sys
from pathlib import Path
assert sys.stdin.isatty() and "CI" not in os.environ
selection = input("Use\\x1b[8;6Hexisting")
assert selection == ("" if len(sys.argv) > 1 else "\\x1b[B")
message = sys.argv[1] if len(sys.argv) > 1 else input("Ready")
body = {"messages": [{"role": "user", "content": message}], "tools": [{"name": "read"}]}
path = Path("tap/session/trace_000000.jsonl")
path.parent.mkdir(parents=True)
path.write_text(json.dumps({"request": {"body": body}}))
"""
    argv = [sys.executable, "-c", script]
    if initial_prompt:
        argv.append("hello")
    monkeypatch.setattr(pty, "tap_command", lambda *_: argv)
    monkeypatch.setattr(pty, "SETTLE_SECONDS", 0.5)
    monkeypatch.setattr(pty, "SUBMIT_DELAY_SECONDS", 0.05)
    monkeypatch.setattr(pty, "CAPTURE_TIMEOUT_SECONDS", 5)
    assert pty.run_pty(context).observed["surface"] == "interactive-tty"


def test_terminal_waits_for_the_user_turn_with_expected_tools(tmp_path: Path):
    trace = tmp_path / "session" / "trace_000000.jsonl"
    trace.parent.mkdir()
    body = {"system": "Agent", "messages": [{"role": "user", "content": "hello"}]}

    def matches():
        trace.write_text(json.dumps({"request": {"body": body}}) + "\n", encoding="utf-8")
        return captured_prompt(tmp_path, message="hello", required_tools=("read",))

    assert not matches()
    body["tools"] = [{"name": "title"}]
    assert not matches()
    body["tools"] = [{"name": "read"}]
    assert matches()
    body["messages"][0]["role"] = "assistant"
    assert not matches()


def test_captured_prompt_requires_a_prompt_bearing_trace(tmp_path: Path):
    tap_dir = tmp_path / ".tap" / "2026-05-22"
    tap_dir.mkdir(parents=True)
    assert not captured_prompt(tmp_path / ".tap")

    trace = tap_dir / "trace_000000.jsonl"
    trace.write_text("not json\n", encoding="utf-8")
    assert not captured_prompt(tmp_path / ".tap")

    body = {"model": "m", "system": "You are an agent.", "messages": [{"role": "user", "content": "hi"}]}
    trace.write_text(json.dumps({"request": {"body": body}}) + "\n", encoding="utf-8")
    assert captured_prompt(tmp_path / ".tap")


def test_capture_target_retries_transient_empty_trace(tmp_path: Path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    executable = bin_dir / "agent"
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(executable.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr("phistory.packages.install_agent", lambda *_args, **_kwargs: bin_dir)
    monkeypatch.setattr("phistory.drivers.oneshot.time.sleep", lambda _seconds: None)

    agent = AgentSpec(
        id="agent",
        display_name="Agent",
        package="agent",
        tap_client="agent",
        fake_env={},
    )
    target = _target(agent, VersionInfo("1.0.0"), tmp_path / "captures")
    capture_attempts = 0

    def fake_run(argv, **_kwargs):
        nonlocal capture_attempts
        if argv == [str(executable), "--version"]:
            return CommandResult(tuple(argv), 0, "agent 1.0.0\n", "")
        capture_attempts += 1
        if capture_attempts == 1:
            return CommandResult(tuple(argv), 1, "", "no valid records found in trace file")
        output_dir = Path(argv[argv.index("--output-dir") + 1])
        trace = output_dir / "2026-05-22" / "trace_000001.jsonl"
        trace.parent.mkdir(parents=True, exist_ok=True)
        trace.write_text(json.dumps({"request": {"body": _PROMPT_BODY}}) + "\n", encoding="utf-8")
        return CommandResult(tuple(argv), 0, "", "")

    monkeypatch.setattr("phistory.capture.run", fake_run)
    monkeypatch.setattr("phistory.drivers.oneshot.run", fake_run)

    result = capture_target(target, cache_dir=tmp_path / "cache", force=True)

    assert result.status == "captured"
    assert capture_attempts == 2


def test_capture_failure_removes_partial_version_dir(tmp_path: Path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_codex = bin_dir / "codex"
    fake_codex.write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
    fake_codex.chmod(fake_codex.stat().st_mode | stat.S_IXUSR)

    monkeypatch.setattr("phistory.packages.install_agent", lambda *_args, **_kwargs: bin_dir)

    agent = AgentSpec(
        id="broken-codex",
        display_name="Broken Codex",
        package="broken-codex",
        tap_client="codex",
        fake_env={"OPENAI_API_KEY": "fake"},
        default_variant=CaptureVariant("default", "Default", ("--no-yolo", "--", "exec", "hello", "--json")),
    )
    target = _target(agent, VersionInfo("1.0.0"), tmp_path / "captures")

    result = capture_target(target, cache_dir=tmp_path / "cache", force=True)

    assert result.status == "failed"
    assert not target.version_dir.exists()


def test_forced_capture_failure_preserves_existing_archive(tmp_path: Path, monkeypatch):
    agent = AgentSpec(
        id="agent",
        display_name="Agent",
        package="agent",
        tap_client="agent",
        fake_env={},
    )
    target = _target(agent, VersionInfo("1.0.0"), tmp_path / "captures")
    target.variant_dir.mkdir(parents=True)
    target.prompt_path.write_text("original prompt\n", encoding="utf-8")
    target.trace_path.write_text("original trace\n", encoding="utf-8")
    target.meta_path.write_text("original meta\n", encoding="utf-8")

    def fail_install(*_args, **_kwargs):
        raise RuntimeError("package install failed")

    monkeypatch.setattr("phistory.packages.install_agent", fail_install)

    result = capture_target(target, cache_dir=tmp_path / "cache", force=True)

    assert result.status == "failed"
    assert result.error == "package install failed"
    assert target.prompt_path.read_text(encoding="utf-8") == "original prompt\n"
    assert target.trace_path.read_text(encoding="utf-8") == "original trace\n"
    assert target.meta_path.read_text(encoding="utf-8") == "original meta\n"
    assert not list(target.root.glob(".phistory-capture-*"))


def test_capture_retries_old_claude_without_session_persistence(tmp_path: Path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_claude = bin_dir / "claude"
    fake_claude.write_text(_FAKE_OLD_CLAUDE, encoding="utf-8")
    fake_claude.chmod(fake_claude.stat().st_mode | stat.S_IXUSR)

    monkeypatch.setattr("phistory.packages.install_agent", lambda *_args, **_kwargs: bin_dir)

    agent = AgentSpec(
        id="claude-code",
        display_name="Claude Code",
        package="@anthropic-ai/claude-code",
        tap_client="claude",
        fake_env={"ANTHROPIC_API_KEY": "fake"},
        default_variant=CaptureVariant(
            "default", "Default", ("--no-yolo", "--", "--no-session-persistence", "-p", "hello")
        ),
    )
    target = _target(agent, VersionInfo("0.2.9"), tmp_path / "captures")

    result = capture_target(target, cache_dir=tmp_path / "cache", force=True)

    assert result.status == "captured"
    meta = json.loads(target.meta_path.read_text(encoding="utf-8"))
    assert "--no-session-persistence" not in meta["command"]


_FAKE_CODEX = """#!/usr/bin/env python3
import json
import re
import sys
import urllib.request

if "--version" in sys.argv:
    print("fake-codex 1.0.0")
    raise SystemExit(0)

base_url = None
for arg in sys.argv:
    match = re.search(r'base_url="([^"]+)"', arg)
    if match:
        base_url = match.group(1)
        break

if not base_url:
    print("missing base_url override", file=sys.stderr)
    raise SystemExit(2)

payload = {
    "model": "fake-model",
    "instructions": "Fake system prompt",
    "input": "hello",
    "tools": [
        {
            "type": "function",
            "name": "shell",
            "description": "run a command",
            "parameters": {"type": "object", "properties": {}},
        }
    ],
}
request = urllib.request.Request(
    base_url.rstrip("/") + "/responses",
    data=json.dumps(payload).encode("utf-8"),
    headers={"content-type": "application/json", "authorization": "Bearer fake"},
    method="POST",
)
with urllib.request.urlopen(request, timeout=10) as response:
    response.read()
"""


_FAKE_OLD_CLAUDE = """#!/usr/bin/env python3
import json
import os
import sys
import urllib.request

if "--version" in sys.argv:
    print("0.2.9 (Claude Code)")
    raise SystemExit(0)

if "--no-session-persistence" in sys.argv:
    print("error: unknown option '--no-session-persistence'", file=sys.stderr)
    raise SystemExit(1)

base_url = os.environ.get("ANTHROPIC_BASE_URL")
if not base_url:
    print("missing ANTHROPIC_BASE_URL", file=sys.stderr)
    raise SystemExit(2)

payload = {
    "model": "fake-claude",
    "messages": [{"role": "user", "content": "hello"}],
    "system": [{"type": "text", "text": "Old Claude system prompt"}],
    "tools": [],
}
request = urllib.request.Request(
    base_url.rstrip("/") + "/v1/messages",
    data=json.dumps(payload).encode("utf-8"),
    headers={"Content-Type": "application/json", "x-api-key": "fake", "anthropic-version": "2023-06-01"},
    method="POST",
)
with urllib.request.urlopen(request, timeout=10) as response:
    response.read()
"""


_PROMPT_BODY = {
    "model": "test-model",
    "system": "You are an agent.",
    "messages": [{"role": "user", "content": "hi"}],
    "tools": [{"name": "read", "description": "Read a file.", "input_schema": {"type": "object"}}],
}


def test_tap_command_always_selects_capture_only_mode(tmp_path: Path):
    """claude-tap serves dummy responses only while an export path is set; without it a
    capture would reach the real provider."""
    agent = AgentSpec(id="agent", display_name="Agent", package="agent", tap_client="claude", fake_env={})
    target = _target(agent, VersionInfo("1.0.0"), tmp_path)
    argv = tap_command(target, tmp_path / ".tap")

    assert "--export-prompt" in argv
    assert argv[argv.index("--export-prompt") + 1].startswith(str(tmp_path / ".tap"))


def test_qwen_workspace_noise_preserves_memory_paths_and_version():
    text = (
        "--- Context from: ../phistory-home-xyz/.qwen/output-language.md ---\n"
        "/tmp/phistory-home-xyz/.qwen/projects/-tmp-phistory-work-abc-abc012/memory\n"
        "Today's date is Tuesday, December 29, 2026.\n"
        "Qwen Code version: 0.34.0"
    )
    assert sanitize(text) == (
        "--- Context from: $PHISTORY_HOME/.qwen/output-language.md ---\n"
        "$PHISTORY_HOME/.qwen/projects/$PHISTORY_PROJECT/memory\n"
        "Today's date is $PHISTORY_DATE.\n"
        "Qwen Code version: 0.34.0"
    )
