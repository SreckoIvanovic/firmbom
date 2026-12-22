"""Find third-party components in a CubeMX project and establish their versions."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from firmbom import versions
from firmbom.ioc import Ioc, read_ioc
from firmbom.reference import Comparison, Reference, ReferenceTable

UPSTREAM_FREERTOS = "FreeRTOS/FreeRTOS-Kernel"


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
    folders: list[Path]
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


@dataclass
class Project:
    root: Path
    name: str
    ioc: Ioc | None
    components: list[Component]
    warnings: list[str]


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
        component.locations = [f.relative_to(root).as_posix() for f in component.folders]
        _establish_version(component, root, ioc, packaged.get(component.table_key), table)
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


def _find_components(root: Path, ioc: Ioc | None, table: ReferenceTable) -> list[Component]:
    """Components present in the project tree, plus those the .ioc file requires."""
    found: list[Component] = []
    drivers, middlewares = root / "Drivers", root / "Middlewares"

    for kind, parent, pattern in (
        ("hal", drivers, r"STM32(\w+?)x{1,2}_HAL_Driver"),
        ("cmsis-device", drivers / "CMSIS/Device/ST", r"STM32(\w+?)x{1,2}"),
    ):
        for folder in sorted(parent.iterdir()) if parent.is_dir() else ():
            # ST writes STM32F3xx, but STM32WB0X and STM32WL3X.
            match = re.fullmatch(pattern, folder.name, re.IGNORECASE)
            if match and folder.is_dir():
                found.append(_family_component(kind, match.group(1), [folder], table))
        if ioc and ioc.family and not any(c.kind == kind for c in found):
            found.append(_family_component(kind, ioc.family, [], table))

    # ST packages carry the CMSIS-Core headers twice; either copy may be compiled.
    core = [
        folder
        for folder in (drivers / "CMSIS/Core/Include", drivers / "CMSIS/Include")
        if any(folder.glob("core_c*.h"))
    ]
    if core or ioc:
        found.append(
            Component("cmsis-core", "CMSIS-Core", "cmsis-core", "ARM-software/CMSIS_5", core)
        )

    for kind, name, repo, folder, ip in (
        (
            "usb-device",
            "STM32_USB_Device_Library",
            "STMicroelectronics/stm32-mw-usb-device",
            middlewares / "ST/STM32_USB_Device_Library",
            "USB_DEVICE",
        ),
        (
            "freertos",
            "FreeRTOS-Kernel",
            UPSTREAM_FREERTOS,
            middlewares / "Third_Party/FreeRTOS",
            "FREERTOS",
        ),
    ):
        if folder.is_dir() or (ioc and ioc.uses(ip)):
            folders = [folder] if folder.is_dir() else []
            found.append(Component(kind, name, kind, repo, folders))
    return found


def _family_component(
    kind: str, family: str, folders: list[Path], table: ReferenceTable
) -> Component:
    if kind == "hal":
        name = folders[0].name if folders else f"STM32{family}xx_HAL_Driver"
    else:
        name = f"cmsis-device-{family.lower()}"
    repo = table.repository(family, kind)
    return Component(kind, name, f"{kind}-{family.lower()}", repo, folders)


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


def _declaring_files(component: Component, folder: Path) -> list[Path]:
    if component.kind == "hal":
        return sorted(folder.glob("Src/stm32*_hal.c")) + sorted(folder.glob("Inc/stm32*_hal.h"))
    if component.kind == "cmsis-device":
        return [folder / "Include" / f"{folder.name.lower()}.h"]
    if component.kind == "cmsis-core":
        return [folder / "cmsis_version.h", *sorted(folder.glob("core_c*.h"))]
    if component.kind == "freertos":
        return [folder / "Source/include/task.h"]
    return [folder / "Core/Src/usbd_core.c"]


_READERS: dict[str, Callable[[str], str | None]] = {
    "hal": versions.hal_version,
    "cmsis-device": versions.cmsis_device_version,
    "cmsis-core": versions.cmsis_core_version,
    "usb-device": versions.usb_device_version,
    "freertos": versions.freertos_version,
}


def _read_versions(component: Component, root: Path) -> list[Evidence]:
    """The version each copy of the component declares."""
    found = []
    for folder in component.folders:
        for path in _declaring_files(component, folder):
            if not path.is_file():
                continue
            version = _READERS[component.kind](path.read_text(encoding="utf-8", errors="replace"))
            if version:
                source = path.relative_to(root).as_posix()
                found.append(Evidence(Status.READ, source, version))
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
    read = _read_versions(component, root)
    component.evidence += read
    if len({e.version for e in read}) > 1:
        listed = ", ".join(f"{e.version} in {e.source}" for e in read)
        component.warnings.append(f"copies declare different versions: {listed}")
    declared = read[0].version if read else None

    comparison = table.compare(component.table_key, root, component.folders)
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
