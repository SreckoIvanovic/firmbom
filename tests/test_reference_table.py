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
    assert not bundled.has_package_family("MP1")


def test_every_family_has_hal_device_and_packages(bundled):
    families = bundled._data["families"]
    assert len(families) == 25
    for family in families:
        assert bundled.references(f"hal-{family}")
        assert bundled.references(f"cmsis-device-{family}")
        for version in bundled._data["packages"][family.upper()]:
            contents = bundled.packaged(family.upper(), version)
            assert {f"hal-{family}", f"cmsis-device-{family}", "cmsis-core"} <= contents.keys()


def test_f4_package_contents(bundled):
    # As in the release notes of STM32CubeF4 v1.28.0.
    versions = {c: r.version for c, r in bundled.packaged("F4", "1.28.0").items()}
    assert (versions["hal-f4"], versions["cmsis-device-f4"]) == ("1.8.2", "2.6.9")


def test_release_with_a_wrong_tag(bundled):
    # ST's release notes and source both say 1.6.0; there never was a 1.5.0.
    release = next(r for r in bundled.references("cmsis-device-wb") if r.ref == "v1.5.0")
    assert (release.version, release.stated) == ("1.6.0", "1.6.0")
    assert not bundled.also_declared_by(release.repo, "1.6.0")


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
