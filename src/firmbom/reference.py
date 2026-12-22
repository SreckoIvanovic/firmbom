"""Published ST releases and comparison of project files against them."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cached_property
from importlib import resources
from pathlib import Path

SOURCE_SUFFIXES = {".c", ".h", ".s"}


@dataclass(frozen=True)
class Reference:
    """One published state of a component."""

    version: str
    repo: str
    ref: str
    commit: str
    declared: str | None = None  # set when the source states another version
    untagged: bool = False  # shipped in a package but never tagged as a release
    package: str | None = None

    @property
    def label(self) -> str:
        if self.untagged:
            return f"untagged {self.version} from {self.package} ({self.commit[:7]})"
        return f"{self.repo} {self.ref}"

    @property
    def stated(self) -> str:
        """Version that the source files of this release state."""
        return self.declared or self.version


@dataclass(frozen=True)
class SourceFolder:
    """A project folder and the place of its files inside a component."""

    path: Path
    prefix: str = ""  # path inside the component that the folder stands for
    loose: bool = False  # files may be arranged differently and mixed with others


@dataclass(frozen=True)
class ProjectFile:
    path: str  # relative to the project, for messages
    key: str  # relative to the component, for lookup
    hashes: frozenset[str]


@dataclass
class Comparison:
    """How the project's copy of a component relates to every known release."""

    references: list[Reference]
    files: list[ProjectFile]  # files that exist in at least one release
    added: list[ProjectFile]  # source files that exist in no release
    known: dict[str, dict[str, list[int]]] = field(repr=False)

    @cached_property
    def _matches(self) -> list[set[int]]:
        """For every file, the indexes of releases with identical content."""
        return [{i for h in f.hashes for i in self.known[f.key].get(h, ())} for f in self.files]

    def same(self, reference: Reference) -> int:
        index = self.references.index(reference)
        return sum(index in m for m in self._matches)

    @cached_property
    def identical(self) -> list[Reference]:
        """Releases whose content equals every compared file."""
        if not self.files:
            return []
        common = set.intersection(*self._matches)
        return [self.references[i] for i in sorted(common)]

    def closest(self, among: list[Reference] | None = None) -> Reference | None:
        """Release sharing the most files; tagged releases win ties."""
        candidates = self.references if among is None else among
        ranked = max(candidates, key=lambda r: (self.same(r), not r.untagged), default=None)
        return ranked if ranked and self.same(ranked) else None

    def differing(self, reference: Reference) -> list[tuple[ProjectFile, list[str]]]:
        """Files unlike `reference`, each with the ST versions it does equal."""
        index = self.references.index(reference)
        return [
            (f, sorted({self.references[i].version for i in m}))
            for f, m in zip(self.files, self._matches)
            if index not in m
        ]


class ReferenceTable:
    def __init__(self, data: dict):
        self._data = data

    @classmethod
    def load(cls) -> ReferenceTable:
        source = resources.files("firmbom") / "data" / "st_reference.json"
        return cls(json.loads(source.read_text(encoding="utf-8")))

    def references(self, component: str) -> list[Reference]:
        entry = self._data["components"].get(component)
        return [Reference(**r) for r in entry["references"]] if entry else []

    def has_package_family(self, family: str) -> bool:
        return family in self._data["packages"]

    def predates_packages(self, family: str, version: str) -> bool:
        """True if the package is older than any that ST has published on GitHub."""

        def key(text: str) -> list[int]:
            return [int(n) for n in text.split(".")]

        known = self._data["packages"].get(family, {})
        return bool(known) and key(version) < min(map(key, known))

    def packaged(self, family: str, version: str) -> dict[str, Reference] | None:
        """Component references shipped in an STM32Cube package, if it is known."""
        package = self._data["packages"].get(family, {}).get(version)
        if package is None:
            return None
        return {c: self.references(c)[i] for c, i in package["components"].items()}

    def repository(self, family: str, kind: str) -> str | None:
        return self._data["families"].get(family.lower(), {}).get(kind)

    def release_tag(self, repo: str | None, version: str) -> str | None:
        """Published tag of `version`, or None when there is no such release."""
        return next((t for t in self._data["tags"].get(repo, ()) if t[1:] == version), None)

    def also_declared_by(self, repo: str | None, version: str) -> list[str]:
        """Other releases of `repo` whose source wrongly declares `version`."""
        return [t for t, d in self._data["misdeclared"].get(repo, {}).items() if d == version]

    def compare(self, component: str, root: Path, folders: list[SourceFolder]) -> Comparison | None:
        """Compare all files of a component; None if no releases are known."""
        entry = self._data["components"].get(component)
        if entry is None:
            return None
        files, added = [], []
        for folder in folders:
            candidates = _LooseLookup(entry["files"]) if folder.loose else None
            for path in sorted(p for p in folder.path.rglob("*") if p.is_file()):
                inside = path.relative_to(folder.path).as_posix()
                name = path.relative_to(root).as_posix()
                if candidates:
                    keys = candidates(folder.prefix, inside)
                    if keys:
                        hashes = blob_ids(path.read_bytes())
                        same = [k for k in keys if hashes & entry["files"][k].keys()]
                        # Startup and system files are templates that projects adapt.
                        if same or not all("/Templates/" in k for k in keys):
                            files.append(ProjectFile(name, (same or keys)[0], hashes))
                    continue
                key = folder.prefix + inside
                if not key.startswith(tuple(entry["include"])) or key.startswith(
                    tuple(entry["exclude"])
                ):
                    continue
                if key in entry["files"]:
                    files.append(ProjectFile(name, key, blob_ids(path.read_bytes())))
                elif path.suffix.lower() in SOURCE_SUFFIXES:
                    added.append(ProjectFile(name, key, frozenset()))
        return Comparison(self.references(component), files, added, entry["files"])


class _LooseLookup:
    """Find the published paths a file can have come from if folders were rearranged."""

    def __init__(self, published: Iterable[str]):
        self._by_path: dict[str, list[str]] = {}
        self._by_name: dict[str, list[str]] = {}
        for path in published:
            self._by_path.setdefault(path.lower(), []).append(path)
            self._by_name.setdefault(path.rsplit("/", 1)[-1].lower(), []).append(path)

    def __call__(self, prefix: str, inside: str) -> list[str]:
        matches = self._by_path.get((prefix + inside).lower(), [])
        if not matches and "/" not in inside:
            matches = self._by_name.get(inside.lower(), [])
        return matches


def blob_ids(content: bytes) -> frozenset[str]:
    """Git blob ids of the content as is, with LF and with CRLF line endings.

    CubeMX, Git and ST's archives disagree on line endings, which does not make
    a file modified.
    """
    lf = content.replace(b"\r\n", b"\n")
    variants = {content, lf, lf.replace(b"\n", b"\r\n")}
    return frozenset(
        # Git object ids are SHA-1; used to identify files, not for security.
        hashlib.sha1(b"blob %d\0" % len(v) + v, usedforsecurity=False).hexdigest()
        for v in variants
    )
