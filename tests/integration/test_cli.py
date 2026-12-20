from pathlib import Path

from typer.testing import CliRunner

from sads.cli import app

runner = CliRunner()


def test_init_is_idempotent_and_health_passes(isolated_env: Path) -> None:
    for _ in range(2):
        result = runner.invoke(app, ["init"])
        assert result.exit_code == 0, result.output
    assert (isolated_env / "sads.db").is_file()
    assert (isolated_env / "config" / "api_token").is_file()
    # init must never print the secret itself
    assert (isolated_env / "config" / "api_token").read_text() not in result.output

    health = runner.invoke(app, ["health"])
    assert health.exit_code == 0, health.output
    assert health.output.strip().endswith("ok")


def test_health_fails_cleanly_before_init(isolated_env: Path) -> None:
    result = runner.invoke(app, ["health"])
    assert result.exit_code == 1
    assert "sads init" in result.output
    assert not (isolated_env / "sads.db").exists()  # health must not create the database


def test_health_reports_outdated_schema(isolated_env: Path) -> None:
    from sads.db.session import create_db_engine

    isolated_env.mkdir(parents=True)
    create_db_engine(f"sqlite:///{(isolated_env / 'sads.db').as_posix()}").connect().close()
    result = runner.invoke(app, ["health"])
    assert result.exit_code == 1
    assert "sads db upgrade" in result.output


def test_token_show_prints_stored_token(isolated_env: Path) -> None:
    runner.invoke(app, ["init"])
    shown = runner.invoke(app, ["token", "show"]).output.strip()
    assert shown == (isolated_env / "config" / "api_token").read_text().strip()


def test_serve_refuses_non_loopback_without_flag() -> None:
    result = runner.invoke(app, ["serve", "--host", "0.0.0.0"])  # noqa: S104
    assert result.exit_code == 2
    assert "refusing" in result.output
