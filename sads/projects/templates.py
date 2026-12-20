"""Project templates: start a repository that SADS can work on in one step.

A template is a folder ``templates/<name>/`` of the SADS checkout with a
``template.yaml`` (its description) and a ``files/`` tree. File contents and paths may
use these placeholders:

* ``{{name}}``: the project name;
* ``{{package}}``: the name as a Python identifier (``my-site`` gives ``my_site``);
* ``{{description}}``: the description, as written;
* ``{{description_json}}``: the description as a quoted string, safe in YAML and TOML.

Rendering never overwrites a file. The result always contains ``.sads/project.yaml``,
which is validated before anything is written.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from sads.core.errors import ConfigurationError
from sads.projects.config import CONFIG_RELPATH, NAME_PATTERN, ProjectConfig

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates"
_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")


@dataclass(frozen=True)
class Template:
    name: str
    description: str
    root: Path

    def files(self) -> list[Path]:
        base = self.root / "files"
        return sorted(p.relative_to(base) for p in base.rglob("*") if p.is_file())


def list_templates(directory: Path = TEMPLATES_DIR) -> list[Template]:
    out: list[Template] = []
    if not directory.is_dir():
        return out
    for meta in sorted(directory.glob("*/template.yaml")):
        data = yaml.safe_load(meta.read_text(encoding="utf-8")) or {}
        out.append(Template(meta.parent.name, str(data.get("description", "")), meta.parent))
    return out


def get_template(name: str, directory: Path = TEMPLATES_DIR) -> Template:
    for template in list_templates(directory):
        if template.name == name:
            return template
    known = ", ".join(t.name for t in list_templates(directory)) or "none"
    raise ConfigurationError(f"no template '{name}' (available: {known})")


def _variables(name: str, description: str) -> dict[str, str]:
    if not re.match(NAME_PATTERN, name):
        raise ConfigurationError(
            f"invalid project name {name!r}: letters, digits, '.', '-' and '_', "
            "starting with a letter or a digit"
        )
    package = re.sub(r"\W", "_", name.lower())
    if package[0].isdigit():
        package = f"p_{package}"
    text = description.strip() or f"The {name} project."
    return {
        "name": name,
        "package": package,
        "description": text,
        "description_json": json.dumps(text, ensure_ascii=False),
    }


def _render(text: str, variables: dict[str, str]) -> str:
    def value(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in variables:
            raise ConfigurationError(f"unknown template placeholder {{{{{key}}}}}")
        return variables[key]

    return _PLACEHOLDER.sub(value, text)


def render_template(
    template: Template, dest: Path, *, name: str, description: str = ""
) -> list[Path]:
    """Write the template's files under ``dest``. Returns their paths relative to it.

    Refuses, before writing anything, when a file already exists or when the rendered
    project configuration is invalid."""
    variables = _variables(name, description)
    rendered: dict[Path, str] = {}
    for rel in template.files():
        target_rel = Path(_render(rel.as_posix(), variables))
        if target_rel.is_absolute() or ".." in target_rel.parts:
            raise ConfigurationError(f"template path escapes the project: {target_rel}")
        source = template.root / "files" / rel
        rendered[target_rel] = _render(source.read_text(encoding="utf-8"), variables)

    if CONFIG_RELPATH not in rendered:
        raise ConfigurationError(f"template '{template.name}' has no {CONFIG_RELPATH.as_posix()}")
    try:
        ProjectConfig.model_validate(yaml.safe_load(rendered[CONFIG_RELPATH]))
    except (yaml.YAMLError, ValueError) as exc:
        raise ConfigurationError(
            f"template '{template.name}' renders an invalid config: {exc}"
        ) from exc

    existing = sorted(p.as_posix() for p in rendered if (dest / p).exists())
    if existing:
        raise ConfigurationError(
            f"{dest} already has {', '.join(existing)}: nothing was written "
            "(use an empty folder, or register the existing repository with 'sads project add')"
        )
    for rel, content in rendered.items():
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")
    return sorted(rendered)


def init_project(
    dest: Path,
    template_name: str,
    *,
    name: str | None = None,
    description: str = "",
    commit: bool = True,
    templates_dir: Path = TEMPLATES_DIR,
) -> list[Path]:
    """Create ``dest`` if needed, make it a git repository, render the template and, with
    ``commit``, commit exactly the files it wrote (with the user's own git identity)."""
    from sads.vcs.git import run_git

    template = get_template(template_name, templates_dir)
    dest = dest.expanduser().resolve()
    dest.mkdir(parents=True, exist_ok=True)
    project_name = name or dest.name
    _variables(project_name, description)  # validate before touching git
    if not (dest / ".git").exists():
        run_git(dest, "init", "-q", "-b", "main")
    files = render_template(template, dest, name=project_name, description=description)
    if commit:
        paths = [p.as_posix() for p in files]
        run_git(dest, "add", "--", *paths)
        run_git(
            dest,
            "commit",
            "-q",
            "-m",
            f"Start {project_name} from the SADS '{template.name}' template",
            "--",
            *paths,
        )
    return files
