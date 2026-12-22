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
    assert versions.freertos_version('#define tskKERNEL_VERSION_NUMBER "V10.4.6+"') == "10.4.6"
    assert versions.freertos_version("nothing here") is None


def test_freertos_banner_wins_over_a_stale_macro():
    text = '/*\n * FreeRTOS Kernel V10.2.1\n */\n#define tskKERNEL_VERSION_NUMBER "V10.2.0"\n'
    assert versions.freertos_version(text) == "10.2.1"


def test_usb_device_header():
    text = "/**\n  * @file    usbd_core.c\n  * @version V2.4.2\n  * @date    11-December-2015\n"
    assert versions.usb_device_version(text) == "2.4.2"
    assert versions.usb_device_version("/* no version line, as in 2.5 and later */") is None


def test_release_notes_ignore_other_numbers():
    html = (
        "<p>Built with EWARM V8.20.2</p><h2>v1.6.0 / 05-June-2020</h2><h2>V1.4.0 / 12-May-2019</h2>"
    )
    assert versions.release_notes_version(html) == "1.6.0"


def test_release_notes_newest_first():
    html = "<h1>Release Notes</h1><label>V2.11.6 / <b>x</b></label><label>V2.11.5</label>"
    assert versions.release_notes_version(html) == "2.11.6"
