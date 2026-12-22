"""Find third-party components in a CubeMX project and establish their versions."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from firmbom import versions
from firmbom.ioc import Ioc, read_ioc
from firmbom.locate import DEVICE_FOLDER, HAL_FOLDER, Copy, find_copies, subfolder
from firmbom.reference import Comparison, Reference, ReferenceTable, SourceFolder

UPSTREAM_FREERTOS = "FreeRTOS/FreeRTOS-Kernel"
EXTRA_COPY = "copy outside the folders that CubeMX manages; it may not be part of the firmware"


class Linkage(str, Enum):
    """Whether code of a component is in the firmware, according to a linker map."""

    LINKED = "linked"
    NOT_LINKED = "not-linked"
    UNKNOWN = "unknown"


class ScanError(Exception):
    """The input is not something that can be scanned."""


class Status(str, Enum):
    CONFIRMED = "confirmed-by-hash"
    READ = "read-from-file"
    DERIVED = "derived-from-package"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Evidence:
    kind: Status  # what this piece of evidence would support on its own
    source: str  # file, release or package it comes from
    version: str
    detail: str = ""


@dataclass
class Component:
    kind: str  # "hal", "cmsis-device", "cmsis-core", "usb-device", "freertos"
    name: str
    table_key: str
    repo: str | None
    folders: list[SourceFolder]
    extra: bool = False  # a copy besides the one that CubeMX manages
    version: str | None = None
    status: Status = Status.UNKNOWN
    reference: Reference | None = None  # exact published state, if established
    baseline: Reference | None = None  # closest release when the files match none
    differing: list[tuple[str, list[str]]] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    compared: int = 0
    evidence: list[Evidence] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)  # folders, relative to the project
    sources: list[str] = field(default_factory=list)  # files that can be compiled
    has_inline_code: bool = False  # headers that can add code without a source file
    linkage: Linkage | None = None  # None without a map file
    linkage_note: str | None = None
    linked_files: list[str] = field(default_factory=list)

    @property
    def ref(self) -> str:
        """Identifier that is unique within the project."""
        return f"{self.table_key}@{self.locations[0]}" if self.extra else self.table_key

    @property
    def family(self) -> str:
        """Such as "f3". Meaningless for components that all families share."""
        return self.table_key.rsplit("-", 1)[-1]


@dataclass
class Project:
    root: Path
    name: str
    ioc: Ioc | None
    components: list[Component]
    warnings: list[str]
    map_file: str | None = None


def scan(path: Path, table: ReferenceTable | None = None) -> Project:
    table = table or ReferenceTable.load()
    root, ioc_path = _locate(path)
    ioc = read_ioc(ioc_path) if ioc_path else None
    warnings = []
    if ioc is None:
        warnings.append("no .ioc file found; versions cannot be derived from an ST package")

    components = _find_components(root, ioc, table)
    if not components:
        raise ScanError(f"{root} has no .ioc file and no known Drivers or Middlewares content")

    packaged = _packaged_components(ioc, table, warnings)
    for component in components:
        component.locations = [f.path.relative_to(root).as_posix() for f in component.folders]
        # The package says nothing about copies that CubeMX did not put there.
        shipped = None if component.extra else packaged.get(component.table_key)
        _establish_version(component, root, ioc, shipped, table)
    return Project(root, ioc.project_name if ioc else root.name, ioc, components, warnings)


def _locate(path: Path) -> tuple[Path, Path | None]:
    path = path.resolve()
    if path.is_file():
        if path.suffix.lower() != ".ioc":
            raise ScanError(f"{path} is not a project folder or an .ioc file")
        return path.parent, path
    if not path.is_dir():
        raise ScanError(f"{path} does not exist")
    found = sorted(path.glob("*.ioc"))
    if len(found) > 1:
        names = ", ".join(p.name for p in found)
        raise ScanError(f"{path} has several .ioc files ({names}); pass the one to use")
    return path, found[0] if found else None


# --- detection --------------------------------------------------------------


_KINDS = ("hal", "cmsis-device", "cmsis-core", "usb-device", "freertos")
_SHARED = {
    "cmsis-core": ("CMSIS-Core", "ARM-software/CMSIS_5"),
    "usb-device": ("STM32_USB_Device_Library", "STMicroelectronics/stm32-mw-usb-device"),
    "freertos": ("FreeRTOS-Kernel", UPSTREAM_FREERTOS),
}


def _find_components(root: Path, ioc: Ioc | None, table: ReferenceTable) -> list[Component]:
    """Components in the project tree, plus those the .ioc file requires."""
    found = _standard_components(root, table)
    copies = find_copies(root, [(c.kind, f.path) for c in found for f in c.folders])

    if ioc is None:
        # Nothing says what the project needs, so a library that exists once is simply used.
        keys = [c.table_key for c in found]
        keys += [_component(c.kind, c.family, (), table).table_key for c in copies]
        for copy in list(copies):
            component = _component(copy.kind, copy.family, copy.folders, table)
            if keys.count(component.table_key) == 1:
                copies.remove(copy)
                found.append(component)

    for kind, family in _required(ioc):
        if any(c.kind == kind for c in found):
            continue
        moved = [
            c
            for c in copies
            if c.kind == kind
            and c.family in (None, (family or "").lower())
            and not c.subproject
            and not ioc.references_package
        ]
        if len(moved) == 1:  # the libraries were moved out of the usual folders
            copies.remove(moved[0])
            found.append(_component(kind, family, moved[0].folders, table))
        elif not moved:
            found.append(_component(kind, family, (), table))
        # With several candidates, none can be said to be the one in use.

    found.sort(key=lambda c: _KINDS.index(c.kind))
    return found + [_extra_component(copy, table) for copy in copies]


def _standard_components(root: Path, table: ReferenceTable) -> list[Component]:
    """Components in the folders where CubeMX puts them."""
    found: list[Component] = []

    for kind, place, pattern in (
        ("hal", "Drivers", HAL_FOLDER),
        ("cmsis-device", "Drivers/CMSIS/Device/ST", DEVICE_FOLDER),
    ):
        parent = subfolder(root, place)
        for folder in sorted(parent.iterdir()) if parent else ():
            match = pattern.fullmatch(folder.name)
            if match and folder.is_dir():
                component = _component(kind, match.group(1), (SourceFolder(folder),), table)
                if kind == "hal":
                    component.name = folder.name
                found.append(component)

    # ST packages carry the CMSIS-Core headers twice; either copy may be compiled.
    places = ("Drivers/CMSIS/Core/Include", "Drivers/CMSIS/Include")
    core = tuple(
        SourceFolder(folder)
        for place in places
        if (folder := subfolder(root, place)) and any(folder.glob("core_c*.h"))
    )
    if core:
        found.append(_component("cmsis-core", None, core, table))

    for kind, place in (
        ("usb-device", "Middlewares/ST/STM32_USB_Device_Library"),
        ("freertos", "Middlewares/Third_Party/FreeRTOS"),
    ):
        if folder := subfolder(root, place):
            found.append(_component(kind, None, (SourceFolder(folder),), table))
    return found


def _required(ioc: Ioc | None) -> list[tuple[str, str | None]]:
    """Kind and family of the components that a project with this .ioc file needs."""
    if ioc is None:
        return []
    required = [("hal", ioc.family), ("cmsis-device", ioc.family)] if ioc.family else []
    required.append(("cmsis-core", None))
    required += [
        (kind, None)
        for kind, ip in (("usb-device", "USB_DEVICE"), ("freertos", "FREERTOS"))
        if ioc.uses(ip)
    ]
    return required


def _component(
    kind: str, family: str | None, folders: tuple[SourceFolder, ...], table: ReferenceTable
) -> Component:
    if kind in _SHARED:
        name, repo = _SHARED[kind]
        return Component(kind, name, kind, repo, list(folders))
    if kind == "hal":
        suffix = "x" if family.upper() in ("WB0", "WL3") else "xx"
        name = f"STM32{family.upper()}{suffix}_HAL_Driver"
    else:
        name = f"cmsis-device-{family.lower()}"
    repo = table.repository(family, kind)
    return Component(kind, name, f"{kind}-{family.lower()}", repo, list(folders))


def _extra_component(copy: Copy, table: ReferenceTable) -> Component:
    component = _component(copy.kind, copy.family, copy.folders, table)
    component.extra = True
    component.warnings.append(EXTRA_COPY)
    return component


def _packaged_components(
    ioc: Ioc | None, table: ReferenceTable, warnings: list[str]
) -> dict[str, Reference]:
    if ioc is None:
        return {}
    if ioc.package_version is None:
        warnings.append(f"{ioc.path.name} does not name an STM32Cube package")
        return {}
    if ioc.custom_package:
        warnings.append(
            f"{ioc.path.name} uses a custom package folder; its content was not checked"
        )
        return {}
    if not table.has_package_family(ioc.package_family):
        warnings.append(f"no reference data for {ioc.package}; versions cannot be derived from it")
        return {}
    packaged = table.packaged(ioc.package_family, ioc.package_version)
    if packaged is None:
        if table.predates_packages(ioc.package_family, ioc.package_version):
            reason = "is older than the packages ST has published on GitHub"
        else:
            reason = "is not in the reference table, which may need an update"
        warnings.append(f"{ioc.package} {reason}; versions cannot be derived from it")
        return {}
    return packaged


# --- version read from files ------------------------------------------------


def _declaring_files(component: Component, folder: SourceFolder) -> list[Path]:
    """Files that may state the version, best source first."""
    family = component.family
    places, names = {
        "hal": (
            ("Src", "Inc"),
            tuple(rf"stm32{family}xx?_hal{end}" for end in (r"\.c", r"\.h", r"_def\.h")),
        ),
        "cmsis-device": (("Include",), (rf"stm32{family}xx?\.h",)),
        "cmsis-core": ((), (r"cmsis_version\.h", r"core_cm\d+(plus)?\.h")),
        "usb-device": (("Core/Src", "Core/Inc"), (r"usbd_core\.c", r"usbd_core\.h")),
        "freertos": (("Source/include", "include"), (r"task\.h",)),
    }[component.kind]
    folders = [folder.path, *(subfolder(folder.path, place) for place in places)]
    files = [p for f in folders if f for p in sorted(f.iterdir()) if p.is_file()]
    return [p for name in names for p in files if re.fullmatch(name, p.name, re.IGNORECASE)]


def _read_versions(component: Component, root: Path) -> list[list[Evidence]]:
    """For each copy, what the first file that states a version says, highest number first."""
    found = []
    for folder in component.folders:
        for path in _declaring_files(component, folder):
            text = path.read_text(encoding="utf-8", errors="replace")
            stated = versions.statements(component.kind, text)
            if stated:
                source = path.relative_to(root).as_posix()
                found.append([Evidence(Status.READ, source, v, place) for v, place in stated])
                break
    return found


# --- decision ---------------------------------------------------------------


def _establish_version(
    component: Component,
    root: Path,
    ioc: Ioc | None,
    packaged: Reference | None,
    table: ReferenceTable,
) -> None:
    """Weigh the evidence. Contradictions are always reported, never resolved silently."""
    statements = _read_versions(component, root)
    component.evidence += [e for stated in statements for e in stated]
    read = [stated[0] for stated in statements]
    if len({e.version for e in read}) > 1:
        listed = ", ".join(f"{e.version} in {e.source}" for e in read)
        component.warnings.append(f"copies declare different versions: {listed}")
    declared = read[0].version if read else None

    comparison = table.compare(component.table_key, root, component.folders)
    _list_sources(component, root, comparison)
    if comparison and comparison.files:
        component.compared = len(comparison.files)
        component.added = [f.path for f in comparison.added]
        _apply_hashes(component, comparison, declared, packaged)
    elif declared:
        _set(component, declared, Status.READ)

    if packaged:
        component.evidence.append(
            Evidence(Status.DERIVED, ioc.package, packaged.version, _package_note(packaged))
        )
        if not component.folders:
            _set(component, packaged.version, Status.DERIVED)
            if not packaged.untagged:
                component.reference = packaged
            component.warnings.append(
                f"not in the project tree; version is what {ioc.package} contains"
            )
        elif component.version and component.version != packaged.version:
            component.warnings.append(
                f"project files are {component.version}, "
                f"but {ioc.package} contains {packaged.version}"
            )

    if component.status is not Status.CONFIRMED:
        for stated in statements:
            if len(stated) > 1:
                numbers = " but ".join(f"{e.version} in the {e.detail}" for e in stated)
                component.warnings.append(
                    f"{stated[0].source} states {numbers}; "
                    "the lower number was probably not updated"
                )
    if component.status is Status.READ:
        others = table.also_declared_by(component.repo, component.version)
        if others:
            component.warnings.append(
                f"ST release {', '.join(others)} also declares {component.version}, "
                "so the declared number may be wrong"
            )
    if component.added:
        component.warnings.append(
            f"{len(component.added)} source file(s) not in any known release: "
            + _shorten(component.added)
        )
    if component.version is None:
        component.warnings.append("version could not be established")


def _list_sources(component: Component, root: Path, comparison: Comparison | None) -> None:
    if comparison:
        files = [f.path for f in comparison.files + comparison.added]
    else:  # a family that the reference table does not cover
        files = [
            path.relative_to(root).as_posix()
            for folder in component.folders
            for path in folder.path.rglob("*")
            if not folder.loose or path.name.lower().startswith(f"stm32{component.family}")
        ]
    component.sources = sorted(f for f in files if f.lower().endswith((".c", ".s")))
    component.has_inline_code = any(re.search(r"_ll_\w+\.h$", f) for f in files)


def _apply_hashes(
    component: Component,
    comparison: Comparison,
    declared: str | None,
    packaged: Reference | None,
) -> None:
    total = component.compared
    identical = comparison.identical
    candidates = sorted({r.version for r in identical})

    if len(candidates) == 1:
        version = candidates[0]
        _set(component, version, Status.CONFIRMED)
        # Prefer a tagged release; leave the exact state open if several fit.
        exact = [r for r in identical if not r.untagged] or identical
        component.reference = exact[0] if len(exact) == 1 else None
        component.evidence.append(
            Evidence(
                Status.CONFIRMED,
                " or ".join(r.label for r in exact),
                version,
                f"{total} of {total} files identical",
            )
        )
        if declared and declared != version:
            component.warnings.append(
                f"files declare {declared} but are identical to release {version}"
            )
        return

    if identical:
        # Too few files to tell some releases apart. Not a confirmation.
        component.evidence.append(
            Evidence(
                Status.UNKNOWN,
                "comparison with published releases",
                " or ".join(candidates),
                f"{total} of {total} files identical to each of these releases",
            )
        )
        if declared:
            _set(component, declared, Status.READ)
        elif packaged and packaged.version in candidates:
            _set(component, packaged.version, Status.DERIVED)
            component.reference = packaged if packaged in identical else None
        else:
            component.warnings.append(f"files fit several releases: {', '.join(candidates)}")
        if declared and declared not in candidates:
            component.warnings.append(
                f"files declare {declared} but are identical to {' and '.join(candidates)}"
            )
        return

    closest = comparison.closest()
    if declared:
        _set(component, declared, Status.READ)
        baseline = comparison.closest([r for r in comparison.references if r.stated == declared])
    elif packaged and closest and _equally_close(comparison, packaged.version, closest):
        _set(component, packaged.version, Status.DERIVED)
        baseline = comparison.closest(
            [r for r in comparison.references if r.version == packaged.version]
        )
    else:
        if closest:
            component.warnings.append(
                f"files match no known release; closest is {closest.version} "
                f"({comparison.same(closest)} of {total} files identical)"
            )
        return

    if baseline is None:
        component.warnings.append(f"no published release {component.version} to compare with")
        return
    component.baseline = baseline
    component.differing = [(f.path, v) for f, v in comparison.differing(baseline)]
    component.evidence.append(
        Evidence(
            Status.UNKNOWN,
            baseline.label,
            baseline.version,
            f"{comparison.same(baseline)} of {total} files identical",
        )
    )
    component.warnings.append(
        f"{len(component.differing)} of {total} files differ from ST release {baseline.version}: "
        + _shorten([_describe(path, known) for path, known in component.differing])
    )
    if baseline.version != component.version:
        component.warnings.append(
            f"files declare {component.version}, but the closest release is {baseline.version}"
        )


def _equally_close(comparison: Comparison, version: str, closest: Reference) -> bool:
    """True if no other version is closer to the project's files than `version`."""
    best = comparison.closest([r for r in comparison.references if r.version == version])
    return best is not None and comparison.same(best) == comparison.same(closest)


def _set(component: Component, version: str, status: Status) -> None:
    component.version, component.status = version, status


def _package_note(packaged: Reference) -> str:
    if packaged.untagged and packaged.package:
        return f"commit {packaged.commit[:7]} in ST's Git repository, not a tagged release"
    return packaged.label


def _describe(path: str, known: list[str]) -> str:
    return f"{path} (from {' or '.join(known)})" if known else f"{path} (in no known release)"


def _shorten(items: list[str], limit: int = 5) -> str:
    more = f" and {len(items) - limit} more" if len(items) > limit else ""
    return ", ".join(items[:limit]) + more
