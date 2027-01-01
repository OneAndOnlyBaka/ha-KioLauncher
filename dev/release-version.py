# SPDX-License-Identifier: GPL-3.0-or-later
"""Say which version a release gets, or refuse it.

The manifest names it, because Home Assistant reads it there: on `main` the release is called like that, and a build to
try out, a tag such as v1.1.0-feature.1, belongs to the version the manifest is on the way to.

    release-version.py branch|tag <name of the branch or tag> <all tags, one per line, on the standard input>
"""

import json
import re
import sys
from pathlib import Path

MANIFEST = Path(__file__).parent.parent / "custom_components/kiolauncher/manifest.json"


def version(kind: str, name: str, tags: list[str], planned: str) -> tuple[str, str]:
    """Return the version and the release before it, which is empty for the first one."""
    if not re.fullmatch(r"\d+\.\d+\.\d+", planned):
        raise SystemExit(f"manifest.json: '{planned}' is no version like 1.2.3")
    released = sorted(tuple(int(part) for part in tag[1:].split(".")) for tag in tags if re.fullmatch(r"v\d+\.\d+\.\d+", tag))
    last = released[-1] if released else None
    if last and tuple(int(part) for part in planned.split(".")) <= last:
        raise SystemExit(f"manifest.json still says {planned}, and {'.'.join(map(str, last))} is released already: raise it")
    if kind == "tag":
        if not re.fullmatch(rf"v{re.escape(planned)}-(feature|bug)\.[1-9]\d*", name):
            raise SystemExit(f"'{name}' is no build to try out of {planned}, such as v{planned}-feature.1")
        made = name[1:]
    elif name == "main":
        made = planned
    else:
        raise SystemExit(f"Nothing is released from '{name}'")
    return made, ".".join(map(str, last)) if last else ""


if __name__ == "__main__":
    found, before = version(sys.argv[1], sys.argv[2], sys.stdin.read().split(), json.loads(MANIFEST.read_text())["version"])
    print(f"name={found}\nbefore={before}")
