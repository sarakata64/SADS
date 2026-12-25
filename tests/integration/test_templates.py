from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from sads.core.errors import ConfigurationError
from sads.projects.config import load_project_config
from sads.projects.templates import (
    TEMPLATES_DIR,
    get_template,
    init_project,
    list_templates,
    render_template,
)
from sads.vcs.git import run_git


@pytest.fixture(autouse=True)
def git_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    """Commits need an identity; give one through the environment, never git config."""
    for key, value in {
        "GIT_AUTHOR_NAME": "Template Test",
        "GIT_AUTHOR_EMAIL": "template@example.invalid",
        "GIT_COMMITTER_NAME": "Template Test",
        "GIT_COMMITTER_EMAIL": "template@example.invalid",
    }.items():
        monkeypatch.setenv(key, value)


def test_shipped_templates_are_listed() -> None:
    names = [t.name for t in list_templates()]
    assert names == ["cpp-cmake", "python-package", "static-web"]
    assert all(t.description for t in list_templates())


@pytest.mark.parametrize("template", ["static-web", "python-package", "cpp-cmake"])
def test_every_template_renders_a_valid_config(tmp_path: Path, template: str) -> None:
    files = render_template(
        get_template(template),
        tmp_path,
        name="my-site",
        description='Showcase for "Atelier Lumière": a photo studio.',
    )
    text = "".join((tmp_path / f).read_text(encoding="utf-8") for f in files)
    assert "{{" not in text and "{{" not in "".join(f.as_posix() for f in files)
    config = load_project_config(tmp_path)
    assert config is not None and config.name == "my-site"
    assert config.description == 'Showcase for "Atelier Lumière": a photo studio.'
    assert config.gates


def test_python_package_names_its_package(tmp_path: Path) -> None:
    files = render_template(get_template("python-package"), tmp_path, name="My-Tool")
    assert Path("src/my_tool/__init__.py") in files
    assert Path("tests/test_my_tool.py") in files
    assert "from my_tool import" in (tmp_path / "tests/test_my_tool.py").read_text("utf-8")


@pytest.mark.skipif(shutil.which("cmake") is None, reason="needs CMake and a C++ compiler")
def test_cpp_template_gates_pass_on_the_rendered_project(tmp_path: Path) -> None:
    render_template(get_template("cpp-cmake"), tmp_path, name="stock-app", description="Stock.")
    config = load_project_config(tmp_path)
    assert config is not None
    assert list(config.gates) == ["configure", "build", "test"]
    for name, gate in config.gates.items():
        done = subprocess.run(
            gate.command, cwd=tmp_path, capture_output=True, text=True, timeout=gate.timeout_s
        )
        assert done.returncode == 0, f"gate {name} failed:\n{done.stdout}\n{done.stderr}"
    assert "100% tests passed" in done.stdout


@pytest.mark.packaging  # installs pytest, ruff and mypy for the new project (network)
@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")
def test_python_template_gates_pass_on_the_rendered_project(tmp_path: Path) -> None:
    render_template(get_template("python-package"), tmp_path, name="stock-tool", description="S.")
    config = load_project_config(tmp_path)
    assert config is not None
    assert list(config.gates) == ["unit", "lint", "types"]
    # The project's own environment, not the one running these tests.
    env = {
        k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")
    }
    outputs = {}
    for name, gate in config.gates.items():
        done = subprocess.run(
            gate.command,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=gate.timeout_s,
        )
        assert done.returncode == 0, f"gate {name} failed:\n{done.stdout}\n{done.stderr}"
        outputs[name] = done.stdout
    assert " passed" in outputs["unit"]
    assert "All checks passed" in outputs["lint"]
    assert "Success: no issues found" in outputs["types"]
    assert (tmp_path / ".venv").is_dir()  # its own environment, inside the project


def test_existing_files_are_never_overwritten(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("mine\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match=r"already has README\.md"):
        render_template(get_template("static-web"), tmp_path, name="site")
    assert (tmp_path / "README.md").read_text(encoding="utf-8") == "mine\n"
    assert not (tmp_path / ".sads").exists()  # nothing written at all


def test_bad_names_and_unknown_templates(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="invalid project name"):
        render_template(get_template("static-web"), tmp_path, name="../escape")
    with pytest.raises(ConfigurationError, match="no template 'nope'"):
        get_template("nope")


def test_a_template_without_project_config_is_refused(tmp_path: Path) -> None:
    custom = tmp_path / "templates" / "bare"
    (custom / "files").mkdir(parents=True)
    (custom / "template.yaml").write_text("description: no config\n", encoding="utf-8")
    (custom / "files" / "README.md").write_text("# {{name}}\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match=r"has no \.sads/project\.yaml"):
        init_project(tmp_path / "out", "bare", templates_dir=tmp_path / "templates")


def test_init_makes_a_repository_and_commits_only_its_files(tmp_path: Path) -> None:
    dest = tmp_path / "my-site"
    dest.mkdir()
    (dest / "notes.txt").write_text("not mine to commit\n", encoding="utf-8")
    files = init_project(dest, "static-web", description="A photo studio in Lyon.")
    assert Path("tools/check_site.py") in files
    committed = run_git(dest, "ls-files").stdout.split()
    assert sorted(committed) == sorted(f.as_posix() for f in files)
    assert "notes.txt" in run_git(dest, "status", "--porcelain").stdout
    assert run_git(dest, "branch", "--show-current").stdout.strip() == "main"
    # The shipped gate passes on the placeholder page.
    gate = subprocess.run(
        [sys.executable, "tools/check_site.py", "site"], cwd=dest, capture_output=True, text=True
    )
    assert gate.returncode == 0, gate.stdout
    assert "0 problems" in gate.stdout


def test_cli_init_registers_the_project(tmp_path: Path) -> None:
    from sads.cli import app

    runner = CliRunner()
    assert runner.invoke(app, ["init"]).exit_code == 0
    listing = runner.invoke(app, ["project", "templates"])
    assert "static-web" in listing.output and "python-package" in listing.output

    dest = tmp_path / "shop"
    result = runner.invoke(
        app,
        ["project", "init", str(dest), "--template", "static-web", "--description", "A shop."],
    )
    assert result.exit_code == 0, result.output
    assert "registered project 'shop'" in result.output
    assert 'sads mission create shop "<your goal>"' in result.output
    shown = runner.invoke(app, ["project", "show", "shop"])
    assert "site-check" in shown.output

    again = runner.invoke(app, ["project", "init", str(dest), "--template", "static-web"])
    assert again.exit_code == 1
    assert "nothing was written" in again.output


def test_cli_init_without_commit_does_not_register(tmp_path: Path) -> None:
    from sads.cli import app

    dest = tmp_path / "draft"
    result = CliRunner().invoke(
        app, ["project", "init", str(dest), "--template", "python-package", "--no-commit"]
    )
    assert result.exit_code == 0, result.output
    assert "not committed" in result.output
    assert run_git(dest, "ls-files").stdout == ""


def test_templates_dir_is_in_the_checkout() -> None:
    assert Path(__file__).resolve().parents[2] / "templates" == TEMPLATES_DIR
