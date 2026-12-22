"""Checks on the bundled table, against facts verified by hand."""

import pytest

from firmbom.reference import ReferenceTable, blob_ids


@pytest.fixture(scope="module")
def bundled() -> ReferenceTable:
    return ReferenceTable.load()


def test_f3_package_contents(bundled):
    versions = {c: r.version for c, r in bundled.packaged("F3", "1.11.6").items()}
    assert versions == {
        "hal-f3": "1.5.8",
        "cmsis-device-f3": "2.3.8",
        "cmsis-core": "5.1",
        "usb-device": "2.5.3",
        "freertos": "10.0.1",
    }


def test_unknown_package(bundled):
    assert bundled.packaged("F3", "9.9.9") is None
    assert not bundled.has_package_family("F4")


def test_release_with_a_wrong_number_in_its_source(bundled):
    release = next(r for r in bundled.references("hal-f3") if r.ref == "v1.5.4")
    assert (release.version, release.stated) == ("1.5.4", "1.5.3")
    assert bundled.also_declared_by("STMicroelectronics/stm32u0xx-hal-driver", "1.0.0") == [
        "v1.3.0"
    ]


def test_release_tags(bundled):
    assert bundled.release_tag("STMicroelectronics/stm32f4xx-hal-driver", "1.8.3") == "v1.8.3"
    assert bundled.release_tag("STMicroelectronics/stm32f4xx-hal-driver", "99.0.0") is None


def test_blob_id_is_gits():
    # `printf 'hello\n' | git hash-object --stdin`
    assert "ce013625030ba8dba906f756967f9e9ca394464a" in blob_ids(b"hello\r\n")
