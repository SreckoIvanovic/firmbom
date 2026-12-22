"""Decide with the help of a linker map which components are in the firmware."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from firmbom.linkmap import LinkMap
from firmbom.locate import IGNORED_FOLDERS
from firmbom.scan import EXTRA_COPY, Component, Linkage, Project

_SOURCE_SUFFIXES = {".c", ".cc", ".cpp", ".cxx", ".s", ".asm"}

# Object files that only this component has. Used if its sources are not in the project.
# The "msp" and "timebase" files are named like the HAL, but belong to the user's code.
_CHARACTERISTIC = {
    "hal": r"stm32{family}xx?_(hal(?!_msp|_timebase)|ll)(_\w+)?",
    "cmsis-device": r"(system|startup)_stm32{family}\w*",
    "usb-device": r"usbd_(core|ctlreq|ioreq)",
    "freertos": r"tasks",
}


def apply_map(project: Project, link_map: LinkMap, map_path: Path) -> None:
    """Set the linkage of every component."""
    resolver = _Resolver(project.root, map_path)
    built_from: dict[str, set[str]] = {}  # object -> sources it can come from
    foreign: list[str] = []  # stems of objects whose source is not in the project
    for name in link_map.objects:
        folders, stem = _split(name)
        sources = resolver.sources(folders, stem)
        if sources:
            built_from[name] = sources
        else:
            foreign.append(stem)

    project.map_file = map_path.name
    if link_map.merged:
        project.warnings.append(
            f"{map_path.name}: link-time optimization or a unity build hides "
            "which files are in the firmware"
        )
    elif not built_from:
        project.warnings.append(
            f"{map_path.name} names no file of this project; it belongs to something else"
        )
    readable = bool(built_from) and not link_map.merged

    for component in project.components:
        component.linkage = Linkage.UNKNOWN
        if component.kind == "cmsis-core":
            component.linkage_note = "consists of headers, which a map file does not show"
        elif readable:
            _decide(component, project.components, built_from, foreign)
        if component.linkage is not Linkage.UNKNOWN and EXTRA_COPY in component.warnings:
            component.warnings.remove(EXTRA_COPY)


def _decide(
    component: Component,
    components: list[Component],
    built_from: dict[str, set[str]],
    foreign: list[str],
) -> None:
    pattern = re.compile(
        _CHARACTERISTIC[component.kind].format(family=component.family), re.IGNORECASE
    )
    own = set(component.sources)
    if component.kind == "cmsis-device" and not any(
        c is not component and c.table_key == component.table_key for c in components
    ):
        # CubeMX puts the startup and system files next to the user's code.
        own |= {
            source
            for sources in built_from.values()
            for source in sources
            if pattern.fullmatch(PurePosixPath(source).stem)
        }

    certain = {s for sources in built_from.values() if sources <= own for s in sources}
    possible = any(sources & own for sources in built_from.values())
    missing = sorted({stem for stem in foreign if pattern.fullmatch(stem)})

    if certain:
        component.linkage = Linkage.LINKED
        component.linked_files = sorted(certain)
        if missing:
            component.warnings.append(
                f"the map file also lists {', '.join(missing)}, which the project does not "
                "contain; it may come from another state of the project"
            )
    elif possible:
        component.linkage_note = "the map file does not tell which copy was used"
    elif missing:
        if component.folders:
            component.linkage_note = (
                f"the map file lists {', '.join(missing)}, but not from this folder"
            )
        else:
            component.linkage = Linkage.LINKED
    elif component.kind == "cmsis-device":
        component.linkage_note = "only its headers may be in use, which a map file does not show"
    elif component.kind == "hal" and component.has_inline_code:
        component.linkage_note = "low-layer functions in its headers may be in use"
    elif component.sources or not component.folders:
        component.linkage = Linkage.NOT_LINKED
    else:
        component.linkage_note = "no source files of it are in the project"


def _split(name: str) -> tuple[list[str], str]:
    """Folders and stem of an object: "./Src/a.o", "lib.a(a.o)" or "x.dir/Src/a.c.obj"."""
    archive = re.fullmatch(r"(.*)\((.+)\)", name)
    if archive:
        name = f"{archive[1]}/{archive[2]}"
    *folders, file = re.split(r"[\\/]", name)
    stem = re.sub(r"\.(o|obj)$", "", file, flags=re.IGNORECASE)
    stem = re.sub(r"\.(c|cc|cpp|cxx|s|asm)$", "", stem, flags=re.IGNORECASE)
    return [f for f in folders if f not in ("", ".", "..")], stem


class _Resolver:
    """Find the project source an object was built from."""

    def __init__(self, root: Path, map_path: Path):
        self._by_stem: dict[str, list[PurePosixPath]] = {}
        for name, folders, files in os.walk(root):
            folders[:] = [f for f in folders if f not in IGNORED_FOLDERS]
            place = PurePosixPath(Path(name).relative_to(root).as_posix())
            for file in files:
                path = place / file
                if path.suffix.lower() in _SOURCE_SUFFIXES:
                    self._by_stem.setdefault(path.stem.lower(), []).append(path)
        # Build tools mirror the source tree below one of the folders around the map file.
        location = map_path.resolve().parent
        self._bases: list[PurePosixPath] = []
        if location.is_relative_to(root):
            place = PurePosixPath(location.relative_to(root).as_posix())
            self._bases = [place, *place.parents]

    def sources(self, folders: list[str], stem: str) -> set[str]:
        """The source, or all that fit equally well. Empty if there is none."""
        candidates = self._by_stem.get(stem.lower(), [])
        if not candidates:
            # Keil numbers objects with the same name: main.o, main_1.o
            candidates = self._by_stem.get(re.sub(r"_\d$", "", stem.lower()), [])
        if len(candidates) > 1 and folders:
            for base in self._bases:
                mirrored = base.joinpath(*folders)
                exact = [c for c in candidates if c.parent == mirrored]
                if exact:
                    return _names(exact)
            wanted = {f.lower() for f in folders}
            shared = [len(wanted & {p.lower() for p in c.parent.parts}) for c in candidates]
            candidates = [c for c, n in zip(candidates, shared) if n == max(shared)]
        return _names(candidates)


def _names(paths: Iterable[PurePosixPath]) -> set[str]:
    return {path.as_posix() for path in paths}
