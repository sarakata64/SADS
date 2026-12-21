from __future__ import annotations

import json
from pathlib import Path

import pytest

from sads.core.enums import Classification
from sads.core.errors import ConfigurationError
from sads.db.models import Task
from sads.orchestrator.delivery import mission_gates
from sads.projects.config import (
    GateSpec,
    ProjectConfig,
    dump_project_config,
    load_project_config,
    write_project_config,
)
from sads.projects.detector import detect_stacks


def test_gate_command_string_is_split_without_shell() -> None:
    gate = GateSpec(command='pytest -q -k "not slow"')  # type: ignore[arg-type]
    assert gate.command == ["pytest", "-q", "-k", "not slow"]


def test_config_round_trip(tmp_path: Path) -> None:
    config = ProjectConfig(
        name="shop",
        classification=Classification.CONFIDENTIAL,
        gates={
            "unit": GateSpec(command=["pytest"]),
            "e2e": GateSpec(command=["x"], mandatory=False),
        },
        write_scopes={"qa-engineer": ["tests/**"]},
    )
    write_project_config(tmp_path, config)
    loaded = load_project_config(tmp_path)
    assert loaded == config
    assert loaded.mandatory_gates() == ["unit"]
    with pytest.raises(ConfigurationError, match="exists"):
        write_project_config(tmp_path, config)


def test_default_branch_is_always_protected() -> None:
    config = ProjectConfig(name="p", default_branch="develop", protected_branches=["release"])
    assert "develop" in config.protected_branches


@pytest.mark.parametrize(
    "bad",
    [
        {"name": "has space"},
        {"name": "ok", "gates": {"Bad Name": {"command": ["x"]}}},
        {"name": "ok", "gates": {"unit": {"command": []}}},
        {"name": "ok", "unknown_key": 1},
        {"name": "ok", "max_parallel_tasks": 0},
    ],
)
def test_invalid_configs_rejected(tmp_path: Path, bad: dict[str, object]) -> None:
    import yaml

    (tmp_path / ".sads").mkdir()
    (tmp_path / ".sads" / "project.yaml").write_text(yaml.safe_dump(bad), encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_project_config(tmp_path)


def test_gates_keep_their_declared_order_whatever_the_request() -> None:
    # configure must run before build, and build before test: not alphabetical order.
    config = ProjectConfig(
        name="stock",
        gates={
            "configure": {"command": "cmake -S . -B build"},
            "build": {"command": "cmake --build build"},
            "test": {"command": "ctest --test-dir build"},
            "lint": {"command": "clang-tidy", "mandatory": False},
        },
    )
    assert list(config.gates_in_order(["test", "build", "configure"])) == [
        "configure",
        "build",
        "test",
    ]
    assert list(config.gates_in_order({"test", "unknown"})) == ["test"]


def test_mission_gates_run_in_declared_order() -> None:
    config = ProjectConfig(
        name="stock",
        gates={
            "configure": {"command": "cmake -S . -B build"},
            "build": {"command": "cmake --build build"},
            "test": {"command": "ctest --test-dir build"},
            "lint": {"command": "clang-tidy", "mandatory": False},
        },
    )
    review = Task(project_id="p", role="code-reviewer", title="r", spec="", required_gates=[])
    ui = Task(project_id="p", role="frontend-engineer", title="u", spec="", required_gates=["lint"])
    assert list(mission_gates(config, [review, ui])) == ["configure", "build", "test", "lint"]


def test_fingerprint_changes_with_content() -> None:
    a = ProjectConfig(name="p")
    b = ProjectConfig(name="p", instructions="be careful")
    assert a.fingerprint() != b.fingerprint()
    assert a.fingerprint() == ProjectConfig(name="p").fingerprint()


def test_dump_is_valid_yaml_with_header() -> None:
    import yaml

    text = dump_project_config(ProjectConfig(name="p"))
    assert text.startswith("# SADS project configuration")
    assert yaml.safe_load(text)["name"] == "p"


# --- detection ------------------------------------------------------------------------


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(content, encoding="utf-8")


def test_detect_python_uv_project(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {"pyproject.toml": "[tool.ruff]\n[tool.mypy]\n", "uv.lock": "", "tests/test_x.py": ""},
    )
    (stack,) = detect_stacks(tmp_path)
    assert stack.stack == "python"
    assert stack.gates["unit"].command == ["uv", "run", "pytest", "-q"]
    assert stack.gates["lint"].command == ["uv", "run", "ruff", "check", "."]
    assert stack.gates["typecheck"].mandatory is False


def test_detect_node_react_frontend_with_pnpm(tmp_path: Path) -> None:
    pkg = {
        "scripts": {
            "build": "vite build",
            "test": "vitest",
            "lint": "eslint .",
            "e2e": "playwright test",
        },
        "dependencies": {"react": "19"},
    }
    _write(tmp_path, {"package.json": json.dumps(pkg), "pnpm-lock.yaml": "", "tsconfig.json": "{}"})
    (stack,) = detect_stacks(tmp_path)
    assert stack.roles == ["frontend-engineer"]
    assert stack.gates["build"].command == ["pnpm", "run", "build"]
    assert stack.gates["unit"].command == ["pnpm", "test"]
    assert stack.gates["typecheck"].command == ["npx", "tsc", "--noEmit"]
    assert stack.gates["e2e"].mandatory is False


def test_node_default_test_script_is_ignored(tmp_path: Path) -> None:
    pkg = {"scripts": {"test": 'echo "Error: no test specified" && exit 1'}}
    _write(tmp_path, {"package.json": json.dumps(pkg)})
    (stack,) = detect_stacks(tmp_path)
    assert "unit" not in stack.gates


def test_detect_android(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {"build.gradle.kts": "", "gradlew": "", "app/src/main/AndroidManifest.xml": "<manifest/>"},
    )
    (stack,) = detect_stacks(tmp_path)
    assert stack.stack == "android"
    assert stack.roles == ["mobile-engineer"]
    assert stack.gates["build"].command[0] == "./gradlew"


def test_detect_multiple_stacks(tmp_path: Path) -> None:
    _write(tmp_path, {"go.mod": "module x", "Dockerfile": "FROM scratch", "CMakeLists.txt": ""})
    assert {s.stack for s in detect_stacks(tmp_path)} == {"go", "cmake", "docker"}


def test_cmake_gates_name_the_configuration(tmp_path: Path) -> None:
    # Visual Studio generators are multi-config: ctest refuses to run without -C.
    _write(tmp_path, {"CMakeLists.txt": ""})
    (cmake,) = detect_stacks(tmp_path)
    assert cmake.gates["build"].command[-2:] == ["--config", "Debug"]
    assert cmake.gates["unit"].command[3:5] == ["-C", "Debug"]


def test_corrupt_manifest_does_not_crash(tmp_path: Path) -> None:
    _write(tmp_path, {"package.json": "{not json", "pyproject.toml": "[[[ broken"})
    assert {s.stack for s in detect_stacks(tmp_path)} == {"node", "python"}
