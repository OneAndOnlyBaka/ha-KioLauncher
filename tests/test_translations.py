# SPDX-License-Identifier: GPL-3.0-or-later
"""Every language has every text, and what must not be translated is as it was."""

import json
import re
from pathlib import Path

import pytest

HERE = Path(__file__).parents[1] / "custom_components" / "kiolauncher"
LANGUAGES = ("de", "es", "fr", "it", "nl", "pl", "pt")
# Placeholders, where a link leads, and what is to be typed as it stands.
FIXED = re.compile(r"\{\{.*?\}\}|\{\w+\}|\]\([^)]*\)|`[^`]*`|\*\*|^- |^\d\. |\n\n", re.MULTILINE)


def flat(tree, path=()):
    if isinstance(tree, dict):
        return {key: text for name, part in tree.items() for key, text in flat(part, (*path, name)).items()}
    if isinstance(tree, list):
        return {key: text for number, part in enumerate(tree) for key, text in flat(part, (*path, str(number))).items()}
    return {".".join(path): tree}


def compare(original, translated):
    first, second = flat(original), flat(translated)
    assert list(second) == list(first)
    wrong = {
        key: (text, second[key]) for key, text in first.items()
        if isinstance(text, str) and (
            sorted(FIXED.findall(text)) != sorted(FIXED.findall(second[key])) or not second[key].strip() or "<" in second[key]
        )
    }
    assert not wrong


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_texts_of_home_assistant(language):
    english = json.loads((HERE / "translations" / "en.json").read_text())
    compare(english, json.loads((HERE / "translations" / f"{language}.json").read_text()))


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_words_on_the_tablets(language):
    made = json.loads((HERE / "words.json").read_text())
    for part in ("texts", "words"):
        compare(made[part]["en"], made[part][language])


def test_no_title_waits_for_a_name():
    """Home Assistant puts names and numbers into texts, but not into the title of a menu: it shows an error there."""
    made = json.loads((HERE / "translations/en.json").read_text())
    parts = [made["config"], made["options"], *made["config_subentries"].values()]
    assert not [step["title"] for part in parts for step in part["step"].values() if "{" in step.get("title", "")]
