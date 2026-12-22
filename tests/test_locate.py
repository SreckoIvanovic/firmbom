"""Copies of the libraries outside the folders that CubeMX manages."""

import pytest
from conftest import CORE, HAL, RTOS, USB, blob

from firmbom.scan import Status

DEVICE = "".join(
    f"#define __STM32F3_CMSIS_VERSION_{part} (0x0{number})\n"
    for part, number in (("MAIN", 2), ("SUB1", 3), ("SUB2", 8))
)


def flat(files: dict[str, str]) -> dict[str, str]:
    return {path.rsplit("/", 1)[-1]: text for path, text in files.items()}


def found(project) -> dict[str, tuple]:
    return {c.ref: (c.version, c.status) for c in project.scan().components}


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({f"lib/{p.lower()}": t for p, t in HAL["1.5.8"].items()}, id="lowercase"),
        pytest.param({f"st/{p}": t for p, t in flat(HAL["1.5.8"]).items()}, id="one-folder"),
        pytest.param(
            {f"vendor/STM32F3xx_HAL_Driver/{p}": t for p, t in HAL["1.5.8"].items()}, id="moved"
        ),
    ],
)
def test_moved_library_takes_the_place_of_the_managed_one(project, files):
    project.ioc()
    project.write("", files | {"st/my_code.c": "int mine;\n"})
    hal = project.component("hal")
    assert (hal.ref, hal.version, hal.status) == ("hal-f3", "1.5.8", Status.CONFIRMED)
    assert hal.compared == 4
    assert hal.warnings == []


def test_sources_far_from_the_headers_belong_to_the_copy(project):
    files = HAL["1.5.7"] | {"Src/stm32f3xx_hal_uart.c": "/* my fix */\n"}
    for part, folder in (("Inc/", "system/include/hal"), ("Src/", "system/src/hal")):
        project.write(folder, flat({p: t for p, t in files.items() if p.startswith(part)}))
    hal = project.component("hal")
    assert hal.locations == ["system/include/hal", "system/src/hal"]
    assert (hal.version, hal.compared) == ("1.5.7", 4)
    assert hal.differing == [("system/src/hal/stm32f3xx_hal_uart.c", [])]


def test_sources_of_another_copy_are_left_alone(project):
    project.write("lib/STM32F3xx_HAL_Driver", HAL["1.5.8"])
    project.write("old/src", flat({p: t for p, t in HAL["1.5.7"].items() if p.startswith("Src/")}))
    hal = project.component("hal")
    assert (hal.version, hal.status) == ("1.5.8", Status.CONFIRMED)
    assert hal.locations == ["lib/STM32F3xx_HAL_Driver"]


def test_modified_file_in_a_flat_folder_is_named(project):
    project.write("st", flat(HAL["1.5.7"] | {"Src/stm32f3xx_hal_uart.c": "/* my fix */\n"}))
    hal = project.component("hal")
    assert (hal.version, hal.status) == ("1.5.7", Status.READ)
    assert hal.differing == [("st/stm32f3xx_hal_uart.c", [])]


def test_extra_copy_is_listed_next_to_the_managed_one(project):
    project.ioc()
    project.hal(HAL["1.5.8"])
    project.write("old/STM32F3xx_HAL_Driver", HAL["1.5.7"])
    components = found(project)
    assert components["hal-f3"] == ("1.5.8", Status.CONFIRMED)
    assert components["hal-f3@old/STM32F3xx_HAL_Driver"] == ("1.5.7", Status.CONFIRMED)
    extra = next(c for c in project.scan().components if c.extra)
    # The package names the version CubeMX put into Drivers, not this one.
    assert len(extra.warnings) == 1
    assert "outside the folders" in extra.warnings[0]


def test_library_used_from_the_package_is_still_derived(project):
    project.ioc(library_copy="2")
    project.write("old/STM32F3xx_HAL_Driver", HAL["1.5.7"])
    components = found(project)
    assert components["hal-f3"] == ("1.5.8", Status.DERIVED)
    assert components["hal-f3@old/STM32F3xx_HAL_Driver"] == ("1.5.7", Status.CONFIRMED)


def test_copy_of_a_subproject_is_not_taken_for_the_main_one(project):
    project.ioc()
    project.ioc(folder="bootloader")
    project.write("bootloader/Drivers/STM32F3xx_HAL_Driver", HAL["1.5.7"])
    components = found(project)
    assert components["hal-f3"] == ("1.5.8", Status.DERIVED)
    assert "hal-f3@bootloader/Drivers/STM32F3xx_HAL_Driver" in components


def test_no_choice_between_several_moved_copies(project):
    project.ioc()
    for name in ("a", "b"):
        project.write(f"{name}/STM32F3xx_HAL_Driver", HAL["1.5.7"])
    refs = [ref for ref in found(project) if ref.startswith("hal")]
    assert refs == ["hal-f3@a/STM32F3xx_HAL_Driver", "hal-f3@b/STM32F3xx_HAL_Driver"]


def test_kernel_repository_layout(project):
    files = {path.removeprefix("Source/"): text for path, text in RTOS["10.0.1"].items()}
    project.write("lib/FreeRTOS-Kernel", files | {"portable/new/port.c": "/* other */\n"})
    rtos = project.component("freertos")
    assert (rtos.version, rtos.status) == ("10.0.1", Status.CONFIRMED)
    assert rtos.added == []


def test_kernel_split_into_header_and_source_folders(project):
    files = RTOS["10.0.1"]
    project.write("rtos/inc", {p.rsplit("/", 1)[-1]: t for p, t in files.items() if ".h" in p})
    project.write("rtos/src", {p.rsplit("/", 1)[-1]: t for p, t in files.items() if ".c" in p})
    rtos = project.component("freertos")
    assert (rtos.version, rtos.status, rtos.compared) == ("10.0.1", Status.CONFIRMED, len(files))


def test_folder_names_may_differ_in_case(project):
    project.ioc()
    project.write("drivers/stm32f3xx_hal_driver", HAL["1.5.8"])
    hal = project.component("hal")
    assert (hal.ref, hal.version, hal.status) == ("hal-f3", "1.5.8", Status.CONFIRMED)
    assert hal.locations == ["drivers/stm32f3xx_hal_driver"]


def test_usb_library_under_another_name(project):
    project.write("usb", USB["2.5.3"])
    usb = project.component("usb-device")
    assert (usb.version, usb.status, usb.compared) == ("2.5.3", Status.CONFIRMED, 3)


def test_core_version_is_not_taken_from_helper_headers(project):
    macros = "#define __CM4_CMSIS_VERSION_MAIN (0x04)\n#define __CM4_CMSIS_VERSION_SUB (0x1E)\n"
    helper = {"core_ca_mmu.h": "/* @version V1.01 */\n", "core_caFunc.h": "/* @version V3.10 */\n"}
    project.write("cmsis", {"core_cm4.h": "/* CMSIS */\n" + macros} | helper)
    assert project.component("cmsis-core").version == "4.30"


def test_adapted_startup_file_is_not_a_modified_library(project):
    template = "Source/Templates/system_stm32f3xx.c"
    data = project.table._data["components"]
    data["cmsis-device-f3"] = {
        "include": ["Include/", "Source/"],
        "exclude": [],
        "references": [{"version": "2.3.8", "repo": "r", "ref": "v2.3.8", "commit": "c" * 40}],
        "files": {"Include/stm32f3xx.h": {blob(DEVICE): [0]}, template: {blob("/* st */"): [0]}},
    }
    project.write("st", {"stm32f3xx.h": DEVICE, "system_stm32f3xx.c": "/* my clock */"})
    device = project.component("cmsis-device")
    assert (device.version, device.status) == ("2.3.8", Status.CONFIRMED)
    assert device.warnings == []


def test_both_header_folders_of_a_package_are_one_copy(project):
    for folder in ("fw/Drivers/CMSIS/Core/Include", "fw/Drivers/CMSIS/Include"):
        project.write(folder, CORE["5.1"])
    (core,) = project.scan().components
    assert core.locations == ["fw/Drivers/CMSIS/Core/Include", "fw/Drivers/CMSIS/Include"]


def test_files_that_only_share_a_name_are_ignored(project):
    project.freertos(RTOS["10.0.1"])
    project.write("cherry/core", {"usbd_core.h": "int usbd_initialize(void);\n"})
    project.write("test/support", {"task.h": "/* mock */\n"})
    project.write("test/stubs", {"stm32f3xx_hal_def.h": "/* stub */\n"})
    project.write("spl", {"stm32f4xx.h": "#define __STM32F4XX_STDPERIPH_VERSION_MAIN (0x01)\n"})
    project.write("Core/Inc", {"stm32f3xx_ll_usb.h": "/* STMicroelectronics */\n"})
    project.write(".git/STM32F3xx_HAL_Driver", HAL["1.5.7"])
    assert list(found(project)) == ["freertos"]
