"""Read from a linker map file which object files ended up in the firmware."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


class MapError(Exception):
    """The file is not a map file that can be read."""


@dataclass(frozen=True)
class LinkMap:
    linker: str
    objects: tuple[str, ...]  # objects with at least one byte in the image, as the map names them

    @property
    def merged(self) -> bool:
        """Objects made from several sources, so the origin of their code is lost.

        Link-time optimization does that, and so do CMake's unity builds.
        """
        return any(_MERGED_OBJECT.search(name) for name in self.objects)


_MERGED_OBJECT = re.compile(r"\.ltrans\d*\.|\.lto\.o$|lto-llvm-\w+\.o$|\bunity_\d+_c(xx)?\.c")


def read_map(path: Path) -> LinkMap:
    text = path.read_text(encoding="utf-8", errors="replace")
    for linker, start, parse in _FORMATS:
        _, found, rest = text.partition(start)
        if found:
            objects = tuple(dict.fromkeys(parse(rest)))
            if not objects:
                raise MapError(f"{path} lists no object files")
            return LinkMap(linker, objects)
    raise MapError(f"{path} is not a map file from GNU ld, Arm armlink or IAR ilink")


# --- GNU ld -----------------------------------------------------------------

# Every object leaves debug information behind, also those whose code was removed.
_NOT_LOADED = re.compile(r"/DISCARD/|\.debug|\.comment|\.ARM\.attributes|\.stab|\.line|\.note\.GNU")
# " .text.HAL_Init  0x08000abc  0x2c build/stm32f3xx_hal.o"; a long section name
# stands on a line of its own.
_GNU_INPUT = re.compile(r" (?:\S+)?\s+0x[0-9a-f]+\s+0x([0-9a-f]+) (?!load address )(\S.*)")


def _gnu(text: str):
    output = ""
    for line in text.splitlines():
        if line.startswith("Cross Reference Table"):
            return
        if line[:1].strip():
            output = line
        elif not _NOT_LOADED.match(output) and not line.startswith(" *fill*"):
            match = _GNU_INPUT.fullmatch(line)
            if match and int(match[1], 16):
                yield match[2].strip()


# --- Arm armlink (Keil) -----------------------------------------------------

# Code, (inc. data), RO data, RW data, ZI data, debug, name
_ARM_SIZES = re.compile(r"\s+(\d+)\s+\d+\s+(\d+)\s+(\d+)\s+(\d+)\s+\d+\s+(\S.*\.o(?:bj)?)\s*")


def _armlink(text: str):
    for line in text.splitlines():
        match = _ARM_SIZES.fullmatch(line)
        if match and any(int(size) for size in match.groups()[:4]):
            yield match[5]


# --- IAR ilink --------------------------------------------------------------

# "    stm32f1xx_hal_pcd.o   2 236   18"; modules without content are not listed.
_IAR_MODULE = re.compile(r"    (\S.*?\.o)(?:\s+[\d' \xa0]+)?")


def _ilink(text: str):
    for line in text.splitlines()[1:]:  # the heading is followed by a line "***"
        if line.startswith("***"):
            return
        match = _IAR_MODULE.fullmatch(line.rstrip())
        if match:
            yield match[1]


_FORMATS = (
    ("GNU ld", "\nLinker script and memory map\n", _gnu),
    ("Arm armlink", "\nImage component sizes\n", _armlink),
    ("IAR ilink", "\n*** MODULE SUMMARY\n", _ilink),
)
