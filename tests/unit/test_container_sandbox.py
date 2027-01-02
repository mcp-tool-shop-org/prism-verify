"""Tests for the containerized labeler: argv isolation, exit mapping, timeout, route-by-libs.

The docker subprocess is INJECTED (a fake ``runner``), so these need no real Docker; the stdlib
fallback paths exercise the real in-process sandbox.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from prism.eval.container_sandbox import (
    docker_available,
    label_candidate,
    run_candidate_in_container,
    signature_candidate,
)
from prism.eval.familygen import ProblemSpec


class _Runner:
    """A subprocess.run stand-in that records argv and fakes docker version/run/kill outcomes."""

    def __init__(self, *, run_rc: int = 0, stderr: bytes = b"", run_timeout: bool = False) -> None:
        self.calls: list[list[str]] = []
        self.run_rc = run_rc
        self.stderr = stderr
        self.run_timeout = run_timeout

    def __call__(self, argv, **kwargs):  # type: ignore[no-untyped-def]
        self.calls.append(list(argv))
        sub = argv[1] if len(argv) > 1 else ""
        if sub == "run":
            if self.run_timeout:
                raise subprocess.TimeoutExpired(cmd=argv, timeout=kwargs.get("timeout"))
            return subprocess.CompletedProcess(argv, self.run_rc, b"", self.stderr)
        return subprocess.CompletedProcess(argv, 0, b"", b"")  # version / kill


def _run_argv(runner: _Runner) -> list[str]:
    return next(c for c in runner.calls if len(c) > 1 and c[1] == "run")


def test_docker_available() -> None:
    assert docker_available(runner=_Runner()) is True

    def _boom(*_a, **_k):  # type: ignore[no-untyped-def]
        raise OSError("no docker")

    assert docker_available(runner=_boom) is False


def test_container_argv_is_isolated_and_passes_on_rc0() -> None:
    r = _Runner(run_rc=0)
    out = run_candidate_in_container("x = 1", "def check(c): pass", "x", runner=r, image="img:test")
    assert out.passed is True
    argv = _run_argv(r)
    assert "--network" in argv and "none" in argv
    assert "--cap-drop=ALL" in argv
    assert "--security-opt=no-new-privileges" in argv
    assert argv[argv.index("--user") + 1] == "10001:10001"
    assert "--read-only" in argv
    tmpfs = argv[argv.index("--tmpfs") + 1]
    assert tmpfs == "/tmp:rw,noexec,nosuid,nodev,size=64m"
    assert ",exec" not in tmpfs
    assert any(a == "--memory" for a in argv)
    assert any(a == "--pids-limit" for a in argv)
    assert "img:test" in argv
    assert argv[-3:] == ["img:test", "python", "/work/runner.py"]


def test_container_exit_mapping() -> None:
    fail = run_candidate_in_container("x", "y", "e", runner=_Runner(run_rc=1))
    assert fail.status == "fail" and fail.is_buggy is True
    err = run_candidate_in_container("x", "y", "e", runner=_Runner(run_rc=2, stderr=b"Boom"))
    assert err.status == "error" and err.is_buggy is True


def test_container_timeout_kills_removes_and_labels() -> None:
    r = _Runner(run_timeout=True)
    out = run_candidate_in_container("x", "y", "e", runner=r)
    assert out.status == "timeout"
    assert any(len(c) > 1 and c[1] == "kill" for c in r.calls)
    assert any(len(c) > 2 and c[1:3] == ["rm", "-f"] for c in r.calls)


def test_container_timeout_still_runs_rm_if_kill_errors() -> None:
    calls: list[list[str]] = []

    def flaky_cleanup(argv, **kwargs):  # type: ignore[no-untyped-def]
        calls.append(list(argv))
        sub = argv[1] if len(argv) > 1 else ""
        if sub == "run":
            raise subprocess.TimeoutExpired(cmd=argv, timeout=kwargs.get("timeout"))
        if sub == "kill":
            raise OSError("container already exited")
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    out = run_candidate_in_container("x", "y", "e", runner=flaky_cleanup)
    assert out.status == "timeout"
    assert [c[1] for c in calls] == ["run", "kill", "rm"]


def test_router_uses_container_for_lib_problems() -> None:
    spec = ProblemSpec(
        id="p", intent="i", entry_point="x", test_code="def check(c): pass", libs=("numpy",)
    )
    r = _Runner(run_rc=0)
    out = label_candidate("x = 1", spec, runner=r, container_check=lambda **_k: True)
    assert out.passed is True
    assert any(len(c) > 1 and c[1] == "run" for c in r.calls)  # went through the container


def test_router_stdlib_problem_uses_in_process_sandbox() -> None:
    spec = ProblemSpec(
        id="p", intent="i", entry_point="f",
        test_code="def check(candidate):\n    assert candidate(2) == 4\n",
    )
    r = _Runner(run_rc=0)
    # libs=() -> no container even though container_check would say yes; runs the real sandbox
    out = label_candidate(
        "def f(x):\n    return x * 2\n", spec, runner=r, container_check=lambda **_k: True
    )
    assert out.passed is True
    assert r.calls == []  # never touched docker


@pytest.mark.parametrize("route", [label_candidate, signature_candidate])
@pytest.mark.parametrize("force", [True, False])
def test_container_required(route, force):
    spec = ProblemSpec(
        id="p", intent="i", entry_point="g",
        test_code="def check(candidate):\n    assert candidate() == 1\n",
        libs=() if force else ("numpy",),
    )

    def missing(argv, **kwargs):
        assert argv == ["docker", "image", "inspect", "local:required"]
        return subprocess.CompletedProcess(argv, 1, b"", b"missing")

    with pytest.raises(RuntimeError, match="local:required"):
        route("def g(): return 1", spec, force_container=force,
              runner=missing, image="local:required")


@pytest.mark.parametrize("route", [label_candidate, signature_candidate])
def test_readable_mount_and_startup_failure(route):
    spec = ProblemSpec(id="p", intent="i", entry_point="x", test_code="def check(c): pass")

    def inspect_mount(argv, **kwargs):
        assert "--pull=never" in argv
        volume = argv[argv.index("-v") + 1]
        assert volume.endswith(":/work:ro")
        work = Path(volume.removesuffix(":/work:ro"))
        assert (work / "runner.py").is_file()
        if sys.platform != "win32":
            assert work.parent.stat().st_mode & 0o077 == 0
            assert work.stat().st_mode & 0o005 == 5
            assert all(item.stat().st_mode & 0o004 for item in work.iterdir())
        return subprocess.CompletedProcess(argv, 125, b"", b"startup failed")

    with pytest.raises(RuntimeError, match="failed to start"):
        route("x = 1", spec, force_container=True,
              runner=inspect_mount, container_check=lambda **k: True)
