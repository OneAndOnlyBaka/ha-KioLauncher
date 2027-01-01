# SPDX-License-Identifier: GPL-3.0-or-later
"""Pack the integration as the Marketplace fetches it: what is in its folder, with the version of the release.

    package.py <version> <file.zip>
"""

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
FOLDER = ROOT / "custom_components/kiolauncher"


def package(version: str, target: Path) -> None:
    """Write the archive. The same files always make the same one."""
    files = {path.relative_to(FOLDER).as_posix(): path.read_bytes() for path in FOLDER.rglob("*") if path.is_file()}
    files = {name: content for name, content in files.items() if "__pycache__" not in name}
    manifest = json.loads(files["manifest.json"]) | {"version": version}
    files["manifest.json"] = (json.dumps(manifest, indent=2) + "\n").encode()
    files["LICENSE"] = (ROOT / "LICENSE").read_bytes()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(files):
            entry = zipfile.ZipInfo(name)
            entry.external_attr = 0o644 << 16
            archive.writestr(entry, files[name], zipfile.ZIP_DEFLATED)


if __name__ == "__main__":
    package(sys.argv[1], Path(sys.argv[2]))
