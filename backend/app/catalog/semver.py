"""A small SemVer 2.0.0 parser and comparator (no external library).

Precedence follows the specification: major, minor and patch compare numerically; a version with a pre-release is lower
than the same version without one; pre-release identifiers compare one by one (numeric < alphanumeric, numbers by value,
text in ASCII order, a shorter list is lower when all earlier identifiers are equal). Build metadata does not take part in
precedence; versions that differ only in build metadata are ordered by their text so that sorting is deterministic.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import total_ordering

_IDENT = r"[0-9A-Za-z-]+"
SEMVER_PATTERN = (
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    rf"(?:-({_IDENT}(?:\.{_IDENT})*))?"
    rf"(?:\+({_IDENT}(?:\.{_IDENT})*))?$"
)
_RE = re.compile(SEMVER_PATTERN)


def is_semver(text: str) -> bool:
    return isinstance(text, str) and _RE.match(text) is not None


@total_ordering
@dataclass(frozen=True)
class SemVer:
    major: int
    minor: int
    patch: int
    prerelease: tuple[str, ...]
    build: tuple[str, ...]
    text: str

    @classmethod
    def parse(cls, text: str) -> SemVer:
        """Raises ValueError when `text` is not a SemVer 2.0.0 version."""
        match = _RE.match(text) if isinstance(text, str) else None
        if match is None:
            raise ValueError(f"{text!r} is not a semantic version (x.y.z, optional -prerelease and +build)")
        major, minor, patch, pre, build = match.groups()
        return cls(int(major), int(minor), int(patch), tuple(pre.split(".")) if pre else (), tuple(build.split(".")) if build else (), text)

    @classmethod
    def parse_lenient(cls, text: str) -> SemVer:
        """Like `parse`, but also accepts what `ComponentCreate.version` has always accepted (numeric parts with leading
        zeros). Used only to order component versions."""
        try:
            return cls.parse(text)
        except ValueError:
            match = re.match(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+?))?(?:\+([0-9A-Za-z.-]+))?$", text or "")
            if match is None:
                raise
            major, minor, patch, pre, build = match.groups()
            return cls(int(major), int(minor), int(patch), tuple(pre.split(".")) if pre else (), tuple(build.split(".")) if build else (), text)

    def _key(self) -> tuple:
        # No pre-release sorts after any pre-release of the same x.y.z.
        pre = (1,) if not self.prerelease else (0, tuple((0, int(i), "") if i.isdigit() else (1, 0, i) for i in self.prerelease))
        return (self.major, self.minor, self.patch, pre, self.text)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented
        return self._key() < other._key()

    def __eq__(self, other: object) -> bool:
        return isinstance(other, SemVer) and self.text == other.text

    def __hash__(self) -> int:
        return hash(self.text)


def sort_key(text: str) -> SemVer:
    return SemVer.parse(text)
