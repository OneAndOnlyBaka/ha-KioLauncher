# SPDX-License-Identifier: GPL-3.0-or-later
"""What makes a release: its version, its text and the file the Marketplace fetches."""

import importlib.util
import json
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


def script(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), ROOT / f"dev/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("kind", "name", "tags", "planned", "made"),
    [
        ("branch", "main", [], "1.0.0", ("1.0.0", "")),
        ("branch", "main", ["v1.9.0", "v1.10.0", "v1.11.0-feature.1", "other"], "1.11.0", ("1.11.0", "1.10.0")),
        ("tag", "v1.1.0-feature.2", ["v1.0.0", "v1.1.0-feature.1"], "1.1.0", ("1.1.0-feature.2", "1.0.0")),
        ("branch", "main", ["v1.0.0"], "1.0.0", None),
        ("branch", "develop", [], "1.0.0", None),
        ("tag", "v1.0.0", [], "1.0.0", None),
        ("tag", "v1.2.0-feature.1", ["v1.0.0"], "1.1.0", None),
        ("branch", "main", [], "1.0", None),
    ],
)
def test_version(kind, name, tags, planned, made):
    if made:
        assert script("release-version").version(kind, name, tags, planned) == made
    else:
        with pytest.raises(SystemExit):
            script("release-version").version(kind, name, tags, planned)


def test_package(tmp_path):
    file = tmp_path / "kiolauncher.zip"
    script("package").package("1.0.0-feature.1", file)
    with zipfile.ZipFile(file) as archive:
        names = archive.namelist()
        assert json.loads(archive.read("manifest.json"))["version"] == "1.0.0-feature.1"
    assert {"__init__.py", "translations/en.json", "brand/icon.png", "words.json", "LICENSE"} <= set(names)
    assert not [name for name in names if "__pycache__" in name]


def test_there_is_a_text_for_the_next_release():
    version = json.loads((ROOT / "custom_components/kiolauncher/manifest.json").read_text())["version"]
    made = subprocess.run([ROOT / "dev/release-notes.sh", version, "0.9.0"], capture_output=True, text=True, check=True).stdout
    assert "### New" in made
    assert f"compare/v0.9.0...v{version}" in made
    assert subprocess.run([ROOT / "dev/release-notes.sh", "99.0.0"], capture_output=True, check=False).returncode == 1
