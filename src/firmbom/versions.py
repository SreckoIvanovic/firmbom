"""Read version numbers that a component's own files declare."""

from __future__ import annotations

import re
from html import unescape

_NUMBER = r"\(?\s*(0[xX][0-9a-fA-F]+|\d+)[uU]?[lL]*\s*\)?"


def _macros(text: str, prefix: str, parts: tuple[str, ...]) -> dict[str, int]:
    """Values of `#define <prefix>_<part> <number>`, first definition wins."""
    pattern = rf"^[ \t]*#[ \t]*define[ \t]+{prefix}_({'|'.join(parts)})[ \t]+{_NUMBER}"
    found: dict[str, int] = {}
    for name, value in re.findall(pattern, text, re.MULTILINE):
        found.setdefault(name, int(value, 0) if value[:2] in ("0x", "0X") else int(value))
    return found


def _st_version(text: str, prefix: str) -> str | None:
    parts = _macros(text, prefix, ("MAIN", "SUB1", "SUB2", "RC"))
    if not {"MAIN", "SUB1", "SUB2"} <= parts.keys():
        return None
    version = f"{parts['MAIN']}.{parts['SUB1']}.{parts['SUB2']}"
    return f"{version}-rc{parts['RC']}" if parts.get("RC") else version


def hal_version(text: str) -> str | None:
    """`__STM32F3xx_HAL_VERSION_MAIN` or `STM32L4XX_HAL_VERSION_MAIN` and friends."""
    return _st_version(text, r"_*STM32\w+?_HAL_VERSION")


def cmsis_device_version(text: str) -> str | None:
    """`__STM32F3_CMSIS_VERSION_MAIN`, `..._DEVICE_VERSION_...` or `..._CMSIS_DEVICE_...`."""
    return _st_version(text, r"_*STM32\w+?_(?:CMSIS|DEVICE|CMSIS_DEVICE)_VERSION")


def cmsis_core_version(text: str) -> str | None:
    """CMSIS-Core version from cmsis_version.h, or from core_cmX.h before CMSIS 5."""
    parts = _macros(text, r"__(?:CM|CM\d+(?:PLUS)?|SC\d+)_CMSIS_VERSION", ("MAIN", "SUB"))
    if parts.keys() != {"MAIN", "SUB"}:
        return None
    if parts["MAIN"] < 4:  # 0x20 stands for 3.20 there, but 0x1E for 4.30
        return f"{parts['MAIN']}.{parts['SUB']:02x}"
    if parts["MAIN"] == 4:
        return f"{parts['MAIN']}.{parts['SUB']:02d}"
    return f"{parts['MAIN']}.{parts['SUB']}"


def cmsis_core_header(text: str) -> str | None:
    """`@version V4.10`. Since CMSIS 5 that line has three parts and numbers only the file."""
    match = re.search(r"@version[ \t]+V(\d+\.\d+)(?![.\d])", text[:3000])
    return match.group(1) if match else None


def freertos_macro(text: str) -> str | None:
    match = re.search(r'#[ \t]*define[ \t]+tskKERNEL_VERSION_NUMBER[ \t]+"V?(\d+\.\d+\.\d+)', text)
    return match.group(1) if match else None


def freertos_banner(text: str) -> str | None:
    match = re.search(r"\bFreeRTOS (?:Kernel )?V(\d+\.\d+\.\d+)", text)
    return match.group(1) if match else None


def header_version(text: str) -> str | None:
    """`@version V2.4.2` in the comment that opens a file. ST dropped that line around 2018."""
    match = re.search(r"@version[ \t]+V(\d+\.\d+\.\d+)", text[:3000])
    return match.group(1) if match else None


_MACRO, _HEADER = "version macro", "file header"
_READERS = {
    "hal": ((hal_version, _MACRO), (header_version, _HEADER)),
    "cmsis-device": ((cmsis_device_version, _MACRO), (header_version, _HEADER)),
    "cmsis-core": ((cmsis_core_version, _MACRO), (cmsis_core_header, _HEADER)),
    "usb-device": ((header_version, _HEADER),),
    "freertos": ((freertos_macro, _MACRO), (freertos_banner, _HEADER)),
}


def statements(kind: str, text: str) -> list[tuple[str, str]]:
    """Every different (version, place) that a file states, highest version first.

    Two numbers in one file mean that one was not updated for the release, so the
    lower one is out of date. This held for each such file found: the macro was left
    behind in CMSIS-Core 4.10, FreeRTOS 10.2.1, CMSIS Device F0 2.1.0 and 2.2.0 and
    HAL F4 1.7.0, the header in CMSIS Device F7 1.0.3.
    """
    found: dict[tuple[int, ...], tuple[str, str]] = {}
    for reader, place in _READERS[kind]:
        if version := reader(text):
            number = tuple(int(n) for n in version.split("-")[0].split("."))
            found.setdefault(number, (version, place))
    return [found[number] for number in sorted(found, reverse=True)]


def declared(kind: str, text: str) -> str | None:
    """The version a file states; the highest if it states several."""
    stated = statements(kind, text)
    return stated[0][0] if stated else None


def release_notes_version(html: str) -> str | None:
    """Newest entry of an ST Release_Notes.html, which lists versions newest first.

    Entries look like "V1.5.4 / 23-July-2020". The date tells them from other
    numbers in the text, such as toolchain versions.
    """
    text = unescape(re.sub(r"<[^>]*>", " ", html))
    match = re.search(r"\b[Vv]?(\d+\.\d+\.\d+)\s*/[^/]{3,20}?\b20\d\d\b", text) or re.search(
        r"\bV(\d+\.\d+\.\d+)\b", text
    )
    return match.group(1) if match else None
