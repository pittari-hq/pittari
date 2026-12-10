"""Secrets are removed and code is left alone. Every key here is made up, and built
in pieces so no scanner mistakes this file for a leak."""

from __future__ import annotations

import json

import pytest

from surrender import scrub

MARK = scrub.MARK
RANDOM = "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0"
HEX = "0123456789abcdef" * 4

SECRETS = [
    "sk-" + "ant-api03-" + RANDOM,
    "sk-" + "proj-" + RANDOM,
    "gh" + "p_" + RANDOM[:36],
    "github" + "_pat_" + RANDOM + "_" + RANDOM,
    "glpat" + "-" + RANDOM[:24],
    "AK" + "IA" + "ABCDEFGHIJKLMNOP",
    "xox" + "b-1234567890-" + RANDOM[:20],
    "AI" + "za" + RANDOM[:35],
    "hf" + "_" + RANDOM[:34],
    "sk" + "_live_" + RANDOM[:24],
    "whsec" + "_" + RANDOM[:32],
    "npm" + "_" + RANDOM[:36],
    "dop" + "_v1_" + HEX,
    "eyJ" + RANDOM[:20] + ".eyJ" + RANDOM[:30] + "." + RANDOM[:30],
]


@pytest.mark.parametrize("secret", SECRETS)
def test_known_key_formats_are_removed(secret: str):
    found: dict[str, int] = {}
    out = scrub.clean_text(f"export it with the value {secret} and run the script", found)
    assert secret not in out
    assert MARK in out
    assert out.startswith("export it with the value ") and out.endswith(" and run the script")
    assert sum(found.values()) == 1


def test_a_private_key_block_is_removed_whole_or_cut_short():
    body = "\n".join([RANDOM, RANDOM, RANDOM])
    whole = f"-----BEGIN RSA PRIVATE KEY-----\n{body}\n-----END RSA PRIVATE KEY-----"
    assert scrub.clean_text(f"key:\n{whole}\ndone") == f"key:\n{MARK}\ndone"
    cut = scrub.clean_text(f"-----BEGIN OPENSSH PRIVATE KEY-----\n{body}")
    assert RANDOM not in cut


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("DB_PASSWORD=hunter2horse\nDEBUG=1", "hunter2horse"),
        ("OPENAI_API_KEY='abc123def456' npm start", "abc123def456"),
        ('{"password": "correct-horse"}', "correct-horse"),
        ("api_key = 'q9w8e7r6t5y4'", "q9w8e7r6t5y4"),
        ("clientSecret: \"zz11yy22xx33\"", "zz11yy22xx33"),
        ("postgres://app:s3cretpw@db.internal:5432/app", "s3cretpw"),
        ("curl -H 'Authorization: Bearer " + RANDOM + "' https://api.example.test", RANDOM),
        ("mysql --password=hunter2horse -u root", "hunter2horse"),
        ("aws_secret_access_key = " + RANDOM, RANDOM),
        ("https://hooks.slack.com/services/" + "T0000/B0000/" + RANDOM[:24], "T0000/B0000/" + RANDOM[:24]),
    ],
)
def test_assigned_secrets_are_removed_and_the_rest_is_kept(text: str, secret: str):
    out = scrub.clean_text(text)
    assert secret not in out
    assert out == text.replace(secret, MARK)


@pytest.mark.parametrize(
    "text",
    [
        'API_KEY = os.environ["OPENAI_API_KEY"]',
        "API_KEY=os.environ['OPENAI_API_KEY']",
        "const API_KEY=process.env.API_KEY;",
        "password = request.form.get('password')",
        "DB_PASSWORD=${DB_PASSWORD}",
        "SECRET_KEY=$(openssl rand -hex 32)",
        "api_key: str = settings.api_key",
        'token = "<your-token-here>"',
        "max_tokens=4096, keyboard=True",
        "git clone https://github.com/example-dev/widget.git",
        "http://localhost:5173/claim/clm_1#bundle=abc",
        "class sk-fading-circle-animation-delay-long {}",
        "the task-list-item-with-a-very-long-name is done",
        "ssh git@github.com:example-dev/widget.git",
        "PASSWORD_MIN_LENGTH=12",
        "Use a bearer token to sign in to the service",
    ],
)
def test_code_that_only_names_a_secret_is_left_alone(text: str):
    found: dict[str, int] = {}
    assert scrub.clean_text(text, found) == text
    assert not found


def test_json_tool_input_is_cleaned_value_by_value():
    env = "DB_HOST=db.internal\nDB_PASSWORD=hunter2horse\nPORT=5432\n"
    raw = json.dumps({"file_path": "/work/widget/.env", "content": env, "api_key": RANDOM})
    found: dict[str, int] = {}
    out = json.loads(scrub.clean(raw, found))
    assert out["content"] == env.replace("hunter2horse", MARK)
    assert out["api_key"] == MARK
    assert out["file_path"] == "/work/widget/.env"
    assert sum(found.values()) == 2

    # Nothing to remove: the text comes back exactly as it was, spacing and all.
    plain = '{"command":  "pytest\\n-q"}'
    assert scrub.clean(plain) is plain


def test_clean_handles_structured_values_and_cut_off_json():
    out = scrub.clean({"env": {"GH_TOKEN": RANDOM}, "argv": ["--token", "x"]})
    assert out == {"env": {"GH_TOKEN": MARK}, "argv": ["--token", "x"]}
    # Clipped JSON no longer parses, so it is cleaned as plain text.
    cut = '{"content": "A=1\\nSTRIPE_SECRET_KEY=' + "sk" + "_live_" + RANDOM[:24] + "\\nB=2"
    assert RANDOM[:24] not in scrub.clean(cut)
    assert scrub.clean(None) is None
    assert scrub.clean(7) == 7


def test_cleaning_twice_changes_nothing():
    once = scrub.clean_text("DB_PASSWORD=hunter2horse and password: 'hunter2horse'")
    assert scrub.clean_text(once) == once


@pytest.mark.parametrize(
    "text",
    [
        # Names like these hold plenty that is not secret, so the value has to look generated.
        "SECRET_NAME=prod-db-credentials",
        "TOKEN_URL=https://auth.example.test/oauth/token",
        "API_KEY_HEADER=x-api-key-v2-name",
        "GOOGLE_APPLICATION_CREDENTIALS=/home/dev/keys/service1.json",
        "PRIVATE_KEY=certs/server2.pem",
        "JWT_SECRET=your-jwt-secret-here",
        'secret: "client_secret_basic"',
        'apiKey: "MyApiKeyFieldName"',
        '<li key="project-row-1234567">',
        'token_type = "bearer-token-default"',
        "gcloud secrets create --secret billing-webhook-name",
        # A token is not always a credential: these are ids an app hands around.
        '"device_token": "' + RANDOM + '"',
        '"DEVICE_TOKEN": "' + RANDOM + '", "UNIQUE_KEY": "' + HEX + '"',
        '"SIGNING_PUBLIC_KEY": "' + HEX + '"',
        "NEXT_PUBLIC_MAPS_KEY=" + RANDOM,
        '{"token": "' + RANDOM + '", "next_page_token": "' + RANDOM + '"}',
        # Stand-ins and defaults.
        'password: "password"',
        'password = "your-password"',
        'password: "********"',
        "DB_PASSWORD=changeme",
        "postgres://postgres:postgres@localhost:5432/app",
        "postgresql://user:password@host:5432/db",
        "the compass: 'northeast' reading",
    ],
)
def test_values_that_only_look_like_secrets_by_name_are_kept(text: str):
    found: dict[str, int] = {}
    assert scrub.clean_text(text, found) == text
    assert not found


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("ENCRYPTION_KEY=9f8e7d6c5b4a39281706", "9f8e7d6c5b4a39281706"),
        ("SECRET_KEY_BASE=" + HEX, HEX),
        ("export GH_TOKEN=" + RANDOM, RANDOM),
        ("DATABASE_PASS=tr0ub4dor", "tr0ub4dor"),
        ("signing_key = '" + RANDOM + "'", RANDOM),
        ('"refreshToken": "' + RANDOM + '"', RANDOM),
        ("login --token " + RANDOM + " --yes", RANDOM),
        ("DISCORD_TOKEN=" + RANDOM, RANDOM),
        ("ENCRYPTION_KEY = '" + RANDOM + "'", RANDOM),
        ('"access_token": "' + RANDOM + '"', RANDOM),
        ('"password": "Password123"', "Password123"),
        ("redis://default:" + RANDOM[:16] + "@cache.internal:6379", RANDOM[:16]),
    ],
)
def test_generated_values_and_real_passwords_are_removed(text: str, secret: str):
    assert scrub.clean_text(text) == text.replace(secret, MARK)


def test_the_same_secret_seen_twice_is_counted_once():
    found: dict[str, int] = {}
    seen: set[int] = set()
    scrub.clean(f"DB_PASSWORD=hunter2horse\nexport GH_TOKEN={RANDOM}", found, seen)
    scrub.clean({"password": "hunter2horse", "note": f"GH_TOKEN={RANDOM}"}, found, seen)
    assert sum(found.values()) == 4
    assert len(seen) == 2


def test_upper_case_letters_that_grow_in_lower_case_do_not_shift_the_cut():
    # "İ" is one character and its lower case is two, so positions found in lower case would be off by one.
    text = 'İstanbul api_key = "' + RANDOM + '" done'
    assert scrub.clean_text(text) == 'İstanbul api_key = "' + MARK + '" done'
