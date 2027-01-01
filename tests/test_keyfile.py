# SPDX-License-Identifier: GPL-3.0-or-later
import json
from pathlib import Path

import pytest
from homeassistant.helpers.template import Template

from custom_components.kiolauncher import keyfile
from custom_components.kiolauncher.signing import Seen, mac
from custom_components.kiolauncher.tablet import now_ms

A, B = "a" * 64, "b" * 64
FOLDER = "custom_templates"


def test_a_file_is_made_with_the_first_tablet(tmp_path: Path):
    assert not keyfile.update(tmp_path, {}, set())
    assert keyfile.update(tmp_path, {"kiolauncher/abcd": A}, set())
    path = tmp_path / FOLDER / keyfile.NAME
    assert keyfile.keys(path.read_text()) == {"kiolauncher/abcd": A}
    assert "@LINE@" not in path.read_text()
    assert path.stat().st_mode & 0o077 == 0
    assert not keyfile.update(tmp_path, {"kiolauncher/abcd": A}, set())
    # Nobody else's file, so there is nothing to keep a copy of; and no key that was deleted stays in one.
    keyfile.update(tmp_path, {"kiolauncher/abcd": A, "kiolauncher/efgh": B}, set())
    keyfile.update(tmp_path, {"kiolauncher/efgh": B}, {"kiolauncher/abcd"})
    keyfile.update(tmp_path, {}, {"kiolauncher/efgh"})
    assert keyfile.keys(path.read_text()) == {}
    assert not (tmp_path / FOLDER / keyfile.COPY).exists()


def test_what_others_wrote_stays(tmp_path: Path):
    path = tmp_path / FOLDER / keyfile.NAME
    path.parent.mkdir()
    mine = keyfile.with_key(keyfile._template(), "kitchen", B) + "\n{# my own macro #}\n"
    path.write_text(mine)
    keyfile.update(tmp_path, {"kiolauncher/abcd": A}, set())
    assert keyfile.keys(path.read_text()) == {"kitchen": B, "kiolauncher/abcd": A}
    assert path.read_text().endswith("{# my own macro #}\n")
    assert (tmp_path / FOLDER / keyfile.COPY).read_text() == mine
    keyfile.update(tmp_path, {"kiolauncher/abcd": B}, set())
    assert keyfile.keys(path.read_text())["kiolauncher/abcd"] == B
    # The copy is of the file as it was before us, not of our own.
    assert (tmp_path / FOLDER / keyfile.COPY).read_text() == mine
    keyfile.update(tmp_path, {}, {"kiolauncher/abcd"})
    assert path.read_text() == mine
    # A tablet of before us that is gone is gone from the copy too.
    keyfile.update(tmp_path, {}, {"kitchen"})
    assert B not in (tmp_path / FOLDER / keyfile.COPY).read_text()


def test_a_file_of_another_kind_is_left_alone(tmp_path: Path):
    path = tmp_path / FOLDER / keyfile.NAME
    path.parent.mkdir()
    path.write_text("{# something else #}")
    with pytest.raises(keyfile.UnknownFile):
        keyfile.update(tmp_path, {"kiolauncher/abcd": A}, set())
    assert path.read_text() == "{# something else #}"


def test_no_topic_breaks_out_of_its_line():
    for bad in ("a'b", "a\nb", "a\\", "", "a b"):
        with pytest.raises(ValueError):
            keyfile.with_key(keyfile._template(), bad, A)


async def test_the_file_signs_and_checks_as_we_do(hass, tmp_path: Path):
    keyfile.update(tmp_path, {"kiolauncher/abcd": A}, set())
    await hass.services.async_call("homeassistant", "reload_custom_templates", blocking=True)
    topic = "kiolauncher/abcd/notify"

    def render(text: str, **values) -> str:
        text = "{% from 'kiolauncher.jinja' import kio_sign, kio_valid %}" + text
        return Template(text, hass).async_render(values, parse_result=False)

    made = json.loads(render("{{ kio_sign(t, p) }}", t=topic, p={"id": 'Tür "auf"'}))
    assert made["s"] == mac(A, topic, made["t"], made["p"])
    assert json.loads(made["p"]) == {"id": 'Tür "auf"'}
    text = f'{{"event_type":"action","t":{now_ms()}'
    sealed = f'{text},"s":"{mac(A, topic, now_ms_of(text), text)}"}}'
    assert Seen(A).fresh(topic, sealed, now_ms()) is not None
    assert render("{{ kio_valid(t, p) }}", t=topic, p=sealed) == "yes"
    assert render("{{ kio_valid(t, p) }}", t=topic + "x", p=sealed) == "no"


def now_ms_of(text: str) -> int:
    return int(text.rsplit(":", 1)[1])
