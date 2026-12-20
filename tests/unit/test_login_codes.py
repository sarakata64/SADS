from __future__ import annotations

import concurrent.futures
import hashlib

from sads.core.settings import Settings
from sads.security.login_codes import (
    CODE_TTL_S,
    codes_dir,
    consume_login_code,
    create_login_code,
    login_url,
    purge_expired,
)


def test_a_code_works_once(settings: Settings) -> None:
    code = create_login_code(settings)
    assert len(code) >= 43
    assert consume_login_code(settings, code)
    assert not consume_login_code(settings, code)


def test_only_the_hash_is_stored(settings: Settings) -> None:
    code = create_login_code(settings)
    files = list(codes_dir(settings).iterdir())
    assert [f.name for f in files] == [hashlib.sha256(code.encode()).hexdigest()]
    assert code not in files[0].read_text(encoding="utf-8")


def test_an_expired_code_is_refused(settings: Settings) -> None:
    code = create_login_code(settings, now=1000.0)
    assert not consume_login_code(settings, code, now=1000.0 + CODE_TTL_S + 1)
    assert not list(codes_dir(settings).iterdir())  # consumed even though refused


def test_unknown_empty_and_oversized_codes_are_refused(settings: Settings) -> None:
    create_login_code(settings)
    assert not consume_login_code(settings, "nope")
    assert not consume_login_code(settings, "")
    assert not consume_login_code(settings, "x" * 500)
    assert not consume_login_code(settings, "../api_token")


def test_concurrent_claims_succeed_exactly_once(settings: Settings) -> None:
    code = create_login_code(settings)
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: consume_login_code(settings, code), range(16)))
    assert results.count(True) == 1


def test_expired_codes_are_purged_when_a_new_one_is_made(settings: Settings) -> None:
    create_login_code(settings, now=1000.0)
    create_login_code(settings, now=1000.0)
    (codes_dir(settings) / "leftover.claimed").write_text("1", encoding="utf-8")
    fresh = create_login_code(settings, now=5000.0)
    assert len(list(codes_dir(settings).iterdir())) == 1
    assert consume_login_code(settings, fresh, now=5001.0)
    assert purge_expired(settings) == 0


def test_the_code_goes_in_the_url_fragment() -> None:
    assert login_url("http://127.0.0.1:8765/", "abc") == "http://127.0.0.1:8765/#/login/abc"


def test_codes_are_not_backed_up(settings: Settings) -> None:
    from sads.ops.backup import INCLUDED_DIRS

    assert codes_dir(settings).name not in INCLUDED_DIRS
