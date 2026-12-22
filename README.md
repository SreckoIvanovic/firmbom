# FirmBOM

[![CI](https://github.com/SreckoIvanovic/firmbom/actions/workflows/ci.yml/badge.svg)](https://github.com/SreckoIvanovic/firmbom/actions/workflows/ci.yml)

FirmBOM reads an STM32CubeMX project and writes a [CycloneDX](https://cyclonedx.org/) 1.6 SBOM of
the third-party components in it. For every version it says **where that version comes from**, and
it reports ST files that differ from the published release.

It is a command line tool for Python 3.10 or newer, has no runtime dependencies and works offline.

## Why the origin of a version matters

The number written in the source is not always there, and not always right:

- Since version 2.5 of the USB Device Library, no file that CubeMX copies into a project states its
  version.
- Of the 403 HAL and CMSIS Device releases ST has published for 25 STM32 families, 7 declare a wrong
  version in their own source. HAL F3 v1.5.4, for example, declares 1.5.3, and HAL U0 v1.3.0
  declares 1.0.0. In an eighth, CMSIS Device WB, the Git tag is wrong: it says 1.5.0, while the
  source and ST's release notes say 1.6.0.
- Some files state two different numbers. In FreeRTOS v10.2.1 as published by ST, the header comment
  says 10.2.1 and `tskKERNEL_VERSION_NUMBER` says 10.2.0.

FirmBOM therefore combines three sources and gives each version one of four statuses:

| Status | Meaning |
|---|---|
| `confirmed-by-hash` | Every compared file is identical to one published release, and to no other version. |
| `read-from-file` | The component's own source declares this version. |
| `derived-from-package` | The project does not state a version. This is the one contained in the STM32Cube package named in the `.ioc` file. |
| `unknown` | The version could not be established. It is reported, never guessed. |

When sources disagree, both versions end up in the SBOM together with a warning. If a single file
states two numbers, FirmBOM uses the higher one, because the lower one was not updated in any such
file found so far.

## Usage

```
pip install git+https://github.com/SreckoIvanovic/firmbom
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

### Libraries in other folders

CubeMX puts libraries in `Drivers` and `Middlewares`, but projects also move them, and subprojects or
an IDE can add copies. FirmBOM searches the whole project and recognizes the libraries by
characteristic files and their content, whatever the folders are called. Additional copies are listed
separately, with their location:

```
COMPONENT             VERSION  STATUS             LOCATION
STM32F3xx_HAL_Driver  1.5.8    confirmed-by-hash  Drivers/STM32F3xx_HAL_Driver
STM32F3xx_HAL_Driver  1.5.7    confirmed-by-hash  old/STM32F3xx_HAL_Driver

warning: STM32F3xx_HAL_Driver: copy outside the folders that CubeMX manages; it may not be part of the firmware
```

### Which components are in the firmware

A library in the project folder is not necessarily in the firmware. The linker's map file shows which
object files it used. Here, FreeRTOS was compiled, but nothing calls it:

```
$ firmbom project --map project/build/project.map -o sbom.json
COMPONENT             VERSION  STATUS             FIRMWARE
STM32F3xx_HAL_Driver  1.5.8    confirmed-by-hash  linked
cmsis-device-f3       2.3.8    confirmed-by-hash  linked
CMSIS-Core            5.1      confirmed-by-hash  unknown
FreeRTOS-Kernel       10.3.1   confirmed-by-hash  not-linked

warning: FreeRTOS-Kernel: project files are 10.3.1, but STM32Cube FW_F3 V1.11.6 contains 10.0.1
```

Map files from GNU ld (STM32CubeIDE, Make, CMake), Arm armlink (Keil) and IAR ilink are supported.
In the SBOM, linked components have the scope `required` and list their linked source files. Components
that are not linked stay in the SBOM with the scope `excluded`.

FirmBOM answers `unknown` when the map file does not tell: always for CMSIS-Core, which consists of
headers, after link-time optimization or a CMake unity build, and when two copies have files of the same name and the map
file gives no paths. The map file has to come from a build of the same state of the project. FirmBOM
warns if it names library files that the project does not contain, but it cannot notice every old map
file.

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

Grype ignores the scope: it also reports vulnerabilities of components marked `excluded`.

## What is covered

| Component | Read from file | Confirmed by hash | Derived from package |
|---|---|---|---|
| STM32 HAL driver | yes | yes | yes |
| CMSIS Device | yes | yes | yes |
| CMSIS-Core | yes | CMSIS 4.5, 5.x and the 6.1 in N6 packages | yes |
| USB Device Library | up to 2.4.x | v2.5.1 and later, and the 2.4.2 in old packages | yes |
| FreeRTOS kernel | yes | ST releases from 10.0.1, and the 9.0.0 in old packages | yes |

This holds for 25 families: C0, F0, F1, F2, F3, F4, F7, G0, G4, H5, H7, H7RS, L0, L1, L4, L5, N6,
U0, U3, U5, WB, WB0, WBA, WL and WL3. The table knows the 250 STM32Cube packages that ST has
published on GitHub for them. Older releases are not there, so for them a version can only be read
from the files. For F3, for example, the oldest known package is v1.10.0.

## Accuracy

FirmBOM was measured on 81 public CubeMX projects from 81 owners. They are the first suitable
results of GitHub code searches, not a random sample.

| | Correct | Wrong | Unknown |
|---|---|---|---|
| First version, control sample of 20 projects | 67 of 70 | 1 | 2 |
| Support for all families, new sample of 31 projects | 98 of 98 | 0 | 0 |
| Current version, all 81 projects | 277 of 277 | 0 | 0 |

Each new sample was chosen before FirmBOM was run on it. The last row includes projects whose
problems have since been fixed, so it shows that known problems are solved, not what to expect from
an unknown project.

A separate script established the correct versions by comparing the files with every release in ST's
repositories. For 24 components whose files match no release, the version in the file headers was
used. Thirteen more could not be settled and are not counted. In two cases FirmBOM and the script
disagreed and ST's release notes showed that the script was wrong. Those are counted as correct; one
of them is in the new sample.

In 249 of the 277 components the version was confirmed by hash, and all 249 were correct. The script
also compares file contents, so this mostly shows that two separate implementations agree.

Given only the `.ioc` files, 231 of 234 derived versions were correct where the package is known. The
other three are in two projects whose files do not come from the package they name.

Those projects all have the usual folders. Finding libraries elsewhere was measured on 40 further
projects that keep the HAL in another place, many of them not made with CubeMX:

| | Correct | Wrong | Unknown |
|---|---|---|---|
| First sample of 20, first run | 63 of 70 | 3 | 4 |
| Second sample of 20, first run | 74 of 77 | 3 | 0 |
| Current version, both samples | 147 of 147 | 0 | 0 |

The three wrong versions in the second sample were all CMSIS-Core: two were 4.0 instead of 4.00, and
one was read from the wrong header. Another 47 copies in these projects could not be settled by the
script, mostly because they are old, mixed or incomplete. They are not counted.

Reading map files was checked on 39 builds from 37 projects whose repositories contain both the map
file and the linked program. The debug data and symbols of the program show independently which code
is in it:

| | Components | Result |
|---|---|---|
| In use, and FirmBOM says `linked` | 103 | correct |
| Not in use, and FirmBOM says `not-linked` | 1 | correct |
| FirmBOM says `unknown` because of link-time optimization | 3 | left open |

CMSIS-Core is not counted. Unused libraries are rare in these projects, but unused files are not: of
the HAL, USB and FreeRTOS source files in them, 1064 are missing from the map files, and none of
those is in a program. 24 of the 39 builds were chosen before the code was run on them.

## Limitations

- A library is recognized by its main header. A few ST files copied into user code without it are not
  reported.
- Outside the usual folders, files are matched by name, so a file added to a library is not noticed
  there.
- A file "in no known release" is not proof of an edit. ST may have shipped it in a package that is
  not on GitHub.
- Only the five components above are looked for. BSP, FatFs, LwIP, Mbed TLS, USB Host and
  X-CUBE packs are not, and the SBOM marks itself as incomplete.
- Without a map file, components are listed because they are in the project, not because they are
  linked into the firmware. Map files from the SEGGER and LLVM linkers are not supported.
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
was also run on the 81 projects above; the other two were only read about.

- [fwsbom](https://github.com/chen-embedded/fwsbom) reads versions from files, handles linker
  `.map` files and looks up vulnerabilities in the NVD. FirmBOM does not do the last.
- [fwsbom-stm32](https://github.com/Xperience94/fwsbom-stm32) is a fork of it that adds CMSIS
  Device, BSP and `.d` files.
- [gangmu](https://github.com/GANGMU-SBOM/gangmu) covers embedded projects in general and
  recognizes code by function fingerprints.

For HAL, CMSIS-Core, FreeRTOS and the USB Device Library in those projects, fwsbom 0.4.0 gave the
correct version for 143 of 200 components and FirmBOM for all 200. Most of the difference is the USB
library, CMSIS 4 and the HAL of several families, for which fwsbom reports nothing. This compares
only components FirmBOM was built for. fwsbom also recognizes many libraries that FirmBOM ignores.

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
git clone https://github.com/SreckoIvanovic/firmbom
cd firmbom
pip install -e ".[dev]"
pytest
ruff check .
```

The tests validate the output against the official CycloneDX 1.6 schema.

## License

[MIT](LICENSE)
