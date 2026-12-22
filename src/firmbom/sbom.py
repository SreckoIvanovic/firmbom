"""Express a scanned project as a CycloneDX 1.6 JSON document."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from firmbom import __version__
from firmbom.reference import ReferenceTable
from firmbom.scan import Component, Evidence, Linkage, Project, Status

# CPE names were checked in the NVD CPE dictionary on 2026-12-22. FreeRTOS is the
# only covered component that has one. ST's own SBOM uses
# "cpe:2.3:a:amazon:aws-freertos-kernel", which NVD does not know, so scanners
# find nothing with it.
CPE = {"freertos": "cpe:2.3:o:amazon:freertos:{version}:*:*:*:*:*:*:*"}

# Without a map file, or if it does not tell, the scope is left out. Readers then
# have to assume "required".
_SCOPES = {Linkage.LINKED: "required", Linkage.NOT_LINKED: "excluded"}

_TECHNIQUES = {
    Status.CONFIRMED: "hash-comparison",
    Status.READ: "source-code-analysis",
    Status.DERIVED: "manifest-analysis",
}
# CycloneDX requires a number. These rank the methods; they are not probabilities.
_CONFIDENCE = {Status.CONFIRMED: 1, Status.READ: 0.8, Status.DERIVED: 0.5}


def build_sbom(
    project: Project,
    table: ReferenceTable,
    *,
    serial: uuid.UUID | None = None,
    timestamp: datetime | None = None,
) -> dict:
    timestamp = timestamp or datetime.now(timezone.utc)
    root_ref = "project"
    components = [_component(c, table) for c in project.components]
    refs = [c["bom-ref"] for c in components]

    properties = []
    if project.ioc:
        if project.ioc.mcu:
            properties.append(_property("mcu", project.ioc.mcu))
        if project.ioc.package:
            properties.append(_property("firmware-package", project.ioc.package))
    if project.map_file:
        properties.append(_property("map-file", project.map_file))
    properties += [_property("warning", w) for w in project.warnings]
    root = {"type": "firmware", "bom-ref": root_ref, "name": project.name}
    if properties:
        root["properties"] = properties

    return {
        "$schema": "http://cyclonedx.org/schema/bom-1.6.schema.json",
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "serialNumber": f"urn:uuid:{serial or uuid.uuid4()}",
        "version": 1,
        "metadata": {
            "timestamp": timestamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tools": {
                "components": [{"type": "application", "name": "firmbom", "version": __version__}]
            },
            "component": root,
        },
        "components": components,
        "dependencies": [{"ref": root_ref, "dependsOn": refs}, *({"ref": r} for r in refs)],
        # Only the components listed in the README are looked for.
        "compositions": [{"aggregate": "incomplete", "assemblies": [root_ref]}],
    }


def _component(component: Component, table: ReferenceTable) -> dict:
    result = {
        "type": "library",
        "bom-ref": component.ref,
        "supplier": {"name": "STMicroelectronics"},
        "name": component.name,
    }
    purl = package_url(component, table)
    if component.version:
        result["version"] = component.version
        if component.kind in CPE:
            result["cpe"] = CPE[component.kind].format(version=component.version)
    if component.linkage in _SCOPES:
        result["scope"] = _SCOPES[component.linkage]
    if component.differing:
        result["pedigree"] = _pedigree(component, purl)
    elif purl:
        result["purl"] = purl
    evidence = _evidence(component)
    if evidence:
        result["evidence"] = evidence
    result["properties"] = _properties(component)
    return result


def package_url(component: Component, table: ReferenceTable) -> str | None:
    """purl of a published source; None if no such release is known to exist."""
    reference = component.reference or component.baseline
    if reference and not reference.untagged:
        return _github(reference.repo, reference.ref)
    if reference and reference.ref == reference.commit:
        return _github(reference.repo, reference.commit)
    if component.version is None or reference:
        return None
    if component.status is Status.CONFIRMED:
        return None  # several published states fit; naming one would be a guess
    tag = table.release_tag(component.repo, component.version)
    return _github(component.repo, tag) if tag else None


def _github(repo: str, ref: str) -> str:
    # The purl specification requires lowercase GitHub names.
    return f"pkg:github/{repo.lower()}@{ref}"


def _pedigree(component: Component, purl: str | None) -> dict:
    """Files that match no release: name the closest one, not as the identity."""
    ancestor = {"type": "library", "name": component.name, "version": component.baseline.version}
    if purl:
        ancestor["purl"] = purl
    return {
        "ancestors": [ancestor],
        "notes": f"{len(component.differing)} of {component.compared} compared files differ "
        f"from {component.baseline.label}.",
    }


def _evidence(component: Component) -> dict:
    result = {}
    # Every version some evidence points to is listed, so conflicts stay visible.
    by_version: dict[str, list[Evidence]] = {}
    for item in component.evidence:
        if item.kind in _TECHNIQUES:
            by_version.setdefault(item.version, []).append(item)
    identities = []
    for version, items in sorted(by_version.items(), key=lambda kv: kv[0] != component.version):
        methods = [
            {
                "technique": _TECHNIQUES[item.kind],
                "confidence": _CONFIDENCE[item.kind],
                "value": f"{item.source}: {item.detail}" if item.detail else item.source,
            }
            for item in items
        ]
        identities.append(
            {
                "field": "version",
                "confidence": max(m["confidence"] for m in methods),
                "concludedValue": version,
                "methods": methods,
            }
        )
    if identities:
        result["identity"] = identities
    if component.folders:
        result["occurrences"] = [{"location": f} for f in component.locations]
    return result


def _properties(component: Component) -> list[dict]:
    properties = [_property("version-status", component.status.value)]
    if component.compared:
        properties.append(_property("files-compared", str(component.compared)))
    for path, known in component.differing:
        name = "file-from-other-release" if known else "unrecognized-file"
        properties.append(_property(name, f"{path} ({', '.join(known)})" if known else path))
    properties += [_property("added-file", path) for path in component.added]
    if component.linkage:
        properties.append(_property("linkage", component.linkage.value))
    if component.linkage_note:
        properties.append(_property("linkage-note", component.linkage_note))
    properties += [_property("linked-file", path) for path in component.linked_files]
    properties += [_property("warning", w) for w in component.warnings]
    return properties


def _property(name: str, value: str) -> dict:
    return {"name": f"firmbom:{name}", "value": value}
