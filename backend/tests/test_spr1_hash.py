"""SPR 1: the catalogue hash. Python must agree with ARKA's `hashCatalogue` (checked by running ARKA's own code in Node)
and the live `arka` document must be byte-identical to the baseline service's."""

import json
import math
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from app.catalog.hashing import MAX_SAFE_INTEGER, CanonicalizationError, canonical_json, sha256_of

GOLDEN = Path(__file__).parent / "golden"
ARKA_LOCK_HASH = "e2ee8e1dd1dd380c46c17f4e4b63dd12ce3816fc8c0dcd5fa12256f844da5e84"
# The ARKA checkout is read-only input and is named by ARKA_ROOT; without it the ARKA-side checks are skipped.
ARKA_ROOT = Path(os.environ["ARKA_ROOT"]) if os.environ.get("ARKA_ROOT") else None
ARKA_CATALOGUE_TS = ARKA_ROOT / "packages/typescript/a2ui-catalog/src/catalogue.ts" if ARKA_ROOT else None
ARKA_LOCK = ARKA_ROOT / "contracts/registry/a2ui-analytics-catalog.lock.json" if ARKA_ROOT else None
HARNESS = Path(__file__).parent / "support" / "ts_catalogue_check.mjs"


def json_dumps_rule(doc) -> str:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# ---- the live arka document is unchanged --------------------------------------------------------------
def test_arka_document_hash_is_the_one_in_arkas_lock(hclient):
    r = hclient.get("/api/v1/catalogs/arka")
    assert sha256_of(r.json()) == ARKA_LOCK_HASH
    assert r.headers["x-catalog-sha256"] == ARKA_LOCK_HASH


def test_arka_document_is_byte_identical_to_the_baseline_service(hclient):
    """tests/golden/arka_catalog_1_9_0.json is the body the unmodified (pre-SPR 1) service served."""
    assert hclient.get("/api/v1/catalogs/arka").content == (GOLDEN / "arka_catalog_1_9_0.json").read_bytes()


def test_default_document_is_byte_identical_to_the_baseline_service(hclient):
    assert hclient.get("/api/v1/catalogs/default").content == (GOLDEN / "default_catalog_served.json").read_bytes()


def test_the_hash_is_never_stored_inside_a_document(hclient):
    for slug in ("default", "arka"):
        body = hclient.get(f"/api/v1/catalogs/{slug}").json()
        assert not any("sha256" in key.lower() or key.lower() == "hash" for key in body)
        assert sha256_of(body) not in json.dumps(body)


def test_live_catalog_body_is_unchanged_and_carries_only_the_hash_header(hclient):
    r = hclient.get("/api/v1/catalogs/default")
    assert r.headers["x-catalog-sha256"] == sha256_of(r.json())
    legacy = hclient.get("/api/v1/catalog")
    assert legacy.json() == r.json()


# ---- the rule --------------------------------------------------------------------------------------
@pytest.mark.parametrize("doc", [
    {}, [], {"a": 1, "b": [True, False, None], "c": {"z": "é", "a": "日本語 😀"}}, {"n": [0, -1, 42, MAX_SAFE_INTEGER, -MAX_SAFE_INTEGER]},
    {"s": "\u0001\u001f\"\\\n\r\t\b\f\u007f "},
], ids=str)
def test_for_documents_without_floats_the_rule_is_json_dumps(doc):
    assert canonical_json(doc) == json_dumps_rule(doc)


def test_the_live_documents_follow_the_json_dumps_rule(hclient):
    for slug in ("default", "arka"):
        body = hclient.get(f"/api/v1/catalogs/{slug}").json()
        assert canonical_json(body) == json_dumps_rule(body)


def test_key_order_does_not_matter():
    a = {"b": {"z": 1, "a": [{"y": 1, "x": 2}]}, "a": None}
    b = {"a": None, "b": {"a": [{"x": 2, "y": 1}], "z": 1}}
    assert canonical_json(a) == canonical_json(b) and sha256_of(a) == sha256_of(b)


# ---- known Python / JavaScript divergences, handled deliberately ---------------------------------------
@pytest.mark.parametrize("number, expected", [
    (1.5, "1.5"), (1.0, "1"), (-0.0, "0"), (100.0, "100"), (1e16, "10000000000000000"), (1e21, "1e+21"), (1e-7, "1e-7"),
    (1e-6, "0.000001"), (123456789012345680000.0, "123456789012345680000"), (5e-324, "5e-324"), (-2.5e-10, "-2.5e-10"),
])
def test_floats_are_written_the_way_javascript_writes_them(number, expected):
    assert canonical_json(number) == expected  # differs from json.dumps for 1.0, -0.0, 1e16, 1e-07


@pytest.mark.parametrize("bad", [
    float("nan"), float("inf"), -math.inf, MAX_SAFE_INTEGER + 1, -(MAX_SAFE_INTEGER + 1), 10**30, {1: "x"}, {"s": "\ud800"}, object(), b"x",
], ids=repr)
def test_values_the_two_languages_cannot_agree_on_are_rejected(bad):
    with pytest.raises(CanonicalizationError):
        canonical_json({"v": bad} if not isinstance(bad, dict) else bad)


def test_keys_are_ordered_by_utf16_code_unit_like_javascript():
    # U+1F600 is the surrogate pair D83D DE00, which sorts BEFORE U+FF5E in UTF-16, but after it by code point.
    doc = {"～": 1, "\U0001F600": 2, "a": 3}
    assert list(json.loads(canonical_json(doc))) == ["a", "\U0001F600", "～"]
    assert list(json.loads(json_dumps_rule(doc))) == ["a", "～", "\U0001F600"]  # the plain rule would disagree with JS


# ---- cross-check against ARKA's own TypeScript, run in Node --------------------------------------------
CORPUS = {
    "empty object": "{}",
    "empty array": "[]",
    "non-ascii": '{"s":"héllo wörld ñ 日本語 ß"}',
    "emoji": '{"e":"\\ud83d\\ude00\\ud83d\\udc4d\\ud83c\\udffd","family":"\\ud83d\\udc68\\u200d\\ud83d\\udc69\\u200d\\ud83d\\udc67"}',
    "combining": '{"c":"e\\u0301 vs \\u00e9","d":"a\\u030a\\u0308"}',
    "astral": '{"a":"\\ud835\\udd38\\ud800\\udf48 \\ud83d\\ude00"}',
    "control escapes": '{"c":"\\u0000\\u0001\\u001f\\"\\\\\\n\\r\\t\\b\\f\\u007f\\u2028\\u2029\\/"}',
    "integers": '{"i":[0,1,-1,42,-42,9007199254740991,-9007199254740991]}',
    "negative zero": '{"z":[-0,0]}',
    "floats": '{"f":[1.5,-0.5,0.1,100.0,1.0,1e16,1e21,1e-7,0.000001,1.2345678901234568e20,5e-324,1.7976931348623157e308,1e300,12345.678]}',
    "booleans and nulls": '{"t":true,"f":false,"n":null,"l":[true,false,null]}',
    "nested order A": '{"b":{"z":1,"a":[{"y":1,"x":2}]},"a":null,"c":{"k2":{"b":1,"a":2},"k1":[]}}',
    "nested order B": '{"c":{"k1":[],"k2":{"a":2,"b":1}},"a":null,"b":{"a":[{"x":2,"y":1}],"z":1}}',
    "astral keys": '{"\\ud83d\\ude00":1,"\\uff5e":2,"a":3,"\\ue000":4,"\\ud835\\udd38":5,"\\uffff":6}',
    "arka live document": (GOLDEN / "arka_catalog_1_9_0.json").read_text(encoding="utf-8"),
    "default live document": (GOLDEN / "default_catalog_served.json").read_text(encoding="utf-8"),
}

needs_arka_ts = pytest.mark.skipif(
    shutil.which("node") is None
    or ARKA_ROOT is None
    or not ARKA_CATALOGUE_TS.exists()
    or not ARKA_LOCK.exists(),
    reason="Node, or ARKA_ROOT naming a read-only ARKA checkout, is not available",
)


def run_node(payload: dict) -> dict:
    env = {"ARKA_CATALOGUE_TS": str(ARKA_CATALOGUE_TS), "PATH": os.environ.get("PATH", "")}
    done = subprocess.run(
        [shutil.which("node"), "--no-warnings", "--experimental-transform-types", str(HARNESS)], input=json.dumps(payload),
        capture_output=True, text=True, env=env, timeout=60, check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_arka_ts
def test_python_hash_equals_arkas_typescript_hash_for_the_whole_corpus():
    names = list(CORPUS)
    node = run_node({"mode": "hash", "texts": [CORPUS[n] for n in names]})
    for name, ts_hash, ts_canonical in zip(names, node["hashes"], node["canonical"], strict=True):
        doc = json.loads(CORPUS[name])
        assert canonical_json(doc) == ts_canonical, f"canonical form differs for: {name}"
        assert sha256_of(doc) == ts_hash, f"hash differs for: {name}"
    assert sha256_of(json.loads(CORPUS["nested order A"])) == sha256_of(json.loads(CORPUS["nested order B"]))


@needs_arka_ts
def test_the_lock_hash_is_what_arkas_typescript_computes_for_the_served_arka_document():
    lock = json.loads(ARKA_LOCK.read_text())
    assert lock["sha256"] == ARKA_LOCK_HASH
    node = run_node({"mode": "hash", "texts": [CORPUS["arka live document"]]})
    assert node["hashes"] == [ARKA_LOCK_HASH]


@needs_arka_ts
def test_arkas_verify_against_pin_accepts_the_new_services_output(hclient):
    lock = json.loads(ARKA_LOCK.read_text())
    pin = {k: lock[k] for k in ("catalogId", "catalogVersion", "protocolVersion", "components", "sha256")}
    served = hclient.get("/api/v1/catalogs/arka").json()
    result = run_node({"mode": "verify", "document": served, "pin": pin, "expected": lock["components"]})
    assert result["ok"] is True and result["result"]["sha256"] == ARKA_LOCK_HASH

    # and the published 1.9.0 snapshot of the live document is the very same document
    published = hclient.post("/api/v1/catalogs/arka/versions", json={}).json()
    assert published["version"] == "1.9.0" and published["sha256"] == ARKA_LOCK_HASH
    again = run_node({"mode": "verify", "document": published["document"], "pin": pin, "expected": lock["components"]})
    assert again["ok"] is True

    tampered = json.loads(json.dumps(served))
    tampered["title"] = "changed"
    assert run_node({"mode": "verify", "document": tampered, "pin": pin, "expected": lock["components"]})["ok"] is False
