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
    return f"{parts['MAIN']}.{parts['SUB']}"


def freertos_version(text: str) -> str | None:
    """Version from the banner of task.h, or from its `tskKERNEL_VERSION_NUMBER`.

    The banner comes first because it is right in every release ST has published,
    while the macro in V10.2.1 still says V10.2.0.
    """
    banner = re.search(r"\bFreeRTOS (?:Kernel )?V(\d+\.\d+\.\d+)", text)
    if banner:
        return banner.group(1)
    match = re.search(r'#[ \t]*define[ \t]+tskKERNEL_VERSION_NUMBER[ \t]+"V?(\d+\.\d+\.\d+)', text)
    return match.group(1) if match else None


def usb_device_version(text: str) -> str | None:
    """`@version V2.4.2` in the header of usbd_core.c. ST dropped that line in 2.5."""
    match = re.search(r"@version[ \t]+V(\d+\.\d+\.\d+)", text)
    return match.group(1) if match else None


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
