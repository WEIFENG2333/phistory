from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

from claude_tap.bootstrap import BootstrapResponses

from phistory import packages
from phistory.drivers import CaptureRunContext, run_capture
from phistory.drivers.common import bootstrap_path
from phistory.models import CaptureResult, CaptureTarget
from phistory.packages import agent_executable
from phistory.prompt import read_records, render_archive_markdown, snapshot_from_trace
from phistory.sanitize import sanitize
from phistory.storage import copy_trace, is_captured, latest_trace, prepare_version_dir, remove_if_exists, write_meta
from phistory.subprocesses import run

_CODEX_MEMORY_SUMMARY = "This is a synthetic memory summary for the Phistory capture."


def capture_target(
    target: CaptureTarget,
    *,
    cache_dir: Path,
    force: bool = False,
    keep_tap: bool = False,
) -> CaptureResult:
    if is_captured(target) and not force:
        return CaptureResult(
            target.agent.id,
            target.version.version,
            target.variant.id,
            "skipped",
            target.prompt_path,
            target.trace_path,
            target.meta_path,
        )

    staging_root: Path | None = None
    working_target = target
    if force and target.variant_dir.exists():
        target.root.mkdir(parents=True, exist_ok=True)
        staging_root = Path(mkdtemp(prefix=".phistory-capture-", dir=target.root))
        working_target = CaptureTarget(target.agent, target.version, target.variant, staging_root)

    started = time.time()
    prepare_version_dir(working_target)
    install_dir = (cache_dir / "installs" / target.agent.id / target.version.version).resolve()
    variant_dir = working_target.variant_dir.resolve()
    prompt_path = working_target.prompt_path.resolve()
    tap_output_dir = (variant_dir / ".tap").resolve()

    try:
        bin_dir = packages.install_agent(target.agent, target.version, install_dir)
        binary_version = _binary_version(target, bin_dir)
        if target.version.sha256 and (binary_version or "").split()[:2] != [target.agent.id, target.version.version]:
            raise ValueError(f"downloaded binary reports {binary_version!r}, expected {target.version.version}")
        with (
            TemporaryDirectory(prefix="phistory-home-", ignore_cleanup_errors=True) as home_dir,
            TemporaryDirectory(prefix="phistory-work-", ignore_cleanup_errors=True) as work_dir,
        ):
            env = _capture_env(working_target, bin_dir, Path(home_dir), Path(work_dir))
            env["PWD"] = str(Path(work_dir))
            execution = run_capture(
                CaptureRunContext(
                    target=working_target,
                    tap_output_dir=tap_output_dir,
                    work_dir=Path(work_dir),
                    env=env,
                )
            )
            argv = list(execution.result.argv)
            result = execution.result
        if not working_target.trace_path.exists():
            try:
                copy_trace(latest_trace(tap_output_dir), working_target)
            except RuntimeError as exc:
                detail = (result.stderr or result.stdout).strip()[-4000:]
                raise RuntimeError(f"capture produced no trace ({result.returncode}): {exc}\n{detail}") from exc
        try:
            snapshot = snapshot_from_trace(working_target.trace_path)
            if target.variant.dimensions.get("memory") == "synthetic" and not any(
                block.kind == "developer message" and _CODEX_MEMORY_SUMMARY in block.text for block in snapshot.system
            ):
                raise ValueError("Codex did not include the synthetic memory in its developer instructions")
            missing = set(target.variant.required_tools) - {tool.name for tool in snapshot.tools}
            if missing:
                raise ValueError(
                    f"capture did not activate {target.variant.id}: missing tools {', '.join(sorted(missing))}"
                )
            environment = _capture_environment(working_target)
            prompt_path.write_text(render_archive_markdown(working_target.trace_path), encoding="utf-8")
        except ValueError as exc:
            detail = (result.stderr or result.stdout).strip()[-4000:]
            raise RuntimeError(f"capture command failed ({result.returncode}): {exc}\n{detail}") from exc
        write_meta(
            working_target,
            {
                "agent_id": target.agent.id,
                "agent": target.agent.display_name,
                "package": target.agent.package,
                **({"sha256": target.version.sha256} if target.version.sha256 else {}),
                "version": target.version.version,
                "variant": {
                    "id": target.variant.id,
                    "label": target.variant.label,
                    "dimensions": target.variant.dimensions,
                },
                "requested": target.variant.dimensions,
                "observed": {**snapshot.observation, **execution.observed},
                **({"capture_environment": environment} if environment else {}),
                "published_at": target.version.published_at,
                "tarball_url": target.version.tarball_url,
                "binary_version": binary_version,
                "captured_at": _iso_now(),
                "tap_client": target.agent.tap_client,
                "target": "claude-tap capture-only",
                "client_exit_code": result.returncode,
                "duration_seconds": round(time.time() - started, 3),
                "command": [sanitize(part) for part in _portable_command(argv, variant_dir)],
            },
        )
        if not keep_tap:
            remove_if_exists(tap_output_dir)
        if staging_root is not None:
            _promote_staged_capture(working_target.variant_dir, target.variant_dir, staging_root)
        return CaptureResult(
            target.agent.id,
            target.version.version,
            target.variant.id,
            "captured",
            target.prompt_path,
            target.trace_path,
            target.meta_path,
        )
    except Exception as exc:
        if not keep_tap:
            remove_if_exists(working_target.variant_dir)
            if staging_root is not None:
                remove_if_exists(staging_root)
            else:
                _remove_empty_capture_parents(working_target)
        elif staging_root is not None:
            exc = RuntimeError(f"{exc}\nfailed capture kept under {staging_root}")
        return CaptureResult(target.agent.id, target.version.version, target.variant.id, "failed", error=str(exc))


def _remove_empty_capture_parents(target: CaptureTarget) -> None:
    for path in (target.variant_dir.parent, target.version_dir, target.version_dir.parent):
        try:
            path.rmdir()
        except OSError:
            break


def _promote_staged_capture(staged: Path, destination: Path, staging_root: Path) -> None:
    backup = staging_root / "previous"
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        destination.rename(backup)
    try:
        staged.rename(destination)
    except Exception:
        if backup.exists():
            backup.rename(destination)
        raise
    remove_if_exists(backup)
    remove_if_exists(staging_root)


def _capture_env(
    target: CaptureTarget, bin_dir: Path, home_dir: Path | None = None, work_dir: Path | None = None
) -> dict[str, str]:
    home = home_dir or target.version_dir / ".home"
    for path in (home, home / ".config", home / ".cache", home / ".local" / "share", home / ".codex", home / ".claude"):
        path.mkdir(parents=True, exist_ok=True)
    if target.agent.fake_chatgpt_auth:
        _write_fake_chatgpt_auth(home)
        if target.variant.dimensions.get("memory") == "synthetic":
            codex_home = home / ".codex"
            (codex_home / "config.toml").write_text("[features]\nmemories = true\n", encoding="utf-8")
            memories = codex_home / "memories"
            memories.mkdir(exist_ok=True)
            (memories / "memory_summary.md").write_text(_CODEX_MEMORY_SUMMARY + "\n", encoding="utf-8")
    if target.agent.home_profile == "claude":
        _write_claude_config(home, work_dir, code_mode=target.variant.dimensions.get("mode") == "code")
    if target.agent.home_profile == "antigravity":
        _write_antigravity_config(home)
    if target.agent.home_profile == "hermes":
        _write_hermes_config(home)
    if target.agent.home_profile == "kimi":
        _write_kimi_config(home)
    if target.agent.home_profile == "kimi-code":
        _write_kimi_code_config(home)
    if target.agent.home_profile == "mimo":
        _write_mimo_config(home)
    if target.agent.home_profile == "omp":
        _write_omp_config(home)
    if target.agent.home_profile == "openclaw":
        _write_openclaw_config(home)
    if target.agent.home_profile == "opencode":
        _write_opencode_config(home)
    if target.agent.home_profile == "pi":
        _write_pi_config(home)
    (home / ".runtime").mkdir(mode=0o700, exist_ok=True)
    env = {
        **target.agent.fake_env,
        **target.agent.extra_env,
        **target.variant.extra_env,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "XDG_DATA_HOME": str(home / ".local" / "share"),
        "CODEX_HOME": str(home / ".codex"),
        "CLAUDE_CONFIG_DIR": str(home / ".claude"),
        "DBUS_SESSION_BUS_ADDRESS": "unix:path=" + str(home / ".dbus-unavailable"),
        "XDG_RUNTIME_DIR": str(home / ".runtime"),
        "CI": "true",
        "GITHUB_ACTIONS": "true",
        "TZ": "Etc/UTC",
    }
    if target.agent.home_profile == "hermes":
        env["HERMES_HOME"] = str(home / ".hermes")
    if target.agent.home_profile == "dsh":
        env["DSH_HOME"] = str(home / ".dsh")
    if target.agent.home_profile == "grok":
        grok_home = home / ".grok"
        grok_home.mkdir(parents=True, exist_ok=True)
        env["GROK_HOME"] = str(grok_home)
    if target.agent.home_profile == "kimi":
        env["KIMI_SHARE_DIR"] = str(home / ".kimi")
    if target.agent.home_profile == "kimi-code":
        env["KIMI_CODE_HOME"] = str(home / ".kimi-code")
    if target.agent.home_profile == "mimo":
        env.update(
            {
                "MIMOCODE_CONFIG": str(home / ".config" / "mimocode" / "mimocode.json"),
                "MIMOCODE_MIMO_ONLY": "false",
            }
        )
    if target.agent.home_profile == "openclaw":
        env.update(
            {
                "OPENCLAW_STATE_DIR": str(home / ".openclaw"),
                "OPENCLAW_CONFIG_PATH": str(home / ".openclaw" / "openclaw.json"),
            }
        )
    if target.agent.home_profile == "opencode":
        env["OPENCODE_CONFIG"] = str(home / ".config" / "opencode" / "opencode.json")
    if target.agent.home_profile == "pi":
        env["PI_CODING_AGENT_DIR"] = str(home / ".pi" / "agent")
    if target.agent.home_profile == "omp":
        env["PI_CODING_AGENT_DIR"] = str(home / ".omp" / "agent")
    if target.agent.fake_chatgpt_auth:
        env.update({"OPENAI_API_KEY": "", "CODEX_API_KEY": "", "CODEX_ACCESS_TOKEN": ""})
    return env


def _write_fake_chatgpt_auth(home: Path) -> None:
    codex_home = home / ".codex"
    codex_home.mkdir(parents=True, exist_ok=True)
    auth = {
        "auth_mode": "chatgpt",
        "tokens": {
            "id_token": _fake_chatgpt_jwt(),
            "access_token": "phistory-fake-access-token",
            "refresh_token": "phistory-fake-refresh-token",
            "account_id": "phistory-account",
        },
        "last_refresh": "2026-01-01T00:00:00Z",
    }
    (codex_home / "auth.json").write_text(json.dumps(auth, separators=(",", ":")), encoding="utf-8")


def _write_openclaw_config(home: Path) -> None:
    state_dir = home / ".openclaw"
    state_dir.mkdir(parents=True, exist_ok=True)
    config = {
        "agents": {
            "defaults": {
                "workspace": str(state_dir / "workspace"),
                "model": {"primary": "phistory/phistory-dummy"},
            }
        },
        "models": {
            "providers": {
                "phistory": {
                    "api": "openai-responses",
                    "baseUrl": "http://127.0.0.1:9/v1",
                    "apiKey": "phistory-fake-api-key",
                    "models": [{"id": "phistory-dummy", "name": "Phistory Dummy"}],
                }
            }
        },
    }
    (state_dir / "openclaw.json").write_text(json.dumps(config, indent=2), encoding="utf-8")


def _write_claude_config(home: Path, work_dir: Path | None, *, code_mode: bool = False) -> None:
    """Pre-answer first-run gates so an interactive session reaches the prompt."""
    api_key = os.environ.get("ANTHROPIC_API_KEY", "fake")
    config = {
        "hasCompletedOnboarding": True,
        "installMethod": "npm",
        "autoUpdates": False,
        "numStartups": 5,
        "theme": "dark",
        "customApiKeyResponses": {"approved": [api_key[-20:]], "rejected": []},
        "userID": "0" * 64,
        "firstStartTime": "2026-01-01T00:00:00.000Z",
        "projects": {
            str(work_dir or home): {
                "allowedTools": [],
                "history": [],
                "mcpServers": {},
                "enabledMcpjsonServers": [],
                "disabledMcpjsonServers": [],
                "hasTrustDialogAccepted": True,
                "hasClaudeMdExternalIncludesApproved": True,
                "hasClaudeMdExternalIncludesWarningShown": True,
            }
        },
    }
    if code_mode:
        config.update(codeModeCaveatsAcceptedV1=True, codeModeAutoModeCaveatAcceptedV1=True)
    payload = json.dumps(config, indent=2)
    for path in (home / ".claude.json", home / ".claude" / ".claude.json"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload, encoding="utf-8")


def _write_antigravity_config(home: Path) -> None:
    agy_home = home / ".gemini" / "antigravity-cli"
    agy_home.mkdir(parents=True, exist_ok=True)
    token = {
        "auth_method": "consumer",
        "token": {
            "access_token": "phistory-fake-access-token",
            "token_type": "Bearer",
            "refresh_token": "phistory-fake-refresh-token",
            "expiry": "2099-01-01T00:00:00Z",
            "is_gcp_tos": False,
        },
    }
    (agy_home / "antigravity-oauth-token").write_text(json.dumps(token, separators=(",", ":")), encoding="utf-8")


def _write_hermes_config(home: Path) -> None:
    hermes_home = home / ".hermes"
    hermes_home.mkdir(parents=True, exist_ok=True)
    (hermes_home / "config.yaml").write_text(
        "\n".join(
            [
                "model:",
                "  provider: openrouter",
                "  default: phistory-dummy",
                "agent:",
                "  max_turns: 1",
                "display:",
                "  streaming: false",
                "  persistent_output: false",
                "",
            ]
        ),
        encoding="utf-8",
    )


def _write_kimi_config(home: Path) -> None:
    kimi_home = home / ".kimi"
    kimi_home.mkdir(parents=True, exist_ok=True)
    (kimi_home / "config.toml").write_text(
        "\n".join(
            [
                'default_model = "phistory-dummy"',
                "default_yolo = true",
                "skip_afk_prompt_injection = true",
                "",
                "[providers.phistory]",
                'type = "openai_responses"',
                'base_url = "https://api.openai.com/v1"',
                'api_key = "phistory-fake-api-key"',
                "",
                "[models.phistory-dummy]",
                'provider = "phistory"',
                'model = "gpt-4.1"',
                "max_context_size = 200000",
                "",
            ]
        ),
        encoding="utf-8",
    )


def _write_kimi_code_config(home: Path) -> None:
    kimi_home = home / ".kimi-code"
    kimi_home.mkdir(parents=True, exist_ok=True)
    (kimi_home / ".skip-migration-from-kimi-cli").write_text("", encoding="utf-8")
    (kimi_home / "config.toml").write_text(
        "\n".join(
            [
                'default_model = "kimi-code/kimi-for-coding"',
                "",
                '[providers."phistory"]',
                'type = "kimi"',
                'base_url = "https://api.kimi.com/coding/v1"',
                'api_key = "phistory-fake-api-key"',
                "",
                '[models."kimi-code/kimi-for-coding"]',
                'provider = "phistory"',
                'model = "kimi-for-coding"',
                "max_context_size = 262144",
                "",
            ]
        ),
        encoding="utf-8",
    )


def _write_mimo_config(home: Path) -> None:
    config_dir = home / ".config" / "mimocode"
    config_dir.mkdir(parents=True, exist_ok=True)
    config = {
        "$schema": "https://mimo.xiaomi.com/mimocode/config.json",
        "model": "openai/gpt-4.1",
        "provider": {
            "openai": {
                "options": {
                    "apiKey": "phistory-fake-api-key",
                }
            }
        },
    }
    (config_dir / "mimocode.json").write_text(json.dumps(config, indent=2), encoding="utf-8")


def _write_opencode_config(home: Path) -> None:
    config_dir = home / ".config" / "opencode"
    config_dir.mkdir(parents=True, exist_ok=True)
    config = {
        "$schema": "https://opencode.ai/config.json",
        "model": "openai/gpt-4.1",
        "provider": {
            "openai": {
                "options": {
                    "apiKey": "phistory-fake-api-key",
                }
            }
        },
    }
    (config_dir / "opencode.json").write_text(json.dumps(config, indent=2), encoding="utf-8")


def _write_pi_config(home: Path) -> None:
    pi_home = home / ".pi" / "agent"
    pi_home.mkdir(parents=True, exist_ok=True)
    models = {
        "providers": {
            "phistory": {
                "api": "openai-responses",
                "baseUrl": "https://api.openai.com/v1",
                "apiKey": "phistory-fake-api-key",
                "models": [{"id": "gpt-4.1", "name": "gpt-4.1"}],
            }
        }
    }
    (pi_home / "models.json").write_text(json.dumps(models, indent=2), encoding="utf-8")
    (pi_home / "settings.json").write_text(
        json.dumps({"defaultProvider": "phistory"}, indent=2),
        encoding="utf-8",
    )


def _write_omp_config(home: Path) -> None:
    omp_home = home / ".omp" / "agent"
    omp_home.mkdir(parents=True, exist_ok=True)
    models = {
        "providers": {
            "phistory": {
                "api": "openai-responses",
                "baseUrl": "https://api.openai.com/v1",
                "apiKey": "phistory-fake-api-key",
                "models": [
                    {
                        "id": "gpt-4.1",
                        "name": "gpt-4.1",
                        "contextWindow": 200000,
                        "maxTokens": 32768,
                    }
                ],
            }
        }
    }
    (omp_home / "models.json").write_text(json.dumps(models, indent=2), encoding="utf-8")
    (omp_home / "settings.json").write_text(
        json.dumps({"defaultProvider": "phistory", "defaultModelId": "gpt-4.1"}, indent=2),
        encoding="utf-8",
    )


def _fake_chatgpt_jwt() -> str:
    header = {"alg": "none", "typ": "JWT"}
    payload = {
        "exp": 4102444800,
        "email": "phistory@example.invalid",
        "https://api.openai.com/auth": {
            "chatgpt_plan_type": "plus",
            "chatgpt_user_id": "phistory-user",
            "chatgpt_account_id": "phistory-account",
            "chatgpt_account_is_fedramp": False,
        },
    }
    return f"{_b64url_json(header)}.{_b64url_json(payload)}.phistory-signature"


def _b64url_json(value: dict) -> str:
    raw = json.dumps(value, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _binary_version(target: CaptureTarget, bin_dir: Path) -> str | None:
    executable = bin_dir / agent_executable(target.agent)
    if not executable.exists():
        return None
    with TemporaryDirectory(prefix="phistory-version-home-") as home_dir:
        try:
            env = _capture_env(target, bin_dir, Path(home_dir))
            result = run([str(executable), "--version"], env=env, timeout=30, check=False)
        except Exception:
            return target.version.version
    text = (result.stdout or result.stderr).strip()
    return text or None


def _portable_command(argv: list[str], version_dir: Path) -> list[str]:
    out: list[str] = []
    for index, arg in enumerate(argv):
        if index == 0:
            out.append("python")
            continue
        path = Path(arg)
        if path.is_absolute():
            try:
                out.append(path.relative_to(version_dir).as_posix())
                continue
            except ValueError:
                pass
        out.append(arg)
    return out


def _iso_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _capture_environment(target: CaptureTarget) -> dict | None:
    path = bootstrap_path(target)
    if path is None:
        return None
    expected = BootstrapResponses.load(path).provenance()
    records = read_records(target.trace_path)
    if not records or any(record.get("capture_environment") != expected for record in records):
        raise ValueError("capture is missing the requested bootstrap provenance")
    return expected
