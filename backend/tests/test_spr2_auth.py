"""SPR 2: API-key authentication and roles."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging

import pytest

from app.core.config import Settings
from app.main import create_app
from app.security import auth as auth_module
from app.security.auth import AuthConfigError, KeyRing, Principal, build_keyring, digest_of, extract_key, parse_keys
from tests.spr2_support import KEY_JSON, KEYS, NAMES, P, ROLES, audit_records, bearer, card, make_client, make_settings

LEVEL = {role: rank for rank, role in enumerate(ROLES)}


# ---- key configuration ------------------------------------------------------------------------
def test_plaintext_and_digest_entries_both_load_and_only_digests_are_kept():
    digest = hashlib.sha256(b"x" * 20).hexdigest()
    entries = parse_keys(json.dumps({
        "plain-key-0123456789": {"name": "a", "role": "reader"},
        f"sha256:{digest}": {"name": "b", "role": "admin"},
    }), "test")
    ring = KeyRing(entries)
    assert set(entries) == {digest_of("plain-key-0123456789"), digest}
    assert ring.authenticate("plain-key-0123456789") == Principal("a", "reader")
    assert ring.authenticate("x" * 20) == Principal("b", "admin")  # the digest entry matches the key behind it
    assert ring.authenticate("nope-nope-nope-nope") is None
    assert "plain-key" not in repr(ring) and "plain-key" not in repr(entries)


def test_bare_64_hex_is_a_digest_too():
    digest = hashlib.sha256(b"k" * 24).hexdigest()
    assert KeyRing(parse_keys(json.dumps({digest: {"name": "n", "role": "reader"}}), "t")).authenticate("k" * 24)


@pytest.mark.parametrize("raw", [
    "not json", "[]", '{"short": {"name": "n", "role": "reader"}}',
    '{"long-enough-key-0123456789": {"name": "n", "role": "root"}}',
    '{"long-enough-key-0123456789": {"name": "", "role": "reader"}}',
    '{"long-enough-key-0123456789": {"name": "n"}}',
    '{"long-enough-key-0123456789": {"name": "n", "role": "reader", "extra": 1}}',
    '{"long-enough-key-0123456789": "reader"}',
    json.dumps({"sha256:" + "a" * 64: {"name": "a", "role": "reader"}, "a" * 64: {"name": "b", "role": "admin"}}),
])
def test_bad_key_configuration_is_rejected_without_echoing_a_key(raw):
    with pytest.raises(AuthConfigError) as info:
        parse_keys(raw, "CATALOG_AUTH_KEYS")
    assert "long-enough-key-0123456789" not in str(info.value)


def test_keys_from_a_file_and_group_readable_file_warns(tmp_path, caplog):
    path = tmp_path / "keys.json"
    path.write_text(KEY_JSON)
    path.chmod(0o644)
    with caplog.at_level(logging.WARNING, logger="a2ui.auth"):
        ring = build_keyring(None, path)
    assert len(ring) == 4 and any("accessible to group" in r.message for r in caplog.records)
    assert ring.authenticate(KEYS["admin"]) == Principal(NAMES["admin"], "admin")
    with pytest.raises(AuthConfigError):
        build_keyring(None, tmp_path / "missing.json")
    with pytest.raises(AuthConfigError, match="configured in CATALOG_AUTH_KEYS and"):
        build_keyring(KEY_JSON, path)


def test_extract_key_prefers_bearer_and_accepts_x_api_key():
    from starlette.datastructures import Headers

    assert extract_key(Headers({"authorization": "Bearer abc"})) == "abc"
    assert extract_key(Headers({"authorization": "bearer abc"})) == "abc"
    assert extract_key(Headers({"x-api-key": "xyz"})) == "xyz"
    assert extract_key(Headers({"authorization": "Bearer abc", "x-api-key": "xyz"})) == "abc"
    assert extract_key(Headers({"authorization": "Basic Zm9v", "x-api-key": "xyz"})) == "xyz"
    assert extract_key(Headers({"authorization": "Bearer "})) is None and extract_key(Headers({})) is None


def test_comparison_uses_hmac_compare_digest_against_every_entry(monkeypatch):
    calls = []
    real = hmac.compare_digest
    monkeypatch.setattr(auth_module.hmac, "compare_digest", lambda a, b: calls.append(1) or real(a, b))
    ring = KeyRing(parse_keys(KEY_JSON, "t"))
    assert ring.authenticate(KEYS["reader"]).role == "reader"
    assert len(calls) == 4  # no early exit after the first match


# ---- fail closed ------------------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["writes", "all"])
def test_auth_on_without_keys_refuses_startup(tmp_path, mode):
    with pytest.raises(AuthConfigError, match="refusing to start"):
        create_app(Settings(data_dir=tmp_path / "d", auth_mode=mode))
    with pytest.raises(AuthConfigError):
        create_app(Settings(data_dir=tmp_path / "d", auth_mode=mode, auth_keys="{}"))
    with pytest.raises(AuthConfigError):
        create_app(Settings(data_dir=tmp_path / "d", auth_mode=mode, auth_keys="garbage"))


def test_invalid_mode_is_rejected_by_settings(tmp_path):
    with pytest.raises(ValueError):
        Settings(data_dir=tmp_path, auth_mode="sometimes")


def test_disabled_mode_needs_no_keys_and_ignores_them(tmp_path):
    client, *_ = make_client(tmp_path, "disabled")
    assert client.get(f"{P}/components").status_code == 200
    assert client.get(f"{P}/components", headers={"Authorization": "Bearer garbage-garbage-garbage"}).status_code == 200
    assert client.post(f"{P}/versions", json={}).status_code == 201


# ---- the matrix: role x route group x mode -----------------------------------------------------------------
def _requests(client):
    """(group, send) pairs; every send is valid input so only authentication/authorisation can refuse it."""
    return [
        ("public", lambda h: client.get("/health", headers=h)),
        ("public", lambda h: client.get("/ready", headers=h)),
        ("read", lambda h: client.get(f"{P}/components", headers=h)),
        ("read", lambda h: client.get("/api/v1/catalog/components/Text", headers=h)),
        ("validate", lambda h: client.post(f"{P}/validate", json={"component": {"id": "k", "component": "Text", "text": "a"}}, headers=h)),
        ("draft_write", lambda h: client.post(f"{P}/drafts", json=card("Draft" + str(len(h))), headers=h)),
        ("publish", lambda h: client.post(f"{P}/versions", json={"version": "9.9.9"}, headers=h)),
        ("admin", lambda h: client.get("/api/v1/audit", headers=h)),
        ("admin", lambda h: client.get("/metrics", headers=h)),
    ]


MIN_ROLE = {"public": None, "read": "reader", "validate": "reader", "draft_write": "author", "publish": "publisher", "admin": "admin"}


def _required(mode, group):
    base = MIN_ROLE[group]
    if base is None or mode == "disabled":
        return None, False  # (role needed, authentication needed at all)
    if mode == "writes" and group in ("read", "validate"):
        return base, False
    return base, True


@pytest.mark.parametrize("mode", ["disabled", "writes", "all"])
@pytest.mark.parametrize("role", [None, *ROLES])
def test_role_by_group_by_mode_matrix(tmp_path, mode, role):
    client, *_ = make_client(tmp_path, mode)
    headers = bearer(role) if role else {}
    for group, send in _requests(client):
        needed, enforced = _required(mode, group)
        response = send(headers)
        where = f"{mode}/{role}/{group}"
        if not enforced:
            assert response.status_code not in (401, 403), where
        elif role is None:
            assert response.status_code == 401 and response.json()["code"] == "unauthenticated", where
            assert response.headers["www-authenticate"].startswith("Bearer"), where
        elif LEVEL[role] < LEVEL[needed]:
            body = response.json()
            assert response.status_code == 403 and body["code"] == "forbidden" and body["required_role"] == needed, where
            assert f"'{needed}'" in body["detail"], where
        else:
            assert response.status_code not in (401, 403), where


@pytest.mark.parametrize("mode", ["writes", "all"])
def test_invalid_key_is_401_with_invalid_token_challenge(tmp_path, mode):
    client, *_ = make_client(tmp_path, mode)
    r = client.post(f"{P}/versions", json={}, headers={"Authorization": "Bearer not-a-configured-key-000"})
    assert r.status_code == 401 and r.json()["code"] == "unauthenticated"
    assert 'error="invalid_token"' in r.headers["www-authenticate"] and r.json()["request_id"] == r.headers["x-request-id"]


def test_x_api_key_header_works_and_reads_are_open_in_writes_mode(tmp_path):
    client, *_ = make_client(tmp_path, "writes")
    assert client.get(f"{P}/components").status_code == 200  # reads open
    assert client.get(f"{P}/components", headers={"X-API-Key": "garbage-garbage-garbage"}).status_code == 200  # an unknown key on an open route is ignored
    assert client.post(f"{P}/versions", json={}).status_code == 401
    assert client.post(f"{P}/versions", json={}, headers={"X-API-Key": KEYS["publisher"]}).status_code == 201


def test_all_mode_protects_everything_but_health_and_ready_including_unknown_paths_and_docs(tmp_path):
    client, *_ = make_client(tmp_path, "all")
    for path in ("/api/v1/catalogs", "/openapi.json", "/docs", "/api/v1/nope", f"{P}/versions/1.0.0"):
        assert client.get(path).status_code == 401, path
    assert client.get("/health").status_code == 200 and client.get("/ready").status_code in (200, 503)
    assert client.get("/api/v1/nope", headers=bearer("reader")).status_code == 404  # authenticated: the normal 404


def test_unknown_write_path_fails_closed_in_writes_mode(tmp_path):
    client, *_ = make_client(tmp_path, "writes")
    assert client.post("/api/v1/whatever", json={}).status_code == 401
    assert client.get("/api/v1/whatever").status_code == 404


def test_auth_is_checked_before_the_body_is_parsed(tmp_path):
    client, *_ = make_client(tmp_path, "writes")
    r = client.post(f"{P}/versions", content=b"{not json", headers={"content-type": "application/json"})
    assert r.status_code == 401  # not 422
    r = client.post(f"{P}/versions", content=b"{not json", headers={**bearer("publisher"), "content-type": "application/json"})
    assert r.status_code == 422


def test_legacy_write_routes_need_publisher(tmp_path):
    client, *_ = make_client(tmp_path, "writes")
    assert client.post("/api/v1/catalog/components", json=card("LegacyOne"), headers=bearer("author")).status_code == 403
    assert client.post("/api/v1/catalog/components", json=card("LegacyOne"), headers=bearer("publisher")).status_code == 201
    assert client.delete("/api/v1/catalog/components/LegacyOne", headers=bearer("author")).status_code == 403
    assert client.delete("/api/v1/catalog/components/LegacyOne", headers=bearer("publisher")).status_code == 204


def test_each_write_route_has_its_documented_minimum_role(tmp_path):
    client, *_ = make_client(tmp_path, "writes")
    a, p = bearer("author"), bearer("publisher")
    assert client.post(f"{P}/drafts", json=card("W1"), headers=a).status_code == 201
    assert client.put(f"{P}/drafts/W1", json=card("W1"), headers=a).status_code == 200
    assert client.post(f"{P}/drafts/W1/publish", headers=a).status_code == 403
    assert client.post(f"{P}/drafts/W1/publish", headers=p).status_code == 201
    assert client.post(f"{P}/components/W1/deprecate", json={"reason": "x"}, headers=a).status_code == 403
    assert client.post(f"{P}/components/W1/deprecate", json={"reason": "x"}, headers=p).status_code == 200
    assert client.post(f"{P}/versions", json={"version": "5.0.0"}, headers=a).status_code == 403
    assert client.post(f"{P}/versions", json={"version": "5.0.0"}, headers=p).status_code == 201
    assert client.post(f"{P}/versions/5.0.0/deprecate", json={"reason": "x"}, headers=a).status_code == 403
    assert client.post(f"{P}/versions/5.0.0/deprecate", json={"reason": "x"}, headers=p).status_code == 200
    assert client.post(f"{P}/drafts", json=card("W2"), headers=a).status_code == 201
    assert client.delete(f"{P}/drafts/W2", headers=a).status_code == 204
    assert client.delete(f"{P}/components/W1", headers=a).status_code == 403
    assert client.delete(f"{P}/components/W1", headers=p).status_code == 204


# ---- keys never leak ---------------------------------------------------------------------------------------
def test_a_key_never_appears_in_logs_audit_errors_or_metrics(tmp_path):
    client, settings, _ = make_client(tmp_path, "writes")
    records: list[str] = []

    class Capture(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage() + (record.exc_text or ""))

    handler = Capture()
    root = logging.getLogger("a2ui")
    root.addHandler(handler)
    try:
        bodies = []
        for headers in (bearer("reader"), bearer("publisher"), {"X-API-Key": KEYS["admin"]}, {"Authorization": "Bearer bad-bad-bad-bad-bad-bad"}, {}):
            for response in (client.post(f"{P}/versions", json={}, headers=headers), client.post(f"{P}/drafts", json={"name": 1}, headers=headers),
                             client.get(f"{P}/components", headers=headers)):
                bodies.append(response.text + str(dict(response.headers)))
        bodies.append(client.get("/metrics", headers=bearer("admin")).text)
        bodies.append(client.get("/api/v1/audit", headers=bearer("admin")).text)
    finally:
        root.removeHandler(handler)
    blob = "\n".join(records + bodies) + (settings.data_dir / "audit.jsonl").read_text()
    for secret in [*KEYS.values(), "bad-bad-bad-bad-bad-bad"]:
        assert secret not in blob
        assert digest_of(secret) not in blob  # nor its digest
    assert records, "the access log must have produced lines"
    assert NAMES["publisher"] in blob  # the name is what identifies the actor


def test_audit_actor_is_name_and_role_only(tmp_path):
    client, settings, _ = make_client(tmp_path, "writes")
    client.post(f"{P}/versions", json={"version": "2.0.0"}, headers={"X-API-Key": KEYS["publisher"]})
    actors = {json.dumps(r["actor"], sort_keys=True) for r in audit_records(settings)}
    assert actors == {json.dumps({"name": NAMES["publisher"], "role": "publisher"}, sort_keys=True)}
