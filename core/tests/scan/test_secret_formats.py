"""Token formats beyond the first set, chosen by how often each kind leaks.

Every sample is joined from pieces at run time so that secret scanners
watching this repository do not report the tests themselves.
"""

from __future__ import annotations

import time

import pytest
from repomapper.scan.secrets import find_secrets, redact

_ALNUM = "a1B2c3D4e5F6g7H8i9J0"  # 20 characters
_JWT = "eyJ" + "hbGciOiJ9" + "." + "eyJ" + _ALNUM * 5 + "." + _ALNUM * 5
_DB = "postgres" + "://"

_TOKENS = [
    ("aws_access_key", "ASIA" + "ABCDEFGH23456789"),
    ("github_pat", "github" + "_pat_" + "a1" * 11 + "_" + "b2" * 29 + "c"),
    ("github_token", "gho" + "_" + "a1B2" * 9),
    ("github_token", "ghu" + "_" + "a1B2" * 9),
    ("github_token", "ghs" + "_" + "a1B2" * 9),
    ("github_token", "ghr" + "_" + "a1B2" * 9),
    ("github_token", "ghs" + "_" + _JWT),
    ("google_api_key", "AIza" + "Sy" + "a1-B2_c3D4e" * 3),
    ("openai_api_key", "sk-" + "proj-" + _ALNUM * 6),
    ("openai_api_key", "sk-" + "svcacct-" + _ALNUM * 6),
    ("openai_api_key", "sk-" + _ALNUM + "T3Blbk" + "FJ" + _ALNUM),
    ("anthropic_api_key", "sk-" + "ant-api03-" + _ALNUM * 4 + "_-" + "AA"),
    ("openrouter_api_key", "sk-" + "or-v1-" + "0123456789abcdef" * 4),
    ("huggingface_token", "hf" + "_" + "aBcDeFgHiJkLmNoPq" * 2),
]


@pytest.mark.parametrize(("type_name", "token"), _TOKENS, ids=[f"{n}-{i}" for i, (n, _) in enumerate(_TOKENS)])
def test_token_is_fully_redacted_and_counted_once(type_name, token):
    redacted, counts = redact(f'client = connect("{token}")\n')

    assert counts == {type_name: 1}
    assert redacted == f'client = connect("\u2039redacted:{type_name}\u203a")\n'
    assert find_secrets(f"intro\n{token}\n") == [(2, type_name)]


@pytest.mark.parametrize(
    "url",
    [
        "postgres" + "://app:q7Rz!kP2@db.internal:5432/shop",
        "postgresql" + "://app:q7RzkP2@db.internal/shop",
        "postgresql+asyncpg" + "://app:q7RzkP2@db.internal/shop",
        "mysql" + "://app:q7RzkP2@db.internal/shop",
        "mongodb+srv" + "://app:q7RzkP2@cluster0.example.net/shop",
        "redis" + "://:q7RzkP2@cache.internal:6379/0",
        "amqps" + "://app:p%40ss:q7Rz@mq.internal/vhost",
    ],
)
def test_database_url_password_is_redacted_but_the_host_is_kept(url):
    host_onwards = url.rpartition("@")[2]

    redacted, counts = redact(f"URL = '{url}'")

    assert counts == {"database_url": 1}
    assert redacted == f"URL = '\u2039redacted:database_url\u203a{host_onwards}'"


@pytest.mark.parametrize(
    "userinfo",
    [
        "user:password",
        "user:pass",
        "app:your_password",
        "app:YOUR-PASSWORD",
        "app:db_password",
        "app:mysecretpassword",
        "app:changeme",
        "postgres:postgres",
        "guest:guest",
        "app:<password>",
        "app:${DB_PASSWORD}",
        "app:${DB_PASSWORD:-fallback}",
        "app:$DB_PASSWORD",
        "app:{password}",
        "{settings.user}:{settings.password}",
        "app:{{ db_password }}",
        "app:#{password}",
        "app:%s",
        "app:%(password)s",
        "app:[password]",
        "app:****",
        "app:xxxx",
        "app:...",
        # Samples from the SQLAlchemy and redis-py documentation.
        "scott:tiger",
        "u:p",
        "[[username]:[password]]",
        "app",
    ],
)
def test_database_url_placeholder_is_not_a_secret(userinfo):
    text = f"Set `{_DB}{userinfo}@localhost:5432/app` first."

    assert redact(text) == (text, {})


@pytest.mark.parametrize(
    "text",
    [
        "Read `" + _DB + "localhost:5432/app` and mail ops:team@example.com",
        "Set OPENAI_API_KEY to your sk-proj-... key, or sk-ant-api03-your-key-here.",
        "The task-proj-" + "a-long-kebab-case-name-that-goes-on-and-on-and-on-for-a-while" + " job",
        "Prefixes: AIza, ASIA, gho_, ghs_, github_pat_, hf_, sk-or-v1-",
        "from huggingface import hf_hub_download, hf_transformers_model_loading_utilities_v2",
        "SOUTHEASTASIA and ASIA_PACIFIC_REGION_NAME",
        # Base64 data, such as an embedded font, can hold the letters by chance.
        "data:font/ttf;base64,AAEAAAx" + "ASIA" + "ABCDEFGH23456789" + "AAEAx9",
    ],
)
def test_text_that_only_resembles_a_token_is_unchanged(text):
    assert redact(text) == (text, {})


@pytest.mark.parametrize(
    "fragment",
    [
        _DB,
        _DB + "a:",
        _DB + "a:b:",
        "mongodb+",
        "ghs_",
        "ghs_eyJa.",
        "sk-proj-",
        "sk-ant-",
        "github_pat_",
        "AIza",
        "{" * 3,
    ],
)
def test_new_patterns_stay_fast_on_repeated_near_matches(fragment):
    text = fragment * (1_000_000 // len(fragment))
    start = time.perf_counter()
    redact(text)
    elapsed = time.perf_counter() - start
    assert elapsed < 2.0, f"{fragment!r} took {elapsed:.2f}s (possible ReDoS)"


def test_near_match_inside_an_unclosed_brace_password_stays_fast():
    text = (_DB + "a:" + "{" * 200) * 5_000
    start = time.perf_counter()
    redact(text)
    assert time.perf_counter() - start < 2.0
