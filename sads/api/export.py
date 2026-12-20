"""Write the OpenAPI document of the SADS API.

    uv run python -m sads.api.export docs/api/openapi.json

The test suite fails when the committed document differs from the code.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any


def openapi_document() -> dict[str, Any]:
    from sads.api.app import create_app
    from sads.core.settings import Settings

    with tempfile.TemporaryDirectory(prefix="sads-openapi-") as home:
        document: dict[str, Any] = create_app(Settings(home=Path(home))).openapi()
    return document


def render() -> str:
    return json.dumps(openapi_document(), indent=2, sort_keys=True) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python -m sads.api.export <output.json>", file=sys.stderr)
        return 2
    Path(argv[0]).write_text(render(), encoding="utf-8", newline="\n")
    print(f"wrote {argv[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
