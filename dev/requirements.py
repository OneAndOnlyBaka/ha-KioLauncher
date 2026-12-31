# SPDX-License-Identifier: GPL-3.0-or-later
"""Prints what the tests need besides Home Assistant: the requirements of the integrations this one uses."""

import json
from pathlib import Path

import homeassistant

USED = ["mqtt", "zeroconf", "conversation", "assist_pipeline", "media_source", "http", "lovelace",
        "tts", "stt", "frontend", "repairs"]
components = Path(homeassistant.__file__).parent / "components"
found: set[str] = set()
seen: set[str] = set()


def collect(domain: str) -> None:
    if domain in seen or not (manifest := components / domain / "manifest.json").exists():
        return
    seen.add(domain)
    data = json.loads(manifest.read_text())
    found.update(data.get("requirements", []))
    for other in (*data.get("dependencies", []), *data.get("after_dependencies", [])):
        if other in USED or other in data.get("dependencies", []):
            collect(other)


for name in USED:
    collect(name)
print("\n".join(sorted(found)))
