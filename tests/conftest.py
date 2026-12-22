"""A miniature CubeMX project and a matching reference table.

All file contents are made up for the tests; nothing is taken from ST.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from firmbom.reference import ReferenceTable
from firmbom.scan import Component, scan

ST = "STMicroelectronics"
HAL_REPO = f"{ST}/stm32f3xx-hal-driver"
USB_REPO = f"{ST}/stm32-mw-usb-device"
RTOS_REPO = f"{ST}/stm32-mw-freertos"


def hal_files(declared: str, uart: str) -> dict[str, str]:
    main, sub1, sub2 = declared.split(".")
    return {
        "Src/stm32f3xx_hal.c": f"#define __STM32F3xx_HAL_VERSION_MAIN (0x0{main}U)\n"
        f"#define __STM32F3xx_HAL_VERSION_SUB1 (0x0{sub1}U)\n"
        f"#define __STM32F3xx_HAL_VERSION_SUB2 (0x0{sub2}U)\n",
        "Src/stm32f3xx_hal_uart.c": f"/* uart {uart} */\nint uart;\n",
        "Inc/stm32f3xx_hal_uart.h": "/* never changes */\n",
        "Inc/stm32f3xx_hal_def.h": "/* stands in for a file by STMicroelectronics */\n",
    }


def rtos_files(version: str) -> dict[str, str]:
    return {
        "Source/include/task.h": f'#define tskKERNEL_VERSION_NUMBER "V{version}"\n',
        "Source/tasks.c": f"/* tasks {version} */\n",
    }


HAL = {
    "1.5.7": hal_files("1.5.7", "old"),
    "1.5.8": hal_files("1.5.8", "new"),
    # Like the real v1.5.4: released without bumping the number in the source.
    "1.5.9": hal_files("1.5.8", "newest"),
}
USB_HEADER = {"Core/Inc/usbd_core.h": "/* mentions USBD_HandleTypeDef */\n"}
USB = {
    "2.5.2": {"Core/usbd_core.c": "/* 2.5.2 */\n", "Class/CDC/usbd_cdc.c": "/* cdc */\n"}
    | USB_HEADER,
    "2.5.3": {"Core/usbd_core.c": "/* 2.5.3 */\n", "Class/CDC/usbd_cdc.c": "/* cdc */\n"}
    | USB_HEADER,
}
RTOS = {"10.0.1": rtos_files("10.0.1")}
CORE = {"5.1": {"core_cm4.h": "/* CMSIS core */\n"}}


def blob(text: str) -> str:
    data = text.encode()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def entry(
    repo: str, include: list[str], releases: dict[str, dict], declared: dict | None = None
) -> dict:
    declared = declared or {}
    files: dict[str, dict[str, list[int]]] = {}
    references = []
    for index, (version, contents) in enumerate(releases.items()):
        reference = {"version": version, "repo": repo, "ref": f"v{version}", "commit": "c" * 40}
        if version in declared:
            reference["declared"] = declared[version]
        references.append(reference)
        for path, text in contents.items():
            files.setdefault(path, {}).setdefault(blob(text), []).append(index)
    return {"include": include, "exclude": [], "references": references, "files": files}


@pytest.fixture
def table() -> ReferenceTable:
    return ReferenceTable(
        {
            "components": {
                "hal-f3": entry(HAL_REPO, ["Inc/", "Src/"], HAL, {"1.5.9": "1.5.8"}),
                "usb-device": entry(USB_REPO, ["Core/", "Class/"], USB),
                "freertos": entry(RTOS_REPO, ["Source/"], RTOS),
                "cmsis-core": entry("ARM-software/CMSIS_5", [""], CORE) | {"exclude": ["arm_"]},
            },
            "packages": {
                "F3": {"1.11.6": {"components": {"hal-f3": 1, "usb-device": 1, "freertos": 0}}}
            },
            "families": {
                "f3": {"hal": HAL_REPO, "cmsis-device": f"{ST}/cmsis-device-f3"},
                "f4": {"hal": f"{ST}/stm32f4xx-hal-driver"},
            },
            "tags": {
                HAL_REPO: ["v1.5.7", "v1.5.8", "v1.5.9"],
                f"{ST}/stm32f4xx-hal-driver": ["v1.8.3"],
                "FreeRTOS/FreeRTOS-Kernel": ["V10.0.1"],
            },
            "misdeclared": {HAL_REPO: {"v1.5.9": "1.5.8"}},
        }
    )


class ProjectBuilder:
    def __init__(self, root: Path, table: ReferenceTable):
        self.root, self.table = root, table

    def ioc(
        self,
        package: str = "STM32Cube FW_F3 V1.11.6",
        family="STM32F3",
        ips=(),
        library_copy="1",
        folder="",
    ) -> None:
        lines = [
            "#MicroXplorer Configuration settings - do not modify",
            f"Mcu.Family={family}",
            *(f"Mcu.IP{i}={ip}" for i, ip in enumerate(ips)),
            f"ProjectManager.FirmwarePackage={package}",
            "ProjectManager.ProjectName=demo",
            f"ProjectManager.LibraryCopy={library_copy}",
        ]
        self.write(folder, {"demo.ioc": "\n".join(lines) + "\n"})

    def write(self, folder: str, files: dict[str, str], newline: str = "\n") -> None:
        for name, text in files.items():
            path = self.root / folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.replace("\n", newline).encode())

    def hal(self, files: dict[str, str], newline: str = "\n") -> None:
        self.write("Drivers/STM32F3xx_HAL_Driver", files, newline)

    def usb(self, files: dict[str, str]) -> None:
        self.write("Middlewares/ST/STM32_USB_Device_Library", files)

    def freertos(self, files: dict[str, str]) -> None:
        self.write("Middlewares/Third_Party/FreeRTOS", files)

    def scan(self):
        return scan(self.root, self.table)

    def component(self, kind: str) -> Component:
        return next(c for c in self.scan().components if c.kind == kind)


@pytest.fixture
def project(tmp_path: Path, table: ReferenceTable) -> ProjectBuilder:
    return ProjectBuilder(tmp_path, table)
