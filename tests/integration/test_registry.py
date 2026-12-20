from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from sads.core.errors import ConfigurationError
from sads.projects.config import GateSpec, ProjectConfig, write_project_config
from sads.projects.registry import get_project, register_project, reload_project_config
from sads.projects.scanner import scan_repository
from sads.vcs.git import run_git
from tests.conftest import GIT_ID, make_git_repo


def _tree_fingerprint(root: Path) -> str:
    digest = hashlib.sha256()
    for dirpath, dirnames, filenames in sorted(os.walk(root)):
        dirnames.sort()
        for name in sorted(filenames):
            path = Path(dirpath) / name
            stat = path.stat()
            digest.update(f"{path.relative_to(root)}|{stat.st_size}|{stat.st_mtime_ns}".encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


@pytest.fixture
def py_repo(tmp_path: Path) -> Path:
    return make_git_repo(
        tmp_path / "shop-api",
        {"pyproject.toml": "[tool.ruff]\n", "tests/test_a.py": "def test(): pass\n"},
    )


def test_scan_is_read_only(py_repo: Path) -> None:
    before = _tree_fingerprint(py_repo)
    report = scan_repository(py_repo)
    assert _tree_fingerprint(py_repo) == before
    assert report.is_git_repo and report.is_repo_root
    assert report.current_branch == "main"
    assert report.head_commit and len(report.head_commit) == 40
    assert not report.dirty
    assert report.proposed_config.name == "shop-api"
    assert report.proposed_config.stacks == ["python"]
    assert list(report.proposed_config.gates) == ["lint", "unit", "deps-audit"]


def test_scan_reports_non_git_and_subdirectory(tmp_path: Path, py_repo: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    assert any("not a git repository" in w for w in scan_repository(plain).warnings)
    sub = scan_repository(py_repo / "tests")
    assert not sub.is_repo_root
    assert any("register the root" in w for w in sub.warnings)


def test_scan_redacts_credentials_in_remotes(py_repo: Path) -> None:
    run_git(py_repo, "remote", "add", "origin", "https://user:s3cret@example.invalid/x.git")
    report = scan_repository(py_repo)
    assert report.remotes["origin"] == "https://***@example.invalid/x.git"
    assert "s3cret" not in repr(report)


def test_scan_detects_dirty_tree_and_invalid_existing_config(py_repo: Path) -> None:
    (py_repo / ".sads").mkdir()
    (py_repo / ".sads" / "project.yaml").write_text("name: [broken", encoding="utf-8")
    report = scan_repository(py_repo)
    assert report.dirty
    assert report.existing_config is None
    assert report.existing_config_error


def test_register_and_lookup(session: Session, py_repo: Path) -> None:
    config = scan_repository(py_repo).proposed_config
    project = register_project(session, py_repo, config)
    session.commit()
    assert get_project(session, "shop-api").id == project.id
    assert get_project(session, project.id).repo_path == str(py_repo)
    assert project.config["gates"]["unit"]["command"][-2:] == ["pytest", "-q"]


def test_register_rejects_overlaps_and_duplicates(session: Session, tmp_path: Path) -> None:
    outer = make_git_repo(tmp_path / "outer")
    register_project(session, outer, ProjectConfig(name="outer"))
    inner = make_git_repo(outer / "nested")
    with pytest.raises(ConfigurationError, match="overlaps"):
        register_project(session, inner, ProjectConfig(name="inner"))
    other = make_git_repo(tmp_path / "other")
    with pytest.raises(ConfigurationError, match="already exists"):
        register_project(session, other, ProjectConfig(name="outer"))


def test_register_rejects_non_root_and_forbidden(session: Session, tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path / "r", {"src/a.py": ""})
    with pytest.raises(ConfigurationError, match="root"):
        register_project(session, repo / "src", ProjectConfig(name="r"))
    with pytest.raises(ConfigurationError, match="protected"):
        register_project(session, repo, ProjectConfig(name="r"), forbidden_roots=[repo / "src"])


def test_reload_config_detects_changes(session: Session, py_repo: Path) -> None:
    config = ProjectConfig(name="shop-api", gates={"unit": GateSpec(command=["pytest"])})
    write_project_config(py_repo, config)
    run_git(py_repo, "add", "-A")
    run_git(py_repo, *GIT_ID, "commit", "-q", "-m", "sads config")
    project = register_project(session, py_repo, config)
    assert reload_project_config(session, project) is False

    changed = config.model_copy(update={"max_parallel_tasks": 2})
    write_project_config(py_repo, changed, overwrite=True)
    assert reload_project_config(session, project) is True
    assert project.config["max_parallel_tasks"] == 2
