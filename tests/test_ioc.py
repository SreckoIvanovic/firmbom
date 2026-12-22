import pytest

from firmbom.ioc import parse_properties, read_ioc


def test_escapes_and_comments():
    text = "#comment\nPCC.Display=Plot\\: All Steps\nA\\=B=c\\ d\nName=\\u017Euti\nempty=\nnoise\n"
    assert parse_properties(text) == {
        "PCC.Display": "Plot: All Steps",
        "A=B": "c d",
        "Name": "žuti",
        "empty": "",
    }


def test_project_facts(project):
    project.ioc(ips=("NVIC", "USB_DEVICE", "FREERTOS_M4"))
    ioc = read_ioc(project.root / "demo.ioc")
    assert (ioc.family, ioc.package_family, ioc.package_version) == ("F3", "F3", "1.11.6")
    assert ioc.project_name == "demo"
    assert ioc.uses("USB_DEVICE") and ioc.uses("FREERTOS")
    assert not ioc.uses("USB")


def test_missing_fields(tmp_path):
    path = tmp_path / "bare.ioc"
    path.write_text("File.Version=6\n")
    ioc = read_ioc(path)
    assert ioc.project_name == "bare"
    assert ioc.family is None and ioc.package is None and ioc.ips == ()


@pytest.mark.parametrize(
    "folder, custom",
    [
        ("", False),
        ("/home/me/STM32Cube/Repository/STM32Cube_FW_F3_V1.11.6", False),
        (r"C\:\\Users\\me\\STM32Cube_FW_F3_V1.11.6", False),
        ("/home/me/STM32Cube_FW_F3_V1.11.5", True),
        ("/home/me/our-fork", True),
    ],
)
def test_custom_package_folder(project, folder, custom):
    project.ioc()
    path = project.root / "demo.ioc"
    with path.open("a", encoding="utf-8") as file:
        file.write(f"ProjectManager.CustomerFirmwarePackage={folder}\n")
    assert read_ioc(path).custom_package is custom
