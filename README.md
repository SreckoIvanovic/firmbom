# FirmBOM

FirmBOM reads an STM32CubeMX project and writes a [CycloneDX](https://cyclonedx.org/) 1.6 SBOM of
the third-party components in it. For every version it says **where that version comes from**, and
it reports ST files that differ from the published release.

It is a command line tool for Python 3.10 or newer, has no runtime dependencies and works offline.

## Why the origin of a version matters

The number written in the source is not always there, and not always right:

- CubeMX does not copy any file with a version number for the USB Device Library into a project.
- Of the 403 HAL and CMSIS Device releases ST has published for the 25 STM32 families checked,
  8 declare a different version in their own source than the one they were released as. HAL F3
  v1.5.4, for example, declares 1.5.3, and HAL U0 v1.3.0 declares 1.0.0.
- FreeRTOS v10.2.1 as published by ST declares 10.2.0.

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
warning: STM32F3xx_HAL_Driver: 1 of 158 files differ from ST release 1.5.8: Drivers/STM32F3xx_HAL_Driver/Src/stm32f3xx_hal_uart.c (modified)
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
| CMSIS-Core | yes | all families, CMSIS 4.5 and 5.x | F3 |
| USB Device Library | rarely possible | all families, v2.5.1 and later | F3 |
| FreeRTOS kernel | yes | all families, ST releases from 10.0.1 | F3 |

"Read from file" for 25 families was checked against ST's published releases, not against projects.
Packages STM32CubeF3 v1.10.0 to v1.12.0 are known.

## Limitations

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

This is not the first SBOM tool for STM32 projects. The notes below come from reading the code and
documentation of these tools in December 2026, not from running them.

- [fwsbom](https://github.com/chen-embedded/fwsbom) reads versions from files, handles linker
  `.map` files and looks up vulnerabilities in the NVD. FirmBOM does neither of the last two.
- [fwsbom-stm32](https://github.com/Xperience94/fwsbom-stm32) is a fork of it that adds CMSIS
  Device, BSP and `.d` files.
- [gangmu](https://github.com/GANGMU-SBOM/gangmu) covers embedded projects in general and
  recognizes code by function fingerprints.

FirmBOM covers fewer components. What it adds is deriving component versions from the ST package
named in the `.ioc` file, confirming versions against ST's published releases, naming modified ST
files, and stating the origin of each version.

## Reference table

`src/firmbom/data/st_reference.json` contains release tags, file names and Git blob ids collected
from the public repositories of ST and Arm. It contains no source code. To rebuild it:

```
python tools/build_reference_table.py
```

This needs Git and network access and takes under a minute. It also repeats the check of declared
version numbers described above.

## Development

```
pip install -e ".[dev]"
pytest
ruff check .
```

The tests validate the output against the official CycloneDX 1.6 schema.

## License

[MIT](LICENSE)
