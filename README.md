# FirmBOM

FirmBOM reads an STM32CubeMX project and writes a [CycloneDX](https://cyclonedx.org/) 1.6 SBOM of
the third-party components in it. For every version it says **where that version comes from**, and
it reports ST files that differ from the published release.

It is a command line tool for Python 3.10 or newer, has no runtime dependencies and works offline.

## Why the origin of a version matters

The number written in the source is not always there, and not always right:

- Since version 2.5 of the USB Device Library, no file that CubeMX copies into a project states its
  version.
- Of the 403 HAL and CMSIS Device releases ST has published for the 25 STM32 families checked,
  8 declare a different version in their own source than the one they were released as. HAL F3
  v1.5.4, for example, declares 1.5.3, and HAL U0 v1.3.0 declares 1.0.0.
- `tskKERNEL_VERSION_NUMBER` in FreeRTOS v10.2.1 as published by ST says 10.2.0.

FirmBOM therefore combines three sources and gives each version one of four statuses:

| Status | Meaning |
|---|---|
| `confirmed-by-hash` | Every compared file is identical to one published release, and to no other version. |
| `read-from-file` | The component's own source declares this version. |
| `derived-from-package` | The project does not state a version. This is the one contained in the STM32Cube package named in the `.ioc` file. |
| `unknown` | The version could not be established. It is reported, never guessed. |

When sources disagree, both versions end up in the SBOM together with a warning.

## Usage

```
git clone <this repository>
pip install ./firmbom
firmbom path/to/project -o sbom.json
```

The argument is a project folder or an `.ioc` file. Without `-o` the SBOM goes to standard output.
The summary goes to standard error; `-q` turns it off. The exit code is 0 on success and 2 if the
project cannot be read. Warnings do not change the exit code.

On Windows PowerShell 5.1 use `-o` rather than `>`, which would write UTF-16.

## Example

A CubeMX project for the STM32F303 with a USB virtual COM port:

```
$ firmbom vaja2 -o sbom.json
COMPONENT                 VERSION  STATUS
STM32F3xx_HAL_Driver      1.5.8    confirmed-by-hash
cmsis-device-f3           2.3.8    confirmed-by-hash
CMSIS-Core                5.1      confirmed-by-hash
STM32_USB_Device_Library  2.5.3    confirmed-by-hash
```

The same project after one line of the HAL UART driver was edited:

```
STM32F3xx_HAL_Driver      1.5.8    read-from-file
...
warning: STM32F3xx_HAL_Driver: 1 of 158 files differ from ST release 1.5.8: Drivers/STM32F3xx_HAL_Driver/Src/stm32f3xx_hal_uart.c (in no known release)
```

The USB library in the resulting SBOM (shortened):

```json
{
  "name": "STM32_USB_Device_Library",
  "version": "2.5.3",
  "purl": "pkg:github/stmicroelectronics/stm32-mw-usb-device@v2.5.3",
  "evidence": {
    "identity": [
      {
        "field": "version",
        "confidence": 1,
        "concludedValue": "2.5.3",
        "methods": [
          {
            "technique": "hash-comparison",
            "confidence": 1,
            "value": "STMicroelectronics/stm32-mw-usb-device v2.5.3: 15 of 15 files identical"
          },
          {
            "technique": "manifest-analysis",
            "confidence": 0.5,
            "value": "STM32Cube FW_F3 V1.11.6: STMicroelectronics/stm32-mw-usb-device v2.5.3"
          }
        ]
      }
    ]
  },
  "properties": [
    { "name": "firmbom:version-status", "value": "confirmed-by-hash" }
  ]
}
```

CycloneDX requires a confidence number. The values 1, 0.8 and 0.5 only rank the three methods; they
are not measured probabilities.

### Scanning the SBOM

[Grype](https://github.com/anchore/grype) reads the file directly:

```
grype sbom:sbom.json
```

Tested with Grype 0.124.0 and its database of 2026-12-22. For the SBOM of the STM32CubeF3 v1.11.6
package it reports six CVEs in FreeRTOS 10.0.1, the same six that the NVD lists for that version.
For the example project above it reports none; see the note on CPE names under
[Limitations](#limitations).

## What is covered

| Component | Read from file | Confirmed by hash | Derived from package |
|---|---|---|---|
| STM32 HAL driver | 25 families | F3 | F3 |
| CMSIS Device | 25 families | F3 | F3 |
| CMSIS-Core | yes | all families, CMSIS 4.5, 5.x and the 6.1 in N6 v1.3.0 | F3 |
| USB Device Library | up to 2.4.x | all families, v2.5.1 and later, and the 2.4.2 in F3 v1.10.0 | F3 |
| FreeRTOS kernel | yes | all families, ST releases from 10.0.1, and the 9.0.0 in F3 v1.10.0 | F3 |

"Read from file" was checked against ST's published releases for 25 families, and against real
projects for 12 of them.
Packages STM32CubeF3 v1.10.0 to v1.12.0 are known.

## Accuracy

FirmBOM was measured on 50 public CubeMX projects from 50 owners, 20 of them F3 and 30 from 11
other families. They are the first suitable results of GitHub code searches, not a random sample.

A separate script established the correct versions by comparing the files with every release in ST's
repositories. For 14 components whose files match no release, the version in the file headers was
used. Six more could not be settled and are not counted.

| | Correct | Wrong | Unknown |
|---|---|---|---|
| Control sample, 20 projects, before any fix | 67 of 70 | 1 | 2 |
| All 50 projects, current version | 177 of 179 | 2 | 0 |

The second row is optimistic, because problems found in these projects have since been fixed.

All 113 versions confirmed by hash were correct. The script also compares file contents, so this
mostly shows that two separate implementations agree. Both wrong versions were read from a file, and
only one of them came with a warning.

Given only the `.ioc` files of the F3 projects whose package is known, 64 of 66 derived versions
were correct. The other two were in a project whose files do not come from the package it names.

## Limitations

- Components are only found in the folders where CubeMX puts them. Copies elsewhere are missed.
- A file "in no known release" is not proof of an edit. ST may have shipped it in a package that is
  not on GitHub.
- Only the five components above are looked for. BSP, FatFs, LwIP, Mbed TLS, USB Host and
  X-CUBE packs are not, and the SBOM marks itself as incomplete.
- Components are listed because they are in the project, not because they are linked into the
  firmware.
- A derived version is what the package contains. If the libraries in use were replaced by hand
  and are not in the project folder, the derived version is wrong.
- CMSIS-Core is reported with its own number, such as 5.1, which is not the CMSIS release number.
  The release, such as 5.4.0, is in the purl.
- Of these components only FreeRTOS has a CPE name in the NVD, so it is the only one a CPE-based
  scanner can match. No result for the others does not mean that they have no vulnerabilities.
- ST has re-released some FreeRTOS versions with the same number. The number, and so the CPE, does
  not show which fixes are included; the purl does.
- Files are compared by Git blob id, which is SHA-1. That identifies files; it is not protection
  against someone who tampers with them on purpose.
- Licenses are not reported.

## Related tools

This is not the first SBOM tool for STM32 projects. The notes below are from December 2026. fwsbom
was also run on the 50 projects above; the other two were only read about.

- [fwsbom](https://github.com/chen-embedded/fwsbom) reads versions from files, handles linker
  `.map` files and looks up vulnerabilities in the NVD. FirmBOM does neither of the last two.
- [fwsbom-stm32](https://github.com/Xperience94/fwsbom-stm32) is a fork of it that adds CMSIS
  Device, BSP and `.d` files.
- [gangmu](https://github.com/GANGMU-SBOM/gangmu) covers embedded projects in general and
  recognizes code by function fingerprints.

For HAL, CMSIS-Core, FreeRTOS and the USB Device Library in those projects, fwsbom 0.4.0 gave the
correct version for 95 of 130 components and FirmBOM for 130 (127 before fixes). Most of the
difference is the USB library and CMSIS 4, for which fwsbom reports nothing. This compares only
components FirmBOM was built for. fwsbom also recognizes many libraries that FirmBOM ignores, and it
found copies outside the standard folders that FirmBOM missed.

FirmBOM covers fewer components. What it adds is deriving component versions from the ST package
named in the `.ioc` file, confirming versions against ST's published releases, naming files
that differ from them, and stating the origin of each version.

## Reference table

`src/firmbom/data/st_reference.json` contains release tags, file names and Git blob ids collected
from the public repositories of ST and Arm. It contains no source code. To rebuild it:

```
python tools/build_reference_table.py
```

This needs Git and network access. It also repeats the check of declared version numbers described
above.

## Development

```
pip install -e ".[dev]"
pytest
ruff check .
```

The tests validate the output against the official CycloneDX 1.6 schema.

## License

[MIT](LICENSE)
