"""Writes the details Windows shows under Properties > Details for the .exe.

Usage: python version_info.py BUILD_NUMBER OUTPUT_FILE
"""
import sys

PUBLISHER = "CProductions"
PRODUCT = "Dawn Launcher"


def version_info(build: int) -> str:
    numbers = (1, 0, build, 0)
    version = ".".join(map(str, numbers))
    strings = {
        "CompanyName": PUBLISHER,
        "FileDescription": PRODUCT,
        "FileVersion": version,
        "InternalName": "DawnLauncher",
        "LegalCopyright": PUBLISHER,
        "OriginalFilename": "DawnLauncher.exe",
        "ProductName": PRODUCT,
        "ProductVersion": version,
    }
    rows = ", ".join(f"StringStruct({k!r}, {v!r})" for k, v in strings.items())
    return f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [{rows}])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


if __name__ == "__main__":
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        f.write(version_info(int(sys.argv[1])))
