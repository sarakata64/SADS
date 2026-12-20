"""Built-in secret scanner. Fake secrets are assembled at runtime so that this
repository never contains a string that looks like a real key."""

from __future__ import annotations

from pathlib import Path

import pytest

from sads.quality.secrets_scan import ALLOW_PRAGMA, entropy, scan_files, scan_text

AWS = "AKIA" + "Z7Q2" * 4
GITHUB = "ghp" + "_" + "a1B2c3D4e5" * 4
ANTHROPIC = "sk-" + "ant-" + "api03-" + "x9Y8w7V6u5" * 3
PRIVATE_KEY = "-----BEGIN " + "RSA PRIVATE KEY-----"
RANDOM_VALUE = "Qm9vT3xWp7Lz2Rk8Vb4N"


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        (f"key = '{AWS}'", "AWS access key"),
        (f"TOKEN={GITHUB}", "GitHub token"),
        (f"client = Client(api_key='{ANTHROPIC}')", "Anthropic API key"),
        (PRIVATE_KEY, "private key"),
        (f'password = "{RANDOM_VALUE}"', "hard-coded password"),  # sads:allow-secret (fixture)
        (f'"api_key": "{RANDOM_VALUE}"', "hard-coded api_key"),  # sads:allow-secret (fixture)
    ],
)
def test_detects_secrets(line: str, kind: str) -> None:
    findings = scan_text(f"first line\n{line}\n", "app.py")
    assert [(f.line, f.kind) for f in findings] == [(2, kind)]


@pytest.mark.parametrize(
    "line",
    [
        'password = "changeme-please-123"',  # placeholder word
        'api_key = "your-api-key-here-000"',
        'token = "${GITHUB_TOKEN_FROM_ENV}"',
        'password = "aaaaaaaaaaaaaaaa"',  # no entropy
        "password = os.environ['DB_PASSWORD']",  # not a literal
        'api_key: "env://OPENAI_API_KEY"',  # a SADS reference, not a value
        f"key = '{AWS}'  # {ALLOW_PRAGMA}: documented fake",
    ],
)
def test_ignores_non_secrets(line: str) -> None:
    assert scan_text(line, "app.py") == []


def test_finding_never_contains_the_secret() -> None:
    (finding,) = scan_text(f"k = '{AWS}'", "conf.py")
    assert AWS not in str(finding) and str(finding) == "conf.py:1: AWS access key"


def test_entropy() -> None:
    assert entropy("aaaa") == 0
    assert entropy(RANDOM_VALUE) > 3.5


def test_scan_files(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "ok.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "src" / "bad.py").write_text(f"x = '{GITHUB}'\n", encoding="utf-8")
    (tmp_path / ".env").write_text("A=1\n", encoding="utf-8")
    (tmp_path / "image.bin").write_bytes(b"\x00\x01" + AWS.encode())
    findings = scan_files(tmp_path, ["src/ok.py", "src/bad.py", ".env", "image.bin", "deleted.py"])
    assert [str(f) for f in findings] == [
        "src/bad.py:1: GitHub token",
        ".env:0: secret file committed",
    ]
