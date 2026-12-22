"""Find copies of the known components anywhere in a project.

CubeMX puts libraries in Drivers and Middlewares, but people move them, and IDEs
and subprojects bring their own. Folder names differ too much to rely on, so
copies are recognized by characteristic files and their content.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace
from pathlib import Path

from firmbom import versions
from firmbom.reference import SourceFolder

HAL_FOLDER = re.compile(r"STM32(\w+?)x{1,2}_HAL_Driver", re.IGNORECASE)
DEVICE_FOLDER = re.compile(r"STM32(\w+?)x{1,2}", re.IGNORECASE)

IGNORED_FOLDERS = {".git", ".hg", ".svn"}
_SOURCES_IN = {"hal": "Src/", "usb-device": "Core/Src/", "freertos": "Source/"}
_INCLUDE = {"inc", "include"}
_SOURCE = {"src", "source"}
_MARKER = re.compile(
    r"stm32(?P<hal>\w+?)xx?_hal_def\.h"
    r"|stm32(?P<ll>\w+?)xx?_ll_\w+\.h"
    r"|stm32(?P<device>[a-z]\d|h7rs|mp\d|wba?|wl)xx\.h"
    r"|stm32(?P<device_x>wb0|wl3)x\.h"
    r"|(?P<core>core_cm\d+(plus)?\.h)"
    r"|(?P<usb>usbd_core\.h)"
    r"|(?P<rtos>task\.h)",
    re.IGNORECASE,
)
_SOURCE_MARKER = re.compile(
    r"stm32(?P<hal>\w+?)xx?_hal\.c|(?P<usb>usbd_core\.c)|(?P<rtos>tasks\.c)", re.IGNORECASE
)


@dataclass(frozen=True)
class Copy:
    kind: str
    family: str | None  # "f3"; None for components that all families share
    folders: tuple[SourceFolder, ...]
    subproject: bool  # belongs to another .ioc file below the scanned folder


def find_copies(root: Path, claimed: list[tuple[str, Path]]) -> list[Copy]:
    """Copies outside the `claimed` folders, which are given with their component kind."""
    found: dict[tuple, Copy] = {}
    subprojects: set[Path] = set()
    sources: list[tuple[str, str | None, Path]] = []
    for name, folders, files in os.walk(root):
        folder = Path(name)
        folders[:] = sorted(f for f in folders if f not in IGNORED_FOLDERS)
        if folder != root and any(f.lower().endswith(".ioc") for f in files):
            subprojects.add(folder)
        for file in sorted(files):
            if match := _SOURCE_MARKER.fullmatch(file):
                sources.append((*_identify(match, folder), folder))
            match = _MARKER.fullmatch(file)
            if not match:
                continue
            kind, family = _identify(match, folder)
            if kind is None or any(
                k == kind and folder.is_relative_to(path) for k, path in claimed
            ):
                continue
            key = (kind, family, _group(kind, folder))
            if key in found and kind != "cmsis-core":
                continue
            if not _is_genuine(kind, folder / file):
                continue
            parts = _layout(kind, folder, root)
            if key in found:  # ST packages carry the CMSIS-Core headers twice
                parts = tuple(dict.fromkeys(found[key].folders + parts))
            nested = any(p in subprojects for p in (folder, *folder.parents))
            found[key] = Copy(kind, family, parts, nested)
    return _with_sources(list(found.values()), sources, claimed)


def _with_sources(
    copies: list[Copy],
    sources: list[tuple[str, str | None, Path]],
    claimed: list[tuple[str, Path]],
) -> list[Copy]:
    """Add source folders that are far from the headers, as in include/hal and src/hal.

    Without them, a changed source file would go unnoticed.
    """

    def holds(copy: Copy, kind: str, family: str | None, folder: Path) -> bool:
        return (copy.kind, copy.family) == (kind, family) and any(
            folder.is_relative_to(f.path) for f in copy.folders
        )

    complete = [any(holds(copy, *source) for source in sources) for copy in copies]
    for kind, family, folder in sources:
        if any(k == kind and folder.is_relative_to(path) for k, path in claimed) or any(
            holds(copy, kind, family, folder) for copy in copies
        ):
            continue
        shared = {
            i: len(Path(os.path.commonpath([folder, copy.folders[0].path])).parts)
            for i, copy in enumerate(copies)
            if (copy.kind, copy.family) == (kind, family) and not complete[i]
        }
        nearest = [i for i in shared if shared[i] == max(shared.values())]
        if len(nearest) == 1:
            copy = copies[nearest[0]]
            part = SourceFolder(folder, _SOURCES_IN[kind], loose=True)
            copies[nearest[0]] = replace(copy, folders=(*copy.folders, part))
            complete[nearest[0]] = True
    return copies


def _identify(match: re.Match, folder: Path) -> tuple[str | None, str | None]:
    kind = match.lastgroup
    if kind == "hal":
        return "hal", match["hal"].lower()
    if kind == "ll":
        # Single low-layer headers are often copied into user code. Without the HAL,
        # only a folder named after the driver counts.
        named = folder.name == "Inc" and HAL_FOLDER.fullmatch(folder.parent.name)
        return ("hal", match["ll"].lower()) if named else (None, None)
    if kind in ("device", "device_x"):
        return "cmsis-device", match[kind].lower()
    return {"core": "cmsis-core", "usb": "usb-device", "rtos": "freertos"}.get(kind), None


def _is_genuine(kind: str, path: Path) -> bool:
    """Tell the real file from unrelated or stub files with the same name."""
    text = path.read_text(encoding="utf-8", errors="replace")
    if kind == "hal":
        return "STMicroelectronics" in text
    if kind == "cmsis-device":
        return versions.cmsis_device_version(text) is not None
    if kind == "cmsis-core":
        return "CMSIS" in text
    if kind == "usb-device":
        return "USBD_HandleTypeDef" in text  # other USB stacks have a usbd_core.h too
    return "tskKERNEL_VERSION_NUMBER" in text


def _group(kind: str, folder: Path) -> Path:
    """Folder that stands for the whole copy."""
    if kind == "cmsis-core" and folder.name == "Include":
        parent = folder.parent
        if parent.name == "Core" and parent.parent.name == "CMSIS":
            return parent.parent
        if parent.name == "CMSIS":
            return parent
    return folder


def _layout(kind: str, folder: Path, root: Path) -> tuple[SourceFolder, ...]:
    """Map the folder that holds the characteristic header to paths inside the component."""
    parent = folder.parent
    in_include = folder.name.lower() in _INCLUDE

    if kind == "hal":
        if folder.name == "Inc" and HAL_FOLDER.fullmatch(parent.name):
            return (SourceFolder(parent),)
        return _loose(folder, "Inc/", "Src/")

    if kind == "cmsis-device":
        if folder.name == "Include" and DEVICE_FOLDER.fullmatch(parent.name):
            return (SourceFolder(parent),)
        return _loose(folder, "Include/", "Source/")

    if kind == "cmsis-core":
        return (SourceFolder(folder, loose=_group(kind, folder) == folder),)

    if kind == "usb-device":
        library = parent.parent
        if in_include and parent.name.lower() == "core" and library.is_relative_to(root):
            if library.name == "STM32_USB_Device_Library":
                return (SourceFolder(library),)
            if library != root:
                return (SourceFolder(library, loose=True),)
        return _loose(folder, "Core/Inc/", "Core/Src/")

    if in_include and parent != root and (parent / "tasks.c").is_file():
        library = parent.parent
        if parent.name == "Source" and library.parent.name == "Third_Party":
            return (SourceFolder(library),)
        return (SourceFolder(parent, "Source/", loose=True),)
    return _loose(folder, "Source/include/", "Source/")


def subfolder(folder: Path, place: str) -> Path | None:
    """Subfolder with this relative path, ignoring case but with its real name.

    Windows ignores case and Linux does not; the result must not depend on that.
    """
    for part in place.split("/"):
        matches = [p for p in folder.iterdir() if p.is_dir() and p.name.lower() == part.lower()]
        if not matches:
            return None
        folder = min(matches)
    return folder


def _loose(folder: Path, headers: str, sources: str) -> tuple[SourceFolder, ...]:
    """A header folder, with the source folder next to it if there is one."""
    result = [SourceFolder(folder, headers, loose=True)]
    if folder.name.lower() in _INCLUDE:
        result += [
            SourceFolder(sibling, sources, loose=True)
            for sibling in sorted(folder.parent.iterdir())
            if sibling.is_dir() and sibling.name.lower() in _SOURCE
        ]
    return tuple(result)
