"""The catalogue hash. It must equal `hashCatalogue` in ARKA's `@arka/a2ui-catalog` package.

sha256 (lowercase hex) of the document serialised as compact JSON, UTF-8, object keys sorted at every level, non-ASCII
characters not escaped. The hash covers the whole served document and is never stored inside it.

For every document made of strings, booleans, null, integers, arrays and objects this is byte-for-byte
`json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`. Python and JavaScript differ in a few corner
cases, and the hash is only useful if both sides agree, so this serialiser follows the JavaScript side (ARKA's
`JSON.stringify` over key-sorted objects) and refuses what cannot be reproduced there instead of hashing it differently:

* Object keys are ordered by UTF-16 code unit, as JavaScript does, not by code point (they differ for characters above
  U+FFFF against U+E000..U+FFFF).
* Numbers are written with the ECMAScript `Number::toString` rules: `1.0` is `1`, `-0.0` is `0`, `1e16` is
  `10000000000000000`, `1e21` is `1e+21`, `1e-7` is `1e-7` (Python would write `1.0`, `-0.0`, `1e+16`, `1e+21`, `1e-07`).
* Integers beyond +/-(2**53 - 1) are rejected: JavaScript would round them, so the two sides could never agree.
* NaN and the infinities, non-string keys and lone surrogates in strings are rejected (JSON cannot carry the first
  two; ARKA throws on them; JavaScript escapes a lone surrogate where Python would fail to encode it).
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

MAX_SAFE_INTEGER = 2**53 - 1
_JS_EXPONENT_LIMIT = 21  # ECMAScript switches to exponent notation above 10**21 and below 10**-6


class CanonicalizationError(ValueError):
    """The value cannot be given one canonical form that Python and JavaScript agree on."""


def _js_number(value: float) -> str:
    if not math.isfinite(value):
        raise CanonicalizationError(f"{value!r} is not a finite number")
    if value == 0:
        return "0"  # also -0.0: JSON.stringify(-0) is "0"
    sign = "-" if value < 0 else ""
    mantissa, _, exponent = repr(abs(value)).partition("e")  # Python's repr, like JavaScript's, is the shortest round-trip form
    whole, _, fraction = mantissa.partition(".")
    digits = (whole + fraction).lstrip("0")
    point = len(whole) + (int(exponent) if exponent else 0) - (len(whole + fraction) - len((whole + fraction).lstrip("0")))
    digits = digits.rstrip("0")
    count = len(digits)
    if count <= point <= _JS_EXPONENT_LIMIT:
        body = digits + "0" * (point - count)
    elif 0 < point <= _JS_EXPONENT_LIMIT:
        body = digits[:point] + "." + digits[point:]
    elif -6 < point <= 0:
        body = "0." + "0" * (-point) + digits
    else:
        shown = point - 1
        tail = ("+" if shown >= 0 else "-") + str(abs(shown))
        body = digits + "e" + tail if count == 1 else digits[0] + "." + digits[1:] + "e" + tail
    return sign + body


def _string(value: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise CanonicalizationError("a string contains a lone surrogate and has no UTF-8 form") from None
    return json.dumps(value, ensure_ascii=False)


def _write(value: Any, out: list[str]) -> None:
    if value is None:
        out.append("null")
    elif value is True:
        out.append("true")
    elif value is False:
        out.append("false")
    elif isinstance(value, str):
        out.append(_string(value))
    elif isinstance(value, int):
        if abs(value) > MAX_SAFE_INTEGER:
            raise CanonicalizationError(f"integer {value} is beyond +/-(2**53 - 1) and would not survive JavaScript")
        out.append(str(value))
    elif isinstance(value, float):
        out.append(_js_number(value))
    elif isinstance(value, (list, tuple)):
        out.append("[")
        for i, item in enumerate(value):
            if i:
                out.append(",")
            _write(item, out)
        out.append("]")
    elif isinstance(value, dict):
        if not all(isinstance(k, str) for k in value):
            raise CanonicalizationError("object keys must be strings")
        out.append("{")
        for i, key in enumerate(sorted(value, key=lambda k: k.encode("utf-16-be", "surrogatepass"))):
            if i:
                out.append(",")
            out.append(_string(key))
            out.append(":")
            _write(value[key], out)
        out.append("}")
    else:
        raise CanonicalizationError(f"{type(value).__name__} is not a JSON value")


def canonical_json(document: Any) -> str:
    out: list[str] = []
    _write(document, out)
    return "".join(out)


def sha256_of(document: Any) -> str:
    return hashlib.sha256(canonical_json(document).encode("utf-8")).hexdigest()
