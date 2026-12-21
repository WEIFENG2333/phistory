from __future__ import annotations

import time

from phistory.drivers import CaptureExecution, CaptureRunContext
from phistory.drivers.common import captured_prompt, tap_command
from phistory.storage import remove_if_exists
from phistory.subprocesses import run

CAPTURE_TIMEOUT_SECONDS = 1800


def run_oneshot(context: CaptureRunContext) -> CaptureExecution:
    argv = tap_command(context.target, context.tap_output_dir)
    env = context.env
    result = _run(argv, context, env)
    if _needs_claude_session_persistence_retry(context, result):
        _reset_output(context)
        argv = _without_arg(argv, "--no-session-persistence")
        result = _run(argv, context, env)
    for _ in range(2):
        if captured_prompt(context.tap_output_dir):
            break
        _reset_output(context)
        time.sleep(1)
        result = _run(argv, context, env)
    return CaptureExecution(result)


def _run(argv: list[str], context: CaptureRunContext, env: dict[str, str]):
    return run(
        argv,
        cwd=context.work_dir,
        env=env,
        timeout=CAPTURE_TIMEOUT_SECONDS,
        check=False,
    )


def _reset_output(context: CaptureRunContext) -> None:
    remove_if_exists(context.tap_output_dir)


def _needs_claude_session_persistence_retry(context: CaptureRunContext, result) -> bool:
    if context.target.agent.id != "claude-code" or result.returncode == 0:
        return False
    output = f"{result.stderr}\n{result.stdout}"
    return "unknown option '--no-session-persistence'" in output


def _without_arg(argv: list[str], value: str) -> list[str]:
    return [arg for arg in argv if arg != value]
