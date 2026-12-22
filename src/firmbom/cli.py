"""Command line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from firmbom import __version__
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
    parser.add_argument("-q", "--quiet", action="store_true", help="do not print the summary")
    parser.add_argument("--version", action="version", version=f"firmbom {__version__}")
    args = parser.parse_args(argv)

    table = ReferenceTable.load()
    try:
        project = scan(args.project, table)
        text = json.dumps(build_sbom(project, table), indent=2) + "\n"
        if args.output:
            args.output.write_text(text, encoding="utf-8", newline="\n")
        else:
            sys.stdout.write(text)
    except (ScanError, OSError) as error:
        print(f"firmbom: error: {error}", file=sys.stderr)
        return 2
    if not args.quiet:
        print(summary(project), file=sys.stderr)
    return 0


def summary(project: Project) -> str:
    rows = [("COMPONENT", "VERSION", "STATUS")]
    rows += [(c.name, c.version or "unknown", c.status.value) for c in project.components]
    if any(c.extra for c in project.components):
        places = (c.locations[0] if c.locations else "" for c in project.components)
        rows = [(*row, place) for row, place in zip(rows, ("LOCATION", *places))]
    widths = [max(map(len, column)) for column in zip(*rows)]
    lines = ["  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip() for row in rows]
    warnings = list(project.warnings)
    warnings += [f"{c.name}: {w}" for c in project.components for w in c.warnings]
    if warnings:
        lines += ["", *(f"warning: {w}" for w in warnings)]
    return "\n".join(lines)
