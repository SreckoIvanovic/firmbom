"""Which components a linker map file shows to be in the firmware."""

import json

import pytest
from conftest import CORE, HAL, RTOS, USB
from cyclonedx.schema import SchemaVersion
from cyclonedx.validation.json import JsonStrictValidator

from firmbom.cli import main, summary
from firmbom.linkage import apply_map
from firmbom.linkmap import MapError, read_map
from firmbom.sbom import build_sbom
from firmbom.scan import Linkage, Status


def gnu_map(*linked: str, removed: tuple[str, ...] = ()) -> str:
    """Laid out like the output of arm-none-eabi-ld -Map."""
    lines = ["", "Discarded input sections", ""]
    lines += [f" .text          0x00000000       0x2c {name}" for name in removed]
    lines += ["", "Memory Configuration", "", "Linker script and memory map", ""]
    lines += ["LOAD " + name for name in linked + removed]
    lines += ["", ".text           0x08000188     0x2124", " *(.text)"]
    for name in linked:
        lines += [
            f" .text          0x08000188        0x0 {name}",
            " .text.a_function_with_a_long_name",
            f"                0x08000188       0x40 {name}",
            "                0x08000188                a_function_with_a_long_name",
            " *fill*         0x080001c8        0x2 ",
        ]
    lines += [f" .text          0x080001ca        0x0 {name}" for name in removed]
    lines += ["", "._user_heap_stack_with_a_long_name"]
    lines += ["                0x20000074      0x604 load address 0x0800235c"]
    lines += ["", ".debug_info     0x00000000    0x15273"]
    lines += [f" .debug_info    0x00000000     0x1d2c {name}" for name in linked + removed]
    lines += ["                                 0x44 (size before relaxing)"]
    lines += ["", "Cross Reference Table", "", "Symbol      File", "main    build/main.o", ""]
    return "\n".join(lines)


def arm_map(*linked: str, removed: tuple[str, ...] = ()) -> str:
    """Laid out like the output of Keil's armlink --info=sizes --map."""
    head = "      Code (inc. data)   RO Data    RW Data    ZI Data      Debug   Object Name"
    lines = ["", "Section Cross References", "", "    main.o(i.main) refers to gone.o(i.x) for x"]
    lines += [f"    Removing {name}(.text), (120 bytes)." for name in removed]
    lines += ["", "=====", "", "Image component sizes", "", "", head, ""]
    lines += [
        f"       122         18          0          4          0       3603   {n}" for n in linked
    ]
    lines += [
        f"         0          0          0          0          0       1200   {n}" for n in removed
    ]
    lines += [
        "",
        "    ------",
        "      5554       1010      4096      96     3936     612345   Object Totals",
    ]
    return "\n".join(lines) + "\n"


def iar_map(*linked: str) -> str:
    """Laid out like the output of IAR ilinkarm."""
    lines = ["*** PLACEMENT SUMMARY", "***", "", "*** MODULE SUMMARY", "***", ""]
    lines += ["    Module                    ro code  ro data  rw data", r"C:\demo\Obj: [1]"]
    lines += [f"    {name:28}2 236       18" for name in linked]
    lines += ["    -----", "    Total:   18 026", "", "*** ENTRY LIST", "***", "    gone.o   1"]
    return "\n".join(lines) + "\n"


HAL_C = ("stm32f3xx_hal", "stm32f3xx_hal_uart")


@pytest.fixture
def linked(project):
    """Scan the project with a map file and return its components by reference."""

    def run(text: str, path: str = "build/demo.map"):
        folder, _, name = path.rpartition("/")
        project.write(folder, {name: text})
        result = project.scan()
        apply_map(result, read_map(project.root / path), project.root / path)
        return result, {c.ref: c for c in result.components}

    return run


@pytest.mark.parametrize("make", [gnu_map, arm_map])
def test_removed_library_is_not_linked(project, linked, make):
    project.ioc()
    project.hal(HAL["1.5.8"])
    project.freertos(RTOS["10.0.1"])
    objects = make("main.o", "stm32f3xx_hal.o", removed=("tasks.o", "stm32f3xx_hal_uart.o"))
    _, components = linked(objects)
    hal, rtos = components["hal-f3"], components["freertos"]
    assert hal.linkage is Linkage.LINKED
    assert hal.linked_files == ["Drivers/STM32F3xx_HAL_Driver/Src/stm32f3xx_hal.c"]
    assert rtos.linkage is Linkage.NOT_LINKED
    assert rtos.linked_files == []


def test_iar_map(project, linked):
    project.hal(HAL["1.5.8"])
    project.freertos(RTOS["10.0.1"])
    _, components = linked(iar_map("main.o", "stm32f3xx_hal_uart.o"))
    assert components["hal-f3"].linked_files[0].endswith("stm32f3xx_hal_uart.c")
    assert components["freertos"].linkage is Linkage.NOT_LINKED


@pytest.mark.parametrize(
    "name",
    [
        "./Drivers/STM32F3xx_HAL_Driver/Src/stm32f3xx_hal.o",
        r"build\Drivers\STM32F3xx_HAL_Driver\Src\stm32f3xx_hal.o",
        "CMakeFiles/demo.dir/Drivers/STM32F3xx_HAL_Driver/Src/stm32f3xx_hal.c.obj",
        "build/libhal.a(stm32f3xx_hal.o)",
    ],
)
def test_object_names_of_build_tools(project, linked, name):
    project.hal(HAL["1.5.8"])
    _, components = linked(gnu_map(name))
    assert components["hal-f3"].linkage is Linkage.LINKED


def test_paths_tell_copies_apart(project, linked):
    project.ioc()
    project.hal(HAL["1.5.8"])
    project.ioc(folder="boot")
    project.write("boot/Drivers/STM32F3xx_HAL_Driver", HAL["1.5.7"])
    name = "./Drivers/STM32F3xx_HAL_Driver/Src/stm32f3xx_hal.o"

    _, components = linked(gnu_map(name), "Debug/demo.map")
    extra = components["hal-f3@boot/Drivers/STM32F3xx_HAL_Driver"]
    assert components["hal-f3"].linkage is Linkage.LINKED
    assert extra.linkage is Linkage.NOT_LINKED
    assert extra.warnings == []

    _, components = linked(gnu_map(name), "boot/Debug/boot.map")
    assert components["hal-f3"].linkage is Linkage.NOT_LINKED
    assert components[extra.ref].linkage is Linkage.LINKED


def test_bare_names_do_not_tell_copies_apart(project, linked):
    project.ioc()
    project.hal(HAL["1.5.8"])
    project.write("old/STM32F3xx_HAL_Driver", HAL["1.5.7"])
    result, components = linked(arm_map("stm32f3xx_hal.o"))
    assert {c.linkage for c in components.values() if c.kind == "hal"} == {Linkage.UNKNOWN}
    assert "does not tell which copy" in components["hal-f3"].linkage_note
    assert "may not be part of the firmware" in summary(result)


def test_user_file_with_the_name_of_a_library_file(project, linked):
    project.freertos(RTOS["10.0.1"])
    project.write("app", {"tasks.c": "int mine;\n"})
    _, components = linked(gnu_map("./app/tasks.o"))
    assert components["freertos"].linkage is Linkage.NOT_LINKED
    _, components = linked(arm_map("tasks.o"))
    assert components["freertos"].linkage is Linkage.UNKNOWN


def test_library_outside_the_project_is_recognized(project, linked):
    project.ioc(ips=("USB_DEVICE", "FREERTOS"), library_copy="2")
    project.write("Src", {"main.c": "int main(void);\n"})
    _, components = linked(gnu_map("Src/main.o", "C:/ST/Repository/usbd_core.o"))
    assert components["usb-device"].status is Status.DERIVED
    assert components["usb-device"].linkage is Linkage.LINKED
    assert components["freertos"].linkage is Linkage.NOT_LINKED


def test_startup_and_system_files_stand_for_cmsis_device(project, linked):
    project.ioc()
    project.write("Src", {"system_stm32f3xx.c": "/* clock */\n", "main.c": "\n"})
    _, components = linked(gnu_map("build/main.o", "build/system_stm32f3xx.o"))
    assert components["cmsis-device-f3"].linked_files == ["Src/system_stm32f3xx.c"]
    _, components = linked(gnu_map("build/main.o"))
    assert components["cmsis-device-f3"].linkage is Linkage.UNKNOWN


def test_headers_are_never_called_unused(project, linked):
    project.write("Drivers/CMSIS/Include", CORE["5.1"])
    project.hal(HAL["1.5.8"] | {"Inc/stm32f3xx_ll_gpio.h": "/* inline functions */\n"})
    project.write("Src", {"main.c": "\n"})
    _, components = linked(gnu_map("build/main.o"))
    assert components["cmsis-core"].linkage is Linkage.UNKNOWN
    assert components["hal-f3"].linkage is Linkage.UNKNOWN


@pytest.mark.parametrize(
    "name",
    [
        "/tmp/ccA1b2.ltrans0.ltrans.o",
        "lto-llvm-c8b2bf.o",
        "CMakeFiles/demo.dir/Unity/unity_0_c.c.obj",
    ],
)
def test_merged_objects_leave_it_open(project, linked, name):
    project.hal(HAL["1.5.8"])
    project.freertos(RTOS["10.0.1"])
    make = arm_map if "llvm" in name else gnu_map
    result, components = linked(make(name, "stm32f3xx_hal.o"))
    assert {c.linkage for c in components.values()} == {Linkage.UNKNOWN}
    assert "link-time optimization" in result.warnings[-1]


def test_map_of_another_project_is_noticed(project, linked):
    project.hal(HAL["1.5.8"])
    result, components = linked(gnu_map("build/other.o"))
    assert components["hal-f3"].linkage is Linkage.UNKNOWN
    assert "names no file of this project" in result.warnings[-1]


def test_map_of_another_state_is_noticed(project, linked):
    project.hal(HAL["1.5.8"])
    objects = ("stm32f3xx_hal.o", "stm32f3xx_hal_can.o", "stm32f3xx_hal_msp.o")
    _, components = linked(gnu_map(*(f"build/{name}" for name in objects)))
    assert "also lists stm32f3xx_hal_can, which" in components["hal-f3"].warnings[-1]


def test_sbom_and_cli(project, linked, capsys):
    project.ioc(ips=("USB_DEVICE",))
    project.hal(HAL["1.5.8"])
    project.usb(USB["2.5.3"])
    project.write("Drivers/CMSIS/Include", CORE["5.1"])
    result, _ = linked(gnu_map("build/stm32f3xx_hal.o"))
    text = json.dumps(build_sbom(result, project.table))
    assert JsonStrictValidator(SchemaVersion.V1_6).validate_str(text) is None
    components = {c["bom-ref"]: c for c in json.loads(text)["components"]}
    assert components["hal-f3"]["scope"] == "required"
    assert components["usb-device"]["scope"] == "excluded"
    assert "scope" not in components["cmsis-core"]

    assert main([str(project.root), "--map", str(project.root / "build/demo.map")]) == 0
    captured = capsys.readouterr()
    assert "FIRMWARE" in captured.err
    assert '"firmbom:map-file"' in captured.out
    assert main([str(project.root)]) == 0
    captured = capsys.readouterr()
    assert "FIRMWARE" not in captured.err
    assert '"scope"' not in captured.out


@pytest.mark.parametrize("text", ["", "SEGGER Linker 2.32b\n", gnu_map()])
def test_unreadable_map(project, capsys, text):
    project.hal(HAL["1.5.8"])
    project.write("", {"demo.map": text})
    with pytest.raises(MapError):
        read_map(project.root / "demo.map")
    assert main([str(project.root), "--map", str(project.root / "demo.map")]) == 2
    assert "demo.map" in capsys.readouterr().err
