"""Command line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from firmbom import __version__
from firmbom.linkage import apply_map
from firmbom.linkmap import MapError, read_map
from firmbom.reference import ReferenceTable
from firmbom.sbom import build_sbom
from firmbom.scan import Project, ScanError, scan


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="firmbom",
        description="Create a CycloneDX SBOM for an STM32CubeMX project.",
    )
    parser.add_argument("project", type=Path, help="project folder or .ioc file")
    parser.add_argument(
        "-o", "--output", type=Path, help="write the SBOM to this file instead of standard output"
    )
    parser.add_argument(
        "--map",
        type=Path,
        metavar="FILE",
        help="linker map file of a build, to tell which components are in the firmware",
    )
    parser.add_argument("-q", "--quiet", action="store_true", help="do not print the summary")
    parser.add_argument("--version", action="version", version=f"firmbom {__version__}")
    args = parser.parse_args(argv)

    table = ReferenceTable.load()
    try:
        link_map = read_map(args.map) if args.map else None
        project = scan(args.project, table)
        if link_map:
            apply_map(project, link_map, args.map)
        text = json.dumps(build_sbom(project, table), indent=2) + "\n"
        if args.output:
            args.output.write_text(text, encoding="utf-8", newline="\n")
        else:
            sys.stdout.write(text)
    except (ScanError, MapError, OSError) as error:
        print(f"firmbom: error: {error}", file=sys.stderr)
        return 2
    if not args.quiet:
        print(summary(project), file=sys.stderr)
    return 0


def summary(project: Project) -> str:
    components = project.components
    columns = [
        ["COMPONENT", *(c.name for c in components)],
        ["VERSION", *(c.version or "unknown" for c in components)],
        ["STATUS", *(c.status.value for c in components)],
    ]
    if project.map_file:
        columns.append(["FIRMWARE", *(c.linkage.value for c in components)])
    if any(c.extra for c in components):
        columns.append(["LOCATION", *(c.locations[0] if c.locations else "" for c in components)])
    widths = [max(map(len, column)) for column in columns]
    lines = ["  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip() for row in zip(*columns)]

    warnings = list(project.warnings)
    warnings += [f"{c.name}: {w}" for c in components for w in c.warnings]
    if warnings:
        lines += ["", *(f"warning: {w}" for w in warnings)]
    return "\n".join(lines)
