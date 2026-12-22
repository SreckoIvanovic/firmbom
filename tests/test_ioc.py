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
