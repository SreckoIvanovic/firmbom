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
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from firmbom import versions

OUTPUT = Path(__file__).resolve().parents[1] / "src/firmbom/data/st_reference.json"
ST = "STMicroelectronics"

# fmt: off
FAMILIES = (
    "c0", "f0", "f1", "f2", "f3", "f4", "f7", "g0", "g4", "h5", "h7", "h7rs", "l0",
    "l1", "l4", "l5", "n6", "u0", "u3", "u5", "wb", "wb0", "wba", "wl", "wl3",
)
# fmt: on
RELEASE_TAG = r"v\d+\.\d+\.\d+"
UPSTREAM_FREERTOS = "FreeRTOS/FreeRTOS-Kernel"

# For every component: where releases are published, which tags are releases,
# which part of the tree is compared, and where STM32Cube packages keep it.
# "strip" is removed from repository paths so that they line up with the paths
# inside a CubeMX project.
SHARED = {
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
        "reader": partial(versions.declared, "cmsis-core"),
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
        "reader": partial(versions.declared, "freertos"),
    },
}


def family_stem(family: str) -> str:
    """Prefix of a family's file names, such as stm32f3xx, stm32wb0x or stm32h7rsxx."""
    return {"wb0": "stm32wb0x", "wl3": "stm32wl3x"}.get(family, f"stm32{family}xx")


def package_name(family: str) -> str:
    return f"{ST}/STM32Cube{family.upper()}"


def family_components(family: str) -> dict[str, dict]:
    """The HAL and CMSIS Device components, which every family has its own of."""
    stem = family_stem(family)
    return {
        f"hal-{family}": {
            "sources": [{"repo": f"{ST}/{stem}-hal-driver", "tags": RELEASE_TAG}],
            "include": ("Inc/", "Src/"),
            "package_path": f"Drivers/{stem}_HAL_Driver",
            "version_file": (f"Src/{stem}_hal.c", f"Inc/{stem}_hal.h"),
            "reader": partial(versions.declared, "hal"),
        },
        f"cmsis-device-{family}": {
            "sources": [{"repo": f"{ST}/cmsis-device-{family}", "tags": RELEASE_TAG}],
            "include": ("Include/", "Source/"),
            "package_path": f"Drivers/CMSIS/Device/ST/{stem}",
            "version_file": f"Include/{stem}.h",
            "reader": partial(versions.declared, "cmsis-device"),
        },
    }


COMPONENTS = {name: spec for f in FAMILIES for name, spec in family_components(f).items()} | SHARED


class Repo:
    def __init__(self, name: str, cache: Path):
        self.name = name
        self.path = cache / (name.split("/")[1] + ".git")
        self.url = url = f"https://github.com/{name}"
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

    def ensure(self, commit: str) -> None:
        """Fetch a commit that no branch or tag of the clone leads to."""
        known = subprocess.run(
            ["git", "-C", str(self.path), "cat-file", "-e", commit],
            check=False,
            capture_output=True,
        )
        if known.returncode:
            self.git("fetch", "-q", "--filter=blob:none", self.url, commit)

    def tree(self, ref: str, *folders: str) -> tuple[dict[str, str], dict[str, str]]:
        """Return (files, submodules), both mapping path to object id."""
        files, submodules = {}, {}
        for entry in self.git("ls-tree", "-r", "-z", ref, *folders).decode().split("\0"):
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
    """Files below the first prefix that has any, relative to that prefix.

    Case is ignored: the folder of family WB0 is STM32WB0X, that of F3 STM32F3xx.
    """
    for prefix in as_tuple(prefixes):
        low = prefix.lower()
        found = {p[len(low) :]: oid for p, oid in files.items() if p.lower().startswith(low)}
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


def build_component(
    name: str, spec: dict, repos: dict[str, Repo], misdeclared: dict, mistagged: dict
) -> list[dict]:
    """One reference per published version and content."""
    references = []
    for source in spec["sources"]:
        repo = repos[source["repo"]]
        for tag in repo.tags(source["tags"]):
            files = under(repo.tree(tag)[0], source.get("strip", ""))
            tracked = compared(spec, files)
            if not tracked:
                continue
            released = mistagged.get(repo.name, {}).get(tag, tag_version(tag))
            if name in SHARED:
                declared = declared_version(spec, repo, files)
            else:
                declared = misdeclared.get(repo.name, {}).get(tag, released)
            # CMSIS-Core has its own number; the tag is the CMSIS pack release.
            version = declared if name == "cmsis-core" else released
            if version is None:
                print(f"  skipped {name} {tag}: no version", file=sys.stderr)
                continue
            same = [r for r in references if r["files"] == tracked]
            if any(r["version"] == version for r in same):
                continue
            # Two versions with the same files are both kept, because a project
            # with those files cannot be told to use either of them.
            for other in same:
                print(f"  note: {name} {tag} has the files of {other['ref']}", file=sys.stderr)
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


def package_contents(family: str, tag: str, repos: dict[str, Repo]) -> dict[str, dict]:
    """The state of every component in one release of an STM32Cube package."""
    package_repo = repos[package_name(family)]
    files, submodules = package_repo.tree(tag, "Drivers/", "Middlewares/")
    submodules = {path.lower(): commit for path, commit in submodules.items()}
    contents = {}
    for name, spec in (family_components(family) | SHARED).items():
        for path in as_tuple(spec["package_path"]):
            if commit := submodules.get(path.lower()):
                repo, ref = repos[spec["sources"][0]["repo"]], commit
                repo.ensure(commit)
                found = repo.tree(commit)[0]
            else:
                repo, ref, commit = package_repo, tag, package_repo.commit(tag)
                found = under(files, path + "/")
            if tracked := compared(spec, found):
                contents[name] = {
                    "repo": repo,
                    "ref": ref,
                    "commit": commit,
                    "all": found,
                    "files": tracked,
                }
                break
    return contents


def build_packages(
    components: dict[str, list[dict]], repos: dict[str, Repo], pool: ThreadPoolExecutor
) -> dict:
    """Map each STM32Cube release to the component references it ships.

    ST also ships states that it never tagged as a release. They are added to the
    references; without them such files would look as if the user had edited them.
    """
    jobs = [(f, tag) for f in FAMILIES for tag in repos[package_name(f)].tags(RELEASE_TAG)]
    packages: dict[str, dict] = {f.upper(): {} for f in FAMILIES}
    for (family, tag), contents in zip(jobs, pool.map(lambda j: package_contents(*j, repos), jobs)):
        shipped = {}
        for name, state in contents.items():
            matches = [r for r in components[name] if r["files"] == state["files"]]
            if len(matches) > 1:
                declared = declared_version(COMPONENTS[name], state["repo"], state["all"])
                matches = (
                    [r for r in matches if r["commit"] == state["commit"]]
                    or [r for r in matches if r["version"] == declared]
                    or matches
                )
            if not matches:
                version = declared_version(COMPONENTS[name], state["repo"], state["all"])
                if version is None:
                    print(f"  skipped {name} in {family} {tag}: no version", file=sys.stderr)
                    continue
                # Packages may leave out a few files of a release.
                matches = [
                    r
                    for r in components[name]
                    if r["version"] == version and state["files"].items() <= r["files"].items()
                ]
            if not matches:
                matches = [
                    {
                        "version": version,
                        "repo": state["repo"].name,
                        "ref": state["ref"],
                        "commit": state["commit"],
                        "untagged": True,
                        "package": f"STM32Cube{family.upper()} {tag}",
                        "files": state["files"],
                    }
                ]
                components[name] += matches
                print(f"  note: {name} in {family} {tag} is an untagged {version}", file=sys.stderr)
            shipped[name] = components[name].index(matches[0])
        packages[family.upper()][tag_version(tag)] = {
            "commit": repos[package_name(family)].commit(tag),
            "components": shipped,
        }
    return packages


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
    return {
        f: {"hal": f"{ST}/{family_stem(f)}-hal-driver", "cmsis-device": f"{ST}/cmsis-device-{f}"}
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
        paths = (f"Src/{stem}_hal.c", f"Inc/{stem}_hal.h")
    else:
        paths = (f"Include/{stem}.h",)
    for path in paths:
        text = fetch(f"https://raw.githubusercontent.com/{repo}/{tag}/{path}")
        if text and (version := versions.declared(kind, text)):
            return version
    return None


def audit_declarations(
    families: dict, tags: dict, pool: ThreadPoolExecutor
) -> tuple[dict[str, dict], dict[str, dict]]:
    """Releases whose source declares a version other than their tag.

    ST's release notes decide which of the two is wrong. Returns (wrong number in
    the source, wrong tag), both mapping repository and tag to the source's number.
    """
    jobs = []
    for repos in families.values():
        stem = repos["hal"].split("/")[1].removesuffix("-hal-driver")
        jobs += [(kind, stem, repo, tag) for kind, repo in repos.items() for tag in tags[repo]]
    misdeclared: dict[str, dict[str, str | None]] = {}
    mistagged: dict[str, dict[str, str]] = {}
    for (_, _, repo, tag), declared in zip(jobs, pool.map(published_declaration, jobs)):
        if declared != tag_version(tag):
            page = fetch(f"https://raw.githubusercontent.com/{repo}/{tag}/Release_Notes.html")
            notes = versions.release_notes_version(page or "")
            wrong = mistagged if declared and notes == declared else misdeclared
            wrong.setdefault(repo, {})[tag] = declared
            print(f"  audit: {repo} {tag} declares {declared}, notes say {notes}", file=sys.stderr)
    counts = [sum(map(len, w.values())) for w in (misdeclared, mistagged)]
    print(f"audited {len(jobs)} releases: {counts[0]} wrong numbers, {counts[1]} wrong tags")
    return misdeclared, mistagged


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
    names |= {package_name(f) for f in FAMILIES}
    with ThreadPoolExecutor(16) as pool:
        repos = dict(zip(names, pool.map(lambda n: Repo(n, args.cache), names)))

        families = family_repositories()
        wanted = sorted({r for f in families.values() for r in f.values()} | {UPSTREAM_FREERTOS})
        tags = dict(zip(wanted, pool.map(release_tags, wanted)))
        misdeclared, mistagged = audit_declarations(families, tags, pool)

        built = pool.map(
            lambda kv: build_component(kv[0], kv[1], repos, misdeclared, mistagged),
            COMPONENTS.items(),
        )
        components = dict(zip(COMPONENTS, built))
        packages = build_packages(components, repos, pool)

    table = {
        "generated": date.today().isoformat(),
        "components": {name: pack(COMPONENTS[name], refs) for name, refs in components.items()},
        "packages": packages,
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
