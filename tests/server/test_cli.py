"""The command: flags, safe defaults and refusals."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from munim import cli
from munim.constants import DEFAULT_TALLY_URL, STATE_DIR_ENV
from munim.server import loopback_host


def _settings(argv: list[str]) -> Any:
    return cli.settings_from(cli.cli_parser().parse_args(argv))


def test_help_exits_zero_through_the_module() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "munim.cli", "--help"], capture_output=True, text=True, timeout=60, check=False
    )
    assert done.returncode == 0
    assert "--privacy" in done.stdout and "--transport" in done.stdout


def test_version_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--version"])
    assert exit_info.value.code == 0
    assert "munim-mcp" in capsys.readouterr().out


def test_defaults_are_safe(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(STATE_DIR_ENV, str(tmp_path / "env-state"))
    args = cli.cli_parser().parse_args([])
    assert (args.transport, args.host, args.privacy) == ("stdio", "127.0.0.1", "masked")
    settings = cli.settings_from(args)
    assert settings.privacy == "masked"
    assert settings.allow_tally is False
    assert settings.tally_url == DEFAULT_TALLY_URL
    assert settings.state_dir == (tmp_path / "env-state").resolve()


def test_state_dir_flag_wins_then_env_then_platform(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(STATE_DIR_ENV, str(tmp_path / "env"))
    assert _settings(["--state-dir", str(tmp_path / "flag")]).state_dir == (tmp_path / "flag").resolve()
    monkeypatch.delenv(STATE_DIR_ENV)
    assert _settings([]).state_dir.name == "munim"


def test_parser_default_does_not_depend_on_the_machine() -> None:
    assert cli.cli_parser().parse_args([]).state_dir is None


def test_books_roots_repeat(tmp_path: Path) -> None:
    settings = _settings(["--books-root", str(tmp_path / "a"), "--books-root", str(tmp_path / "b")])
    assert settings.books_roots == ((tmp_path / "a").resolve(), (tmp_path / "b").resolve())


@pytest.mark.parametrize(
    "url",
    [
        "http://10.0.0.5:9000",
        "http://tally.example.com:9000",
        "file:///etc/passwd",
        "https://127.0.0.1:9000",
        "http://user:pw@127.0.0.1:9000",
        "127.0.0.1:9000",
    ],
)
def test_tally_url_must_be_loopback_http(url: str) -> None:
    with pytest.raises(ValueError, match="tally-url"):
        cli.check_tally_url(url, allow_remote=False)


@pytest.mark.parametrize("url", ["http://127.0.0.1:9000", "http://localhost:9000", "http://[::1]:9000"])
def test_loopback_tally_urls_pass(url: str) -> None:
    assert cli.check_tally_url(url, allow_remote=False) == url


def test_remote_tally_needs_the_second_flag() -> None:
    assert _settings(["--tally-url", "http://10.0.0.5:9000", "--allow-remote-tally"]).tally_url.startswith(
        "http://10."
    )
    with pytest.raises(ValueError, match="user name"):
        cli.check_tally_url("http://a:b@10.0.0.5:9000", allow_remote=True)


def test_bad_tally_url_exits_with_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--tally-url", "http://evil.example.com"])
    assert exit_info.value.code == 2
    assert "tally-url" in capsys.readouterr().err


ALL_INTERFACES = "0.0.0.0"  # noqa: S104 - the address under test is refused


@pytest.mark.parametrize("host", [ALL_INTERFACES, "192.168.1.4", "::", "example.com", "10.0.0.1"])
def test_http_refuses_a_non_loopback_host(host: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--transport", "http", "--host", host])
    assert exit_info.value.code == 2
    with pytest.raises(ValueError, match=r"loopback|IP address"):
        loopback_host(host)


def test_http_refuses_a_bad_port(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--transport", "http", "--port", "0"])
    assert exit_info.value.code == 2
    assert "--port" in capsys.readouterr().err


def test_port_is_not_checked_for_stdio(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[str] = []
    monkeypatch.setattr(cli.anyio, "run", lambda fn, server: calls.append("stdio"))
    cli.main(["--state-dir", str(tmp_path), "--port", "0"])
    assert calls == ["stdio"]


def test_masked_text_flag(tmp_path: Path) -> None:
    assert _settings(["--state-dir", str(tmp_path)]).masked_text == "withhold"
    assert _settings(["--state-dir", str(tmp_path), "--masked-text", "scrub"]).masked_text == "scrub"


def test_relative_state_dir_is_resolved(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    assert _settings(["--state-dir", "rel"]).state_dir == (tmp_path / "rel").resolve()
    monkeypatch.setenv("MUNIM_STATE_DIR", "envrel")
    assert _settings([]).state_dir == (tmp_path / "envrel").resolve()


@pytest.mark.parametrize(
    ("host", "bind"), [("localhost", "127.0.0.1"), ("127.0.0.2", "127.0.0.2"), ("::1", "::1")]
)
def test_loopback_hosts_pass(host: str, bind: str) -> None:
    assert loopback_host(host) == bind


def test_main_serves_stdio_and_http(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[Any] = []
    monkeypatch.setattr(cli.anyio, "run", lambda fn, server: calls.append(("stdio", server)))
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: calls.append(("http", kw)))
    cli.main(["--state-dir", str(tmp_path)])
    cli.main(["--state-dir", str(tmp_path), "--transport", "http", "--host", "localhost", "--port", "9123"])
    assert calls[0][0] == "stdio"
    assert calls[1] == (
        "http",
        {
            "host": "127.0.0.1",
            "port": 9123,
            "log_level": "warning",
            "access_log": False,
            "limit_concurrency": cli.HTTP_CONCURRENCY,
            "timeout_keep_alive": cli.HTTP_KEEP_ALIVE_SECONDS,
        },
    )


def test_stdio_prints_nothing_but_protocol(tmp_path: Path) -> None:
    """Start the real command on stdio, close stdin at once: stdout must stay empty."""
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "munim.cli", "--state-dir", str(tmp_path)],
        input="",
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout == ""
