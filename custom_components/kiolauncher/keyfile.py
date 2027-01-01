# SPDX-License-Identifier: GPL-3.0-or-later
"""The file `custom_templates/kiolauncher.jinja`.

The entities the tablets announce over MQTT sign with it, and so do people's own automations. This integration keeps the
lines of its tablets up to date and leaves everything else in the file alone.
"""

from __future__ import annotations

import re
from pathlib import Path

NAME = "kiolauncher.jinja"
COPY = "kiolauncher.jinja.before-integration"
_LINE = re.compile(r"^[ \t]*'([^'\\\n]+)'[ \t]*:[ \t]*'([0-9a-f]{64})'[ \t]*,?[ \t]*$", re.MULTILINE)
_BEGIN = re.compile(r"^\{%-? set keys = \{[ \t]*$", re.MULTILINE)
_BASE = re.compile(r"[A-Za-z0-9_/-]{1,80}")


def is_base(topic: str) -> bool:
    """Return whether this can stand in the file."""
    return _BASE.fullmatch(topic) is not None


class UnknownFile(Exception):
    """There is a file, but not one the launcher or this integration made."""


def keys(text: str) -> dict[str, str]:
    """Return the keys in the file by the beginning of the tablets' topics."""
    return {found[1]: found[2] for found in _LINE.finditer(text)}


def with_key(text: str, base: str, key: str) -> str:
    """Return the file with this line, in place of the one there was."""
    if not is_base(base):
        raise ValueError(base)
    if keys(text).get(base) == key:
        return text
    text = without_key(text, base)
    if (begin := _BEGIN.search(text)) is None:
        raise UnknownFile
    return f"{text[: begin.end()]}\n  '{base}': '{key}',{text[begin.end() :]}"


def without_key(text: str, base: str) -> str:
    """Return the file without the line of this tablet."""
    return re.sub(_LINE.pattern + r"\n?", lambda found: "" if found[1] == base else found[0], text, flags=re.MULTILINE)


def _template() -> str:
    return (Path(__file__).parent / NAME).read_text().replace("@LINE@\n", "")


def update(config: Path, wanted: dict[str, str], gone: set[str]) -> bool:
    """Bring the file in line with the tablets; returns whether it was changed. Not for the event loop."""
    path = config / "custom_templates" / NAME
    # The key of a tablet that is gone is not to live on in the copy.
    if gone and (copy := path.with_name(COPY)).exists():
        old = text = copy.read_text()
        for base in gone:
            text = without_key(text, base)
        if text != old:
            _write(copy, text)
    before = path.read_text() if path.exists() else None
    if before is None and not wanted:
        return False
    text = _template() if before is None else before
    for base in gone:
        text = without_key(text, base)
    for base, key in wanted.items():
        text = with_key(text, base, key)
    if text == before:
        return False
    path.parent.mkdir(exist_ok=True)
    if before is not None and not (copy := path.with_name(COPY)).exists():
        _write(copy, before)
    _write(path, text)
    return True


def _write(path: Path, text: str) -> None:
    # In one step, so that a power cut does not leave half a file, and for nobody else to read.
    fresh = path.with_name(path.name + ".new")
    fresh.touch(mode=0o600)
    fresh.write_text(text)
    fresh.replace(path)
