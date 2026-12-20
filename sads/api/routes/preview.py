"""Preview a mission's result in the browser before delivering it.

``POST /api/v1/missions/{id}/preview`` (bearer token) returns a link to the files of the
mission's integration commit (or of its delivered commit), signed and valid for
``PREVIEW_TTL_S`` seconds. ``GET /preview/<mission>/<commit>/<expires>/<sig>/<path>``
serves them without the token: the HMAC signature (keyed by the API token, bound to the
mission, the exact commit and the expiry) is the credential, and relative links of the
page (stylesheets, images, other pages) keep working because they stay under the same
signed prefix.

Files are read from git objects (``git cat-file``), never from a working tree, so
uncommitted changes and paths outside the repository cannot be reached. The pages were
written by agents: they are served under a CSP ``sandbox`` without ``allow-scripts`` or
``allow-same-origin``. Their scripts do not run, and the page gets an opaque origin, so
it can read neither the dashboard's storage nor the API.
"""

from __future__ import annotations

import hashlib
import hmac
import mimetypes
import re
import subprocess
import time
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, HTTPException, Response, status

from sads import services
from sads.api.deps import Ctx, ReadSession
from sads.api.schemas import PreviewLinkOut
from sads.core.errors import NotFoundError
from sads.db.models import Project
from sads.vcs.git import run_git

PREVIEW_TTL_S = 15 * 60
MAX_FILE_BYTES = 10_000_000
ENTRY_CANDIDATES = (
    "index.html",
    "site/index.html",
    "public/index.html",
    "docs/index.html",
    "dist/index.html",
    "README.md",
)
PREVIEW_CSP = (
    "sandbox; default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "font-src 'self' data:; script-src 'none'; connect-src 'none'; form-action 'none'; "
    "base-uri 'none'"
)
_SHA = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")

router = APIRouter(tags=["missions"])


def _now() -> float:
    return time.time()


public_router = APIRouter(include_in_schema=False)


def _signature(token: str, mission_id: str, commit: str, expires: int) -> str:
    message = f"preview:{mission_id}:{commit}:{expires}".encode()
    return hmac.new(token.encode(), message, hashlib.sha256).hexdigest()[:40]


def _exists(repo: Path, commit: str, path: str) -> bool:
    result = run_git(repo, "cat-file", "-e", f"{commit}:{path}", check=False)
    return result.returncode == 0


@router.post("/missions/{mission_id}/preview", response_model=PreviewLinkOut)
def preview_link(mission_id: str, session: ReadSession, ctx: Ctx) -> PreviewLinkOut:
    mission = services.get_mission(session, mission_id)
    project = session.get_one(Project, mission.project_id)
    repo = Path(project.repo_path)
    ref = mission.delivered_commit or mission.integration_branch
    if not ref:
        raise NotFoundError("this mission has no integration branch yet: nothing to preview")
    resolved = run_git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    commit = resolved.stdout.strip()
    if resolved.returncode != 0 or not _SHA.match(commit):
        raise NotFoundError(f"'{ref}' does not exist in {repo}")
    entry = next((c for c in ENTRY_CANDIDATES if _exists(repo, commit, c)), "")
    expires = int(_now()) + PREVIEW_TTL_S
    sig = _signature(ctx.token, mission.id, commit, expires)
    return PreviewLinkOut(
        url=f"/preview/{mission.id}/{commit}/{expires}/{sig}/{entry}",
        commit=commit,
        entry=entry,
        expires_at=expires,
    )


def _deny(code: int = status.HTTP_404_NOT_FOUND) -> HTTPException:
    return HTTPException(status_code=code, detail="not found or link expired")


@public_router.get("/preview/{mission_id}/{commit}/{expires}/{sig}/{path:path}")
def serve_preview(
    mission_id: str, commit: str, expires: int, sig: str, path: str, session: ReadSession, ctx: Ctx
) -> Response:
    expected = _signature(ctx.token, mission_id, commit, expires)
    if not hmac.compare_digest(sig, expected) or expires < _now() or not _SHA.match(commit):
        raise _deny(status.HTTP_403_FORBIDDEN)
    rel = PurePosixPath(path or "index.html")
    if path.endswith("/") or not path:
        rel = rel / "index.html"
    if rel.is_absolute() or ".." in rel.parts or "\\" in path or rel.parts[0] == ".git":
        raise _deny()
    try:
        mission = services.get_mission(session, mission_id)
    except NotFoundError as exc:
        raise _deny() from exc
    repo = Path(session.get_one(Project, mission.project_id).repo_path)
    obj = f"{commit}:{rel.as_posix()}"
    kind = run_git(repo, "cat-file", "-t", obj, check=False).stdout.strip()
    if kind == "tree":
        obj = f"{obj}/index.html"
        kind = run_git(repo, "cat-file", "-t", obj, check=False).stdout.strip()
        rel = rel / "index.html"
    if kind != "blob":
        raise _deny()
    size = int(run_git(repo, "cat-file", "-s", obj).stdout.strip() or 0)
    if size > MAX_FILE_BYTES:
        raise _deny(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
    blob = subprocess.run(
        ["git", "cat-file", "blob", obj], cwd=repo, capture_output=True, check=False, timeout=60
    )
    if blob.returncode != 0:
        raise _deny()
    media = mimetypes.guess_type(rel.name)[0] or "application/octet-stream"
    if media.startswith("text/") or media in ("application/javascript", "image/svg+xml"):
        media += "; charset=utf-8"
    return Response(
        content=blob.stdout,
        media_type=media,
        headers={
            "Content-Security-Policy": PREVIEW_CSP,
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store",
        },
    )
