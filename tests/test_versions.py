import pytest

from firmbom import versions


def st_macros(prefix: str, *parts: str) -> str:
    names = ("MAIN", "SUB1", "SUB2", "RC")
    return "".join(f"#define {prefix}_{n}   ({v}) /*!< part */\n" for n, v in zip(names, parts))


@pytest.mark.parametrize(
    "prefix",
    ["__STM32F3xx_HAL_VERSION", "STM32L4XX_HAL_VERSION", "STM32H7RSXX_HAL_VERSION"],
)
def test_hal_spellings(prefix):
    assert versions.hal_version(st_macros(prefix, "0x01U", "0x0DU", "0x05U", "0x00U")) == "1.13.5"


@pytest.mark.parametrize(
    "prefix",
    ["__STM32F3_CMSIS_VERSION", "__STM32F0_DEVICE_VERSION", "__STM32H7xx_CMSIS_DEVICE_VERSION"],
)
def test_cmsis_device_spellings(prefix):
    assert versions.cmsis_device_version(st_macros(prefix, "0x02", "0x03", "0x08")) == "2.3.8"


def test_release_candidate_is_not_hidden():
    text = st_macros("__STM32F3xx_HAL_VERSION", "0x01U", "0x05U", "0x08U", "0x02U")
    assert versions.hal_version(text) == "1.5.8-rc2"


def test_incomplete_macros_give_no_version():
    assert versions.hal_version("#define __STM32F3xx_HAL_VERSION_MAIN (0x01U)\n") is None


def test_hal_and_device_macros_are_not_confused():
    text = st_macros("__STM32F3_CMSIS_VERSION", "0x02", "0x03", "0x08")
    assert versions.hal_version(text) is None


def test_cmsis_core_5():
    text = "#define __CM_CMSIS_VERSION_MAIN  ( 5U)\n#define __CM_CMSIS_VERSION_SUB   ( 1U)\n"
    assert versions.cmsis_core_version(text) == "5.1"


def test_cmsis_core_4_is_hexadecimal():
    text = "#define __CM4_CMSIS_VERSION_MAIN  (0x04U)\n#define __CM4_CMSIS_VERSION_SUB (0x1EU)\n"
    assert versions.cmsis_core_version(text) == "4.30"


def test_cmsis_core_alias_is_not_a_number():
    text = "#define __CM4_CMSIS_VERSION_MAIN (__CM_CMSIS_VERSION_MAIN)\n"
    assert versions.cmsis_core_version(text) is None


def test_freertos():
    text = '#define tskKERNEL_VERSION_NUMBER "V10.4.6+"'
    assert versions.declared("freertos", text) == "10.4.6"
    assert versions.declared("freertos", "nothing here") is None


def test_stale_macro_is_the_lower_number():
    text = '/*\n * FreeRTOS Kernel V10.2.1\n */\n#define tskKERNEL_VERSION_NUMBER "V10.2.0"\n'
    assert versions.statements("freertos", text) == [
        ("10.2.1", "file header"),
        ("10.2.0", "version macro"),
    ]


def test_stale_header_is_the_lower_number():
    # As in the real stm32f7xx.h of CMSIS Device F7 1.0.3.
    text = "/** @version V1.0.2 */\n" + st_macros("__STM32F7_CMSIS_VERSION", "0x01", "0x00", "0x03")
    assert versions.statements("cmsis-device", text) == [
        ("1.0.3", "version macro"),
        ("1.0.2", "file header"),
    ]


def test_same_number_twice_is_one_statement():
    text = "/** @version V2.3.8 */\n" + st_macros("__STM32F3_CMSIS_VERSION", "0x02", "0x03", "0x08")
    assert versions.statements("cmsis-device", text) == [("2.3.8", "version macro")]


def test_core_header_version_is_not_the_cmsis_version():
    text = "/* @version V5.0.8 */\n#define __CM_CMSIS_VERSION_MAIN (5U)\n"
    assert versions.declared("cmsis-core", text) is None


def test_usb_device_header():
    text = "/**\n  * @file    usbd_core.c\n  * @version V2.4.2\n  * @date    11-December-2015\n"
    assert versions.declared("usb-device", text) == "2.4.2"
    assert versions.declared("usb-device", "/* no version, as in 2.5 and later */") is None


def test_release_notes_ignore_other_numbers():
    html = (
        "<p>Built with EWARM V8.20.2</p><h2>v1.6.0 / 05-June-2020</h2><h2>V1.4.0 / 12-May-2019</h2>"
    )
    assert versions.release_notes_version(html) == "1.6.0"


def test_release_notes_newest_first():
    html = "<h1>Release Notes</h1><label>V2.11.6 / <b>x</b></label><label>V2.11.5</label>"
    assert versions.release_notes_version(html) == "2.11.6"


def core_macros(prefix: str, main: str, sub: str) -> str:
    return f"#define {prefix}_CMSIS_VERSION_MAIN  ({main})\n#define {prefix}_CMSIS_VERSION_SUB   ({sub})\n"


@pytest.mark.parametrize(
    ("header", "main", "sub", "expected"),
    [
        ("V3.20", "0x03", "0x20", ["3.20"]),
        ("V4.00", "0x04", "0x00", ["4.00"]),
        ("V4.30", "0x04U", "0x1EU", ["4.30"]),
        # The macro was not updated in this release.
        ("V4.10", "0x04", "0x00", ["4.10", "4.00"]),
    ],
)
def test_numbers_in_old_cmsis_core_headers(header, main, sub, expected):
    text = f"/* @version  {header} */\n" + core_macros("__CM4", main, sub)
    assert [v for v, _ in versions.statements("cmsis-core", text)] == expected
