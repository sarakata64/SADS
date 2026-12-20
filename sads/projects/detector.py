"""Stack detection from marker files. Pure and read-only: it only inspects files.

Each detector proposes gate commands and the engineer roles that fit the stack. The
proposal is a starting point for a human to confirm, not a claim that the commands work.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sads.projects.config import GateSpec


@dataclass
class StackDetection:
    stack: str
    evidence: list[str]
    gates: dict[str, GateSpec] = field(default_factory=dict)
    roles: list[str] = field(default_factory=list)


Detector = Callable[[Path], StackDetection | None]


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def detect_python(repo: Path) -> StackDetection | None:
    markers = [
        m for m in ("pyproject.toml", "setup.py", "requirements.txt") if (repo / m).is_file()
    ]
    if not markers:
        return None
    pyproject = _read_toml(repo / "pyproject.toml")
    tool = pyproject.get("tool", {})
    uses_uv = (repo / "uv.lock").is_file()
    run = ["uv", "run"] if uses_uv else ["python", "-m"]
    gates: dict[str, GateSpec] = {}
    has_tests = (repo / "tests").is_dir() or "pytest" in tool
    if has_tests:
        gates["unit"] = GateSpec(command=[*run, "pytest", "-q"])
    if "ruff" in tool:
        gates["lint"] = GateSpec(command=[*run, "ruff", "check", "."])
    if "mypy" in tool:
        gates["typecheck"] = GateSpec(command=[*run, "mypy"], mandatory=False)
    gates["deps-audit"] = GateSpec(command=[*run, "pip_audit"], mandatory=False)
    return StackDetection("python", markers, gates, ["backend-engineer"])


_FRONTEND_DEPS = {"react", "vue", "svelte", "@angular/core", "next", "nuxt", "solid-js", "vite"}
_BACKEND_DEPS = {"express", "fastify", "@nestjs/core", "koa", "hono"}
_MOBILE_DEPS = {"react-native", "expo", "@capacitor/core", "@ionic/core"}


def detect_node(repo: Path) -> StackDetection | None:
    pkg_path = repo / "package.json"
    if not pkg_path.is_file():
        return None
    pkg = _read_json(pkg_path)
    scripts: dict[str, str] = pkg.get("scripts", {}) if isinstance(pkg.get("scripts"), dict) else {}
    deps = set(pkg.get("dependencies", {}) or {}) | set(pkg.get("devDependencies", {}) or {})
    if (repo / "pnpm-lock.yaml").is_file():
        runner, test = ["pnpm", "run"], ["pnpm", "test"]
    elif (repo / "yarn.lock").is_file():
        runner, test = ["yarn", "run"], ["yarn", "test"]
    else:
        runner, test = ["npm", "run"], ["npm", "test"]
    gates: dict[str, GateSpec] = {}
    if "build" in scripts:
        gates["build"] = GateSpec(command=[*runner, "build"])
    if "test" in scripts and "no test specified" not in scripts["test"]:
        gates["unit"] = GateSpec(command=test)
    if "lint" in scripts:
        gates["lint"] = GateSpec(command=[*runner, "lint"])
    if "typecheck" in scripts:
        gates["typecheck"] = GateSpec(command=[*runner, "typecheck"])
    elif (repo / "tsconfig.json").is_file():
        gates["typecheck"] = GateSpec(command=["npx", "tsc", "--noEmit"])
    if any(name.startswith("e2e") for name in scripts):
        e2e = next(name for name in scripts if name.startswith("e2e"))
        gates["e2e"] = GateSpec(command=[*runner, e2e], mandatory=False, timeout_s=1800)
    gates["deps-audit"] = GateSpec(command=["npm", "audit", "--omit=dev"], mandatory=False)
    roles: list[str] = []
    if deps & _MOBILE_DEPS:
        roles.append("mobile-engineer")
    if deps & _FRONTEND_DEPS:
        roles.append("frontend-engineer")
    if deps & _BACKEND_DEPS or not roles:
        roles.append("backend-engineer")
    return StackDetection("node", ["package.json"], gates, roles)


def detect_rust(repo: Path) -> StackDetection | None:
    if not (repo / "Cargo.toml").is_file():
        return None
    gates = {
        "build": GateSpec(command=["cargo", "build", "--locked"]),
        "unit": GateSpec(command=["cargo", "test", "--locked"]),
        "lint": GateSpec(command=["cargo", "clippy", "--", "-D", "warnings"], mandatory=False),
    }
    return StackDetection("rust", ["Cargo.toml"], gates, ["systems-engineer"])


def detect_go(repo: Path) -> StackDetection | None:
    if not (repo / "go.mod").is_file():
        return None
    gates = {
        "build": GateSpec(command=["go", "build", "./..."]),
        "unit": GateSpec(command=["go", "test", "./..."]),
        "lint": GateSpec(command=["go", "vet", "./..."]),
    }
    return StackDetection("go", ["go.mod"], gates, ["backend-engineer"])


def detect_jvm(repo: Path) -> StackDetection | None:
    gradle = [
        m
        for m in ("build.gradle", "build.gradle.kts", "settings.gradle.kts")
        if (repo / m).is_file()
    ]
    if gradle:
        wrapper = ["./gradlew"] if (repo / "gradlew").is_file() else ["gradle"]
        android = (
            any(repo.glob("*/src/main/AndroidManifest.xml"))
            or (repo / "src/main/AndroidManifest.xml").is_file()
        )
        gates = {
            "build": GateSpec(command=[*wrapper, "assemble"], timeout_s=3600),
            "unit": GateSpec(command=[*wrapper, "test"], timeout_s=3600),
        }
        if android:
            gates["lint"] = GateSpec(command=[*wrapper, "lint"], mandatory=False, timeout_s=3600)
            return StackDetection("android", gradle, gates, ["mobile-engineer"])
        return StackDetection("gradle", gradle, gates, ["backend-engineer"])
    if (repo / "pom.xml").is_file():
        gates = {
            "build": GateSpec(
                command=["mvn", "-B", "-q", "-DskipTests", "package"], timeout_s=3600
            ),
            "unit": GateSpec(command=["mvn", "-B", "-q", "test"], timeout_s=3600),
        }
        return StackDetection("maven", ["pom.xml"], gates, ["backend-engineer"])
    return None


def detect_cmake(repo: Path) -> StackDetection | None:
    if not (repo / "CMakeLists.txt").is_file():
        return None
    # Multi-config generators (Visual Studio, the default on Windows) need the
    # configuration named at build and test time; single-config generators ignore it.
    gates = {
        "configure": GateSpec(command=["cmake", "-S", ".", "-B", "build-sads"]),
        "build": GateSpec(
            command=["cmake", "--build", "build-sads", "--config", "Debug"], timeout_s=3600
        ),
        "unit": GateSpec(
            command=["ctest", "--test-dir", "build-sads", "-C", "Debug", "--output-on-failure"],
            mandatory=False,
        ),
    }
    return StackDetection("cmake", ["CMakeLists.txt"], gates, ["systems-engineer"])


def detect_dotnet(repo: Path) -> StackDetection | None:
    found = [p.name for p in [*repo.glob("*.sln"), *repo.glob("*.csproj")]][:5]
    if not found:
        return None
    gates = {
        "build": GateSpec(command=["dotnet", "build"]),
        "unit": GateSpec(command=["dotnet", "test"]),
    }
    return StackDetection("dotnet", found, gates, ["backend-engineer"])


def detect_flutter(repo: Path) -> StackDetection | None:
    if not (repo / "pubspec.yaml").is_file():
        return None
    gates = {
        "lint": GateSpec(command=["flutter", "analyze"]),
        "unit": GateSpec(command=["flutter", "test"]),
    }
    return StackDetection("flutter", ["pubspec.yaml"], gates, ["mobile-engineer"])


def detect_docker(repo: Path) -> StackDetection | None:
    found = [
        m
        for m in ("Dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yaml")
        if (repo / m).is_file()
    ]
    if not found:
        return None
    return StackDetection("docker", found, {}, ["devops-engineer"])


DETECTORS: tuple[Detector, ...] = (
    detect_python,
    detect_node,
    detect_rust,
    detect_go,
    detect_jvm,
    detect_cmake,
    detect_dotnet,
    detect_flutter,
    detect_docker,
)


def detect_stacks(repo: Path) -> list[StackDetection]:
    return [d for d in (detector(repo) for detector in DETECTORS) if d is not None]
