import json

import pytest
from conftest import HAL, RTOS, USB
from cyclonedx.schema import SchemaVersion
from cyclonedx.validation.json import JsonStrictValidator

from firmbom.cli import main
from firmbom.sbom import build_sbom


def build(project) -> dict:
    sbom = build_sbom(project.scan(), project.table)
    error = JsonStrictValidator(SchemaVersion.V1_6).validate_str(json.dumps(sbom))
    assert error is None, error
    return {c["bom-ref"]: c for c in sbom["components"]} | {"": sbom}


def properties(component: dict, name: str) -> list[str]:
    return [p["value"] for p in component["properties"] if p["name"] == f"firmbom:{name}"]


def test_confirmed_component(project):
    project.ioc(ips=("FREERTOS",))
    project.freertos(RTOS["10.0.1"])
    rtos = build(project)["freertos"]
    assert rtos["version"] == "10.0.1"
    assert rtos["cpe"] == "cpe:2.3:o:amazon:freertos:10.0.1:*:*:*:*:*:*:*"
    assert rtos["purl"] == "pkg:github/stmicroelectronics/stm32-mw-freertos@v10.0.1"
    assert properties(rtos, "version-status") == ["confirmed-by-hash"]


def test_derived_component_is_marked(project):
    project.ioc(ips=("USB_DEVICE",))
    usb = build(project)["usb-device"]
    assert usb["version"] == "2.5.3"
    assert properties(usb, "version-status") == ["derived-from-package"]
    techniques = [m["technique"] for i in usb["evidence"]["identity"] for m in i["methods"]]
    assert techniques == ["manifest-analysis"]
    assert "occurrences" not in usb["evidence"]


def test_unknown_version_is_left_out(project):
    project.ioc("STM32Cube FW_F3 V9.9.9", ips=("FREERTOS",))
    rtos = build(project)["freertos"]
    assert not {"version", "cpe", "purl"} & rtos.keys()
    assert properties(rtos, "version-status") == ["unknown"]


def test_modified_component_descends_from_the_release(project):
    project.hal(HAL["1.5.7"] | {"Src/stm32f3xx_hal_uart.c": "/* my fix */\n"})
    hal = build(project)["hal-f3"]
    assert "purl" not in hal
    ancestor = hal["pedigree"]["ancestors"][0]
    assert ancestor["purl"] == "pkg:github/stmicroelectronics/stm32f3xx-hal-driver@v1.5.7"
    assert properties(hal, "unrecognized-file") == [
        "Drivers/STM32F3xx_HAL_Driver/Src/stm32f3xx_hal_uart.c"
    ]


def test_conflicting_versions_are_both_listed(project):
    project.ioc()
    project.hal(HAL["1.5.7"])
    hal = build(project)["hal-f3"]
    assert [i["concludedValue"] for i in hal["evidence"]["identity"]] == ["1.5.7", "1.5.8"]
    assert properties(hal, "warning")


def test_document_does_not_claim_completeness(project):
    project.ioc()
    sbom = build(project)[""]
    assert sbom["compositions"][0]["aggregate"] == "incomplete"
    assert sbom["metadata"]["component"]["name"] == "demo"


def test_cli_writes_file_and_summary(project, tmp_path_factory, capsys):
    # Uses the bundled reference table, in which these made-up files do not exist.
    project.ioc(ips=("USB_DEVICE",))
    project.usb(USB["2.5.3"])
    output = tmp_path_factory.mktemp("out") / "sbom.json"
    assert main([str(project.root), "-o", str(output)]) == 0
    assert json.loads(output.read_text(encoding="utf-8"))["bomFormat"] == "CycloneDX"
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "STM32F3xx_HAL_Driver" in captured.err


@pytest.mark.parametrize("quiet", [True, False])
def test_cli_prints_json_to_stdout(project, capsys, quiet):
    project.ioc()
    assert main([str(project.root), *(["-q"] if quiet else [])]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["specVersion"] == "1.6"
    assert bool(captured.err) is not quiet


def test_cli_reports_errors(tmp_path, capsys):
    assert main([str(tmp_path / "nowhere")]) == 2
    assert "does not exist" in capsys.readouterr().err
