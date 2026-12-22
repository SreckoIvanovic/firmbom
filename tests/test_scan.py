import pytest
from conftest import CORE, HAL, RTOS, USB, hal_files

from firmbom.scan import ScanError, Status, scan


def has_warning(component, *words) -> bool:
    return any(all(w in warning for w in words) for warning in component.warnings)


# --- confirmation by hash ---


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_identical_files_confirm_the_version(project, newline):
    project.ioc()
    project.hal(HAL["1.5.8"], newline)
    hal = project.component("hal")
    assert (hal.version, hal.status) == ("1.5.8", Status.CONFIRMED)
    assert hal.reference.ref == "v1.5.8"
    assert hal.warnings == []


def test_hash_corrects_a_number_st_forgot_to_bump(project):
    project.hal(HAL["1.5.9"])
    hal = project.component("hal")
    assert (hal.version, hal.status) == ("1.5.9", Status.CONFIRMED)
    assert has_warning(hal, "declare 1.5.8", "identical to release 1.5.9")


def test_files_that_fit_several_releases_do_not_confirm(project):
    project.usb({"Class/CDC/usbd_cdc.c": USB["2.5.3"]["Class/CDC/usbd_cdc.c"]})
    usb = project.component("usb-device")
    assert (usb.version, usb.status) == (None, Status.UNKNOWN)
    assert has_warning(usb, "2.5.2, 2.5.3")


# --- modified files ---


def test_modified_file_is_named(project):
    project.ioc()
    project.hal(HAL["1.5.7"] | {"Src/stm32f3xx_hal_uart.c": "/* my fix */\n"})
    hal = project.component("hal")
    assert (hal.version, hal.status) == ("1.5.7", Status.READ)
    assert hal.differing == [("Drivers/STM32F3xx_HAL_Driver/Src/stm32f3xx_hal_uart.c", [])]
    assert has_warning(hal, "1 of 4 files differ", "stm32f3xx_hal_uart.c (in no known release)")


def test_file_from_another_release_is_not_called_modified(project):
    name = "Src/stm32f3xx_hal_uart.c"
    project.hal(HAL["1.5.7"] | {name: HAL["1.5.8"][name]})
    hal = project.component("hal")
    assert hal.differing == [(f"Drivers/STM32F3xx_HAL_Driver/{name}", ["1.5.8"])]
    assert has_warning(hal, "from 1.5.8")


def test_added_source_file_is_reported(project):
    project.hal(HAL["1.5.8"] | {"Src/extra.c": "int x;\n"})
    hal = project.component("hal")
    assert hal.status is Status.CONFIRMED
    assert has_warning(hal, "Src/extra.c")


def test_dsp_headers_next_to_cmsis_core_are_ignored(project):
    project.write("Drivers/CMSIS/Include", CORE["5.1"] | {"arm_math.h": "/* dsp */\n"})
    core = project.component("cmsis-core")
    assert (core.version, core.status) == ("5.1", Status.CONFIRMED)
    assert core.warnings == []


# --- read from file ---


def test_family_without_reference_data_is_only_read(project):
    text = HAL["1.5.8"]["Src/stm32f3xx_hal.c"].replace("F3xx", "F4xx")
    text = text.replace("0x05U", "0x08U", 1).replace("SUB2 (0x08U)", "SUB2 (0x03U)")
    project.write("Drivers/STM32F4xx_HAL_Driver", {"Src/stm32f4xx_hal.c": text})
    hal = project.component("hal")
    assert (hal.version, hal.status) == ("1.8.3", Status.READ)


def test_version_shared_by_a_misnumbered_release_is_flagged(project):
    project.hal(HAL["1.5.8"] | {"Src/stm32f3xx_hal_uart.c": "/* mine */\n"})
    assert has_warning(project.component("hal"), "v1.5.9 also declares 1.5.8")


def device_header(macro: str) -> str:
    main, sub1, sub2 = macro.split(".")
    return (
        "/**\n  * @version V2.1.0\n  */\n"
        f"#define __STM32F3_DEVICE_VERSION_MAIN (0x0{main})\n"
        f"#define __STM32F3_DEVICE_VERSION_SUB1 (0x0{sub1})\n"
        f"#define __STM32F3_DEVICE_VERSION_SUB2 (0x0{sub2})\n"
    )


def test_two_numbers_in_one_file_are_both_reported(project):
    folder = "Drivers/CMSIS/Device/ST/STM32F3xx"
    project.write(folder, {"Include/stm32f3xx.h": device_header("2.0.0")})
    device = project.component("cmsis-device")
    assert (device.version, device.status) == ("2.1.0", Status.READ)
    assert has_warning(device, "2.1.0 in the file header but 2.0.0 in the version macro")
    assert {e.version for e in device.evidence} == {"2.1.0", "2.0.0"}


def test_agreeing_numbers_give_no_warning(project):
    folder = "Drivers/CMSIS/Device/ST/STM32F3xx"
    project.write(folder, {"Include/stm32f3xx.h": device_header("2.1.0")})
    assert not has_warning(project.component("cmsis-device"), "states")


# --- derivation from the ST package ---


def test_missing_drivers_folder_is_derived(project):
    project.ioc()
    hal = project.component("hal")
    assert (hal.version, hal.status) == ("1.5.8", Status.DERIVED)
    assert has_warning(hal, "not in the project tree")


def test_middleware_is_only_expected_when_the_ioc_uses_it(project):
    project.ioc(ips=("USB", "FREERTOS"))
    found = {c.kind: c for c in project.scan().components}
    assert found["freertos"].status is Status.DERIVED
    assert "usb-device" not in found


def test_package_decides_between_equally_good_releases(project):
    project.ioc(ips=("USB_DEVICE",))
    project.usb({"Class/CDC/usbd_cdc.c": USB["2.5.3"]["Class/CDC/usbd_cdc.c"]})
    usb = project.component("usb-device")
    assert (usb.version, usb.status) == ("2.5.3", Status.DERIVED)


def test_modified_library_without_a_number_is_derived_and_flagged(project):
    project.ioc(ips=("USB_DEVICE",))
    project.usb(USB["2.5.3"] | {"Class/CDC/usbd_cdc.c": "/* mine */\n"})
    usb = project.component("usb-device")
    assert (usb.version, usb.status) == ("2.5.3", Status.DERIVED)
    assert has_warning(usb, "1 of 3 files differ")


def test_package_is_not_trusted_against_the_files(project):
    project.ioc(ips=("USB_DEVICE",))
    project.usb(USB["2.5.2"] | {"Class/CDC/usbd_cdc.c": "/* mine */\n"})
    usb = project.component("usb-device")
    assert (usb.version, usb.status) == (None, Status.UNKNOWN)
    assert has_warning(usb, "closest is 2.5.2")
    assert any(e.version == "2.5.3" for e in usb.evidence)


def test_conflict_between_files_and_package_reports_both(project):
    project.ioc()
    project.hal(HAL["1.5.7"])
    hal = project.component("hal")
    assert hal.version == "1.5.7"
    assert has_warning(hal, "1.5.7", "contains 1.5.8")


# --- unknown versions ---


@pytest.mark.parametrize(
    "package, family, message",
    [
        ("STM32Cube FW_F3 V9.9.9", "STM32F3", "not in the reference table"),
        ("STM32Cube FW_F3 V1.9.0", "STM32F3", "older than the packages"),
        ("STM32Cube FW_F4 V1.28.1", "STM32F4", "no reference data"),
        ("", "STM32F3", "does not name"),
    ],
)
def test_underivable_version_is_unknown(project, package, family, message):
    project.ioc(package, family)
    result = project.scan()
    assert any(message in w for w in result.warnings)
    assert result.components
    for component in result.components:
        assert (component.version, component.status) == (None, Status.UNKNOWN)
        assert has_warning(component, "could not be established")


def test_unreadable_version_without_ioc_is_unknown(project):
    project.hal({"Src/stm32f3xx_hal.c": "/* number removed */\n"})
    hal = project.component("hal")
    assert (hal.version, hal.status) == (None, Status.UNKNOWN)


# --- input ---


def test_project_without_ioc(project):
    project.freertos(RTOS["10.0.1"])
    result = project.scan()
    assert [c.kind for c in result.components] == ["freertos"]
    assert any("no .ioc" in w for w in result.warnings)


def test_cmsis_rtos_template_is_not_freertos(project):
    project.ioc()
    project.write("Drivers/CMSIS/RTOS2/Template", {"cmsis_os2.c": "/* api */\n"})
    assert "freertos" not in {c.kind for c in project.scan().components}


def test_bad_inputs(project, table):
    with pytest.raises(ScanError, match="does not exist"):
        scan(project.root / "nowhere", table)
    with pytest.raises(ScanError, match="no known Drivers"):
        project.scan()
    (project.root / "a.ioc").touch()
    (project.root / "b.ioc").touch()
    with pytest.raises(ScanError, match="several .ioc"):
        project.scan()


def test_copies_with_different_versions_are_reported(project):
    header = "#define __CM_CMSIS_VERSION_MAIN (5U)\n#define __CM_CMSIS_VERSION_SUB ({}U)\n"
    for folder, sub in (("Drivers/CMSIS/Core/Include", 1), ("Drivers/CMSIS/Include", 6)):
        project.write(folder, {"cmsis_version.h": header.format(sub), "core_cm4.h": "\n"})
    assert has_warning(project.component("cmsis-core"), "5.1 in", "5.6 in")


def test_helper_declares_what_it_says():
    assert "0x07U" in hal_files("1.5.7", "x")["Src/stm32f3xx_hal.c"]


def test_folder_name_with_a_capital_x(tmp_path, table):
    folder = tmp_path / "Drivers/CMSIS/Device/ST/STM32WB0X"
    folder.mkdir(parents=True)
    names = [c.name for c in scan(tmp_path, table).components]
    assert names == ["cmsis-device-wb0"]


def test_two_versions_with_the_same_files_are_not_a_confirmation(project):
    data = project.table._data["components"]["hal-f3"]
    data["references"].append(data["references"][1] | {"version": "1.6.0", "ref": "v1.6.0"})
    for blobs in data["files"].values():
        for indexes in blobs.values():
            if 1 in indexes:
                indexes.append(3)
    project.ioc()
    project.hal(HAL["1.5.8"])
    hal = project.component("hal")
    assert (hal.version, hal.status) == ("1.5.8", Status.READ)
