"""Build src/firmbom/data/st_reference.json from public Git repositories.

The table holds only facts about published sources: tag names, commit ids, file
paths and Git blob ids. No ST or Arm source code is copied into it.

Requires git and network access. Repositories are fetched as blobless partial
clones, so only file listings and a handful of version headers are downloaded.

    python tools/build_reference_table.py --cache build/st-cache
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from firmbom import versions

OUTPUT = Path(__file__).resolve().parents[1] / "src/firmbom/data/st_reference.json"
ST = "STMicroelectronics"

# For every component: where releases are published, which tags are releases,
# which part of the tree is compared, and where the STM32CubeF3 package keeps it.
# "strip" is removed from repository paths so that they line up with the paths
# inside a CubeMX project.
COMPONENTS = {
    "hal-f3": {
        "sources": [{"repo": f"{ST}/stm32f3xx-hal-driver", "tags": r"v\d+\.\d+\.\d+"}],
        "include": ("Inc/", "Src/"),
        "package_path": "Drivers/STM32F3xx_HAL_Driver",
        "version_file": "Src/stm32f3xx_hal.c",
        "reader": versions.hal_version,
    },
    "cmsis-device-f3": {
        "sources": [{"repo": f"{ST}/cmsis-device-f3", "tags": r"v\d+\.\d+\.\d+"}],
        "include": ("Include/", "Source/"),
        "package_path": "Drivers/CMSIS/Device/ST/STM32F3xx",
        "version_file": "Include/stm32f3xx.h",
        "reader": versions.cmsis_device_version,
    },
    "cmsis-core": {
        "sources": [
            {
                "repo": "ARM-software/CMSIS_5",
                "tags": r"\d+\.\d+\.\d+",
                "strip": "CMSIS/Core/Include/",
            },
            {
                "repo": f"{ST}/cmsis-core",
                "tags": r"v?\d+\.\d+(\.\d+)?(_\d{8})?",
                "strip": ("Core/Include/", "Include/"),
            },
        ],
        "include": ("",),
        # Headers of other CMSIS parts (DSP, NN) share Drivers/CMSIS/Include.
        "exclude": ("arm_",),
        "package_path": ("Drivers/CMSIS/Core/Include", "Drivers/CMSIS/Include"),
        "version_file": ("cmsis_version.h", "core_cm4.h"),
        "reader": versions.cmsis_core_version,
    },
    "usb-device": {
        "sources": [{"repo": f"{ST}/stm32-mw-usb-device", "tags": r"v\d+\.\d+\.\d+"}],
        "include": ("Core/", "Class/"),
        "package_path": "Middlewares/ST/STM32_USB_Device_Library",
        "version_file": "Release_Notes.html",
        "reader": versions.release_notes_version,
    },
    "freertos": {
        "sources": [{"repo": f"{ST}/stm32-mw-freertos", "tags": r"v\d+\.\d+\.\d+(_\d{8})?"}],
        "include": ("Source/",),
        "package_path": "Middlewares/Third_Party/FreeRTOS",
        "version_file": "Source/include/task.h",
        "reader": versions.freertos_version,
    },
}

PACKAGE_REPO = f"{ST}/STM32CubeF3"
PACKAGE_FAMILY = "F3"
SHARED = ("cmsis-core", "usb-device", "freertos")
UPSTREAM_FREERTOS = "FreeRTOS/FreeRTOS-Kernel"
# fmt: off
FAMILIES = (
    "c0", "f0", "f1", "f2", "f3", "f4", "f7", "g0", "g4", "h5", "h7", "h7rs", "l0",
    "l1", "l4", "l5", "n6", "u0", "u3", "u5", "wb", "wb0", "wba", "wl", "wl3",
)
# fmt: on


class Repo:
    def __init__(self, name: str, cache: Path):
        self.name = name
        self.path = cache / (name.split("/")[1] + ".git")
        url = f"https://github.com/{name}"
        if self.path.exists():
            self.git("fetch", "-q", "--filter=blob:none", url, "+refs/tags/*:refs/tags/*")
        else:
            subprocess.run(
                ["git", "clone", "-q", "--bare", "--filter=blob:none", url, str(self.path)],
                check=True,
            )

    def git(self, *args: str) -> bytes:
        return subprocess.run(
            ["git", "-C", str(self.path), *args], check=True, capture_output=True
        ).stdout

    def tags(self, pattern: str) -> list[str]:
        names = self.git("tag").decode().split()
        return sorted((t for t in names if re.fullmatch(pattern, t)), key=version_key)

    def commit(self, ref: str) -> str:
        return self.git("rev-parse", f"{ref}^{{commit}}").decode().strip()

    def tree(self, ref: str) -> tuple[dict[str, str], dict[str, str]]:
        """Return (files, submodules), both mapping path to object id."""
        files, submodules = {}, {}
        for entry in self.git("ls-tree", "-r", "-z", ref).decode().split("\0"):
            if entry:
                meta, path = entry.split("\t", 1)
                _, kind, oid = meta.split()
                (submodules if kind == "commit" else files)[path] = oid
        return files, submodules

    def text(self, oid: str) -> str:
        return self.git("cat-file", "blob", oid).decode("utf-8", "replace")


def version_key(tag: str) -> list[int]:
    return [int(n) for n in re.findall(r"\d+", tag)]


def as_tuple(value) -> tuple:
    return value if isinstance(value, tuple) else (value,)


def under(files: dict[str, str], prefixes) -> dict[str, str]:
    """Files below the first prefix that has any, relative to that prefix."""
    for prefix in as_tuple(prefixes):
        found = {p[len(prefix) :]: oid for p, oid in files.items() if p.startswith(prefix)}
        if found:
            return found
    return {}


def compared(spec: dict, files: dict[str, str]) -> dict[str, str]:
    return {
        p: oid
        for p, oid in files.items()
        if p.startswith(spec["include"]) and not p.startswith(spec.get("exclude", ()))
    }


def declared_version(spec: dict, repo: Repo, files: dict[str, str]) -> str | None:
    for name in as_tuple(spec["version_file"]):
        if name in files:
            version = spec["reader"](repo.text(files[name]))
            if version:
                return version
    return None


def tag_version(tag: str) -> str:
    return re.match(r"v?([\d.]+)", tag).group(1)


def build_component(name: str, spec: dict, repos: dict[str, Repo]) -> list[dict]:
    """One reference per distinct published release."""
    references = []
    for source in spec["sources"]:
        repo = repos[source["repo"]]
        for tag in repo.tags(source["tags"]):
            files = under(repo.tree(tag)[0], source.get("strip", ""))
            tracked = compared(spec, files)
            if not tracked or any(r["files"] == tracked for r in references):
                continue
            declared = declared_version(spec, repo, files)
            # CMSIS-Core has its own number; the tag is the CMSIS pack release.
            version = declared if name == "cmsis-core" else tag_version(tag)
            if version is None:
                print(f"  skipped {name} {tag}: no version", file=sys.stderr)
                continue
            reference = {
                "version": version,
                "repo": source["repo"],
                "ref": tag,
                "commit": repo.commit(tag),
                "files": tracked,
            }
            if declared != version:
                reference["declared"] = declared
                print(f"  note: {name} {tag} declares {declared}", file=sys.stderr)
            references.append(reference)
    return references


def build_packages(components: dict[str, list[dict]], repos: dict[str, Repo]) -> dict:
    """Map each STM32CubeF3 release to the component references it ships."""
    package_repo = repos[PACKAGE_REPO]
    packages = {}
    for tag in package_repo.tags(r"v\d+\.\d+\.\d+"):
        files, submodules = package_repo.tree(tag)
        contents = {}
        for name, spec in COMPONENTS.items():
            for path in as_tuple(spec["package_path"]):
                if path in submodules:
                    repo = repos[spec["sources"][0]["repo"]]
                    ref, commit = submodules[path], submodules[path]
                    found = repo.tree(commit)[0]
                else:
                    repo, ref, commit = package_repo, tag, package_repo.commit(tag)
                    found = under(files, path + "/")
                if found:
                    break
            tracked = compared(spec, found)
            if not tracked:
                print(f"  skipped {name} in {tag}: not found", file=sys.stderr)
                continue
            match = next((r for r in components[name] if r["files"] == tracked), None)
            if match is None:
                # ST shipped a state that was never tagged as a release.
                version = declared_version(spec, repo, found)
                if version is None:
                    print(f"  skipped {name} in {tag}: no version", file=sys.stderr)
                    continue
                match = {
                    "version": version,
                    "repo": repo.name,
                    "ref": ref,
                    "commit": commit,
                    "untagged": True,
                    "package": f"{PACKAGE_REPO.split('/')[1]} {tag}",
                    "files": tracked,
                }
                components[name].append(match)
                print(f"  note: {name} in {tag} is an untagged {version}", file=sys.stderr)
            contents[name] = components[name].index(match)
        packages[tag_version(tag)] = {"commit": package_repo.commit(tag), "components": contents}
    return packages


def add_shared_snapshots(components: dict[str, list[dict]], repos: dict[str, Repo]) -> None:
    """Add untagged states of family-independent components from all STM32Cube packages.

    ST changes middleware inside packages without tagging it. Without these states
    such files would look as if the user had edited them.
    """
    for family in FAMILIES:
        package_repo = repos[f"{ST}/STM32Cube{family.upper()}"]
        for tag in package_repo.tags(r"v\d+\.\d+\.\d+"):
            files, _ = package_repo.tree(tag)  # submodules point at the component repositories
            for name in SHARED:
                spec = COMPONENTS[name]
                paths = as_tuple(spec["package_path"])
                found = next((f for p in paths if (f := under(files, p + "/"))), {})
                tracked = compared(spec, found)
                if not tracked or any(r["files"] == tracked for r in components[name]):
                    continue
                version = declared_version(spec, package_repo, found)
                if version is None:
                    print(f"  skipped {name} in {family} {tag}: no version", file=sys.stderr)
                    continue
                components[name].append(
                    {
                        "version": version,
                        "repo": package_repo.name,
                        "ref": tag,
                        "commit": package_repo.commit(tag),
                        "untagged": True,
                        "package": f"{package_repo.name.split('/')[1]} {tag}",
                        "files": tracked,
                    }
                )


def release_tags(repo: str) -> list[str]:
    out = subprocess.run(
        ["git", "ls-remote", "--tags", "--refs", f"https://github.com/{repo}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    names = (line.rsplit("refs/tags/", 1)[1] for line in out.splitlines())
    return sorted((t for t in names if re.fullmatch(r"[vV]\d+\.\d+\.\d+", t)), key=version_key)


def family_repositories() -> dict[str, dict[str, str]]:
    """ST's per-family HAL and CMSIS Device repositories."""
    hal = {"wb0": "stm32wb0x", "wl3": "stm32wl3x"}
    return {
        f: {
            "hal": f"{ST}/{hal.get(f, f'stm32{f}xx')}-hal-driver",
            "cmsis-device": f"{ST}/cmsis-device-{f}",
        }
        for f in FAMILIES
    }


def fetch(url: str) -> str | None:
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def published_declaration(job: tuple[str, str, str, str]) -> str | None:
    """Version that a HAL or CMSIS Device release declares in its own source."""
    kind, stem, repo, tag = job
    if kind == "hal":
        paths, reader = (f"Src/{stem}_hal.c", f"Inc/{stem}_hal.h"), versions.hal_version
    else:
        paths, reader = (f"Include/{stem}.h",), versions.cmsis_device_version
    for path in paths:
        text = fetch(f"https://raw.githubusercontent.com/{repo}/{tag}/{path}")
        if text and (version := reader(text)):
            return version
    return None


def audit_declarations(families: dict, tags: dict, pool: ThreadPoolExecutor) -> dict:
    """Releases whose source declares a version other than their tag."""
    jobs = []
    for repos in families.values():
        stem = repos["hal"].split("/")[1].removesuffix("-hal-driver")
        jobs += [(kind, stem, repo, tag) for kind, repo in repos.items() for tag in tags[repo]]
    wrong: dict[str, dict[str, str | None]] = {}
    for (_, _, repo, tag), declared in zip(jobs, pool.map(published_declaration, jobs)):
        if declared != tag_version(tag):
            wrong.setdefault(repo, {})[tag] = declared
            print(f"  audit: {repo} {tag} declares {declared}", file=sys.stderr)
    print(f"audited {len(jobs)} releases, {sum(map(len, wrong.values()))} differ", file=sys.stderr)
    return wrong


def pack(spec: dict, references: list[dict]) -> dict:
    """Store files as path -> blob id -> reference indexes."""
    files: dict[str, dict[str, list[int]]] = {}
    for index, reference in enumerate(references):
        for path, oid in reference["files"].items():
            files.setdefault(path, {}).setdefault(oid, []).append(index)
    return {
        "include": list(spec["include"]),
        "exclude": list(spec.get("exclude", ())),
        "references": [{k: v for k, v in r.items() if k != "files"} for r in references],
        "files": {path: files[path] for path in sorted(files)},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cache", type=Path, default=Path("build/st-cache"))
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)

    names = {s["repo"] for c in COMPONENTS.values() for s in c["sources"]}
    names |= {f"{ST}/STM32Cube{f.upper()}" for f in FAMILIES}
    with ThreadPoolExecutor(16) as pool:
        repos = dict(zip(names, pool.map(lambda n: Repo(n, args.cache), names)))
        built = pool.map(lambda kv: build_component(kv[0], kv[1], repos), COMPONENTS.items())
        components = dict(zip(COMPONENTS, built))
        packages = build_packages(components, repos)
        add_shared_snapshots(components, repos)

        families = family_repositories()
        wanted = sorted({r for f in families.values() for r in f.values()} | {UPSTREAM_FREERTOS})
        tags = dict(zip(wanted, pool.map(release_tags, wanted)))
        misdeclared = audit_declarations(families, tags, pool)

    table = {
        "generated": date.today().isoformat(),
        "components": {name: pack(COMPONENTS[name], refs) for name, refs in components.items()},
        "packages": {PACKAGE_FAMILY: packages},
        "families": families,
        "tags": tags,
        "misdeclared": misdeclared,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(table, indent=0, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n"
    )
    print(f"wrote {args.output} ({args.output.stat().st_size // 1024} KiB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
