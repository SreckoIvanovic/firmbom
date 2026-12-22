"""Read the STM32CubeMX project file (.ioc)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Ioc:
    path: Path
    project_name: str
    mcu: str | None
    family: str | None  # "F3"
    package_family: str | None  # "F3", from the firmware package name
    package_version: str | None  # "1.11.6"
    custom_package: bool
    references_package: bool  # libraries are used from the package folder, not copied
    ips: tuple[str, ...]

    @property
    def package(self) -> str | None:
        if self.package_version is None:
            return None
        return f"STM32Cube FW_{self.package_family} V{self.package_version}"

    def uses(self, ip: str) -> bool:
        """True for "FREERTOS" and for per-core variants such as "FREERTOS_M4"."""
        return any(re.fullmatch(rf"{ip}(_C?M\d\w*)?", name) for name in self.ips)


def _is_custom(folder: str, package: re.Match | None) -> bool:
    """CubeMX also fills in this folder when it is the unmodified package's own."""
    name = re.split(r"[\\/]", folder.rstrip("\\/"))[-1]
    standard = f"STM32Cube_FW_{package.group(1)}_V{package.group(2)}" if package else None
    return bool(folder) and name != standard


def parse_properties(text: str) -> dict[str, str]:
    """Parse the Java properties syntax used by CubeMX, one `key=value` per line."""
    properties = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith(("#", "!")):
            continue
        key, separator, value = _split_at_equals(line)
        if separator:
            properties[_unescape(key).strip()] = _unescape(value).strip()
    return properties


def _split_at_equals(line: str) -> tuple[str, str, str]:
    match = re.match(r"((?:[^\\=]|\\.)*)(=)(.*)", line)
    return match.groups() if match else (line, "", "")


def _unescape(text: str) -> str:
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
    return re.sub(r"\\(.)", r"\1", text)


def read_ioc(path: Path) -> Ioc:
    properties = parse_properties(path.read_text(encoding="utf-8", errors="replace"))
    package = re.search(
        r"FW_(\w+)\s+V(\d+\.\d+\.\d+)", properties.get("ProjectManager.FirmwarePackage", "")
    )
    family = re.match(r"STM32(\w+)", properties.get("Mcu.Family", ""))
    ips = (v for k, v in properties.items() if re.fullmatch(r"Mcu\.IP\d+", k))
    return Ioc(
        path=path,
        project_name=properties.get("ProjectManager.ProjectName") or path.stem,
        mcu=properties.get("Mcu.UserName") or properties.get("Mcu.Name"),
        family=family.group(1).upper() if family else None,
        package_family=package.group(1).upper() if package else None,
        package_version=package.group(2) if package else None,
        custom_package=_is_custom(
            properties.get("ProjectManager.CustomerFirmwarePackage", ""), package
        ),
        # CubeMX: 0 copies all libraries, 1 the necessary files, 2 only refers to them.
        references_package=properties.get("ProjectManager.LibraryCopy") == "2",
        ips=tuple(sorted(ips)),
    )
