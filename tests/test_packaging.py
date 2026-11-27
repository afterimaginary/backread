"""The tool stays dependency-free, the experiment importable, and the sdist small."""

import importlib
import pkgutil
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path

from hatchling.builders.sdist import SdistBuilder
from hatchling.builders.wheel import WheelBuilder

import backread
import backread_exp

PYPROJECT = Path(__file__).parents[1] / "pyproject.toml"
# The licence files both distributions must carry: MIT, the NOTICE, and the Apache 2.0 text the
# NOTICE points at for CompactBench's text.
LICENCE_FILES = {"LICENSE", "NOTICE", "LICENSES/Apache-2.0.txt"}

# Runs in a fresh interpreter, because this test process has already imported pytest and its
# dependencies. Prints every module that importing backread loaded from outside the standard
# library: anything with a file outside the directory `os` came from, or inside a site-packages
# directory. Builtin and frozen modules have no file and count as standard library.
OUTSIDE_STDLIB_LOADED_BY_BACKREAD = """
import os, pkgutil, sys
stdlib = os.path.dirname(os.__file__) + os.sep
before = set(sys.modules)
import backread
for info in pkgutil.walk_packages(backread.__path__, "backread."):
    __import__(info.name)
for name in sorted(set(sys.modules) - before):
    path = getattr(sys.modules[name], "__file__", None)
    third_party = path and (not path.startswith(stdlib) or "site-packages" in path)
    if third_party and name.split(".")[0] != "backread":
        print(name)
"""


def test_backread_loads_no_third_party_module() -> None:
    result = subprocess.run(
        [sys.executable, "-c", OUTSIDE_STDLIB_LOADED_BY_BACKREAD],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout == "", f"backread imported third-party modules:\n{result.stdout}"


def test_backread_declares_no_dependencies() -> None:
    project = tomllib.loads(PYPROJECT.read_text())["project"]
    assert project["dependencies"] == []
    assert "optional-dependencies" not in project


def test_experiment_modules_import() -> None:
    names = [info.name for info in pkgutil.walk_packages(backread_exp.__path__, "backread_exp.")]
    assert names
    for name in names:
        importlib.import_module(name)


def test_tool_modules_exist() -> None:
    names = {info.name for info in pkgutil.walk_packages(backread.__path__, "backread.")}
    assert {"backread.search", "backread.cli", "backread.transcript", "backread.store"} <= names


# What the source distribution may hold: the files hatchling always adds, the licence files, the
# tool's source and the tests. Anything else, results/ and data/ above all, is a packaging bug.
SDIST_TOP_LEVEL_FILES = {
    ".gitignore",
    "LICENSE",
    "NOTICE",
    "PKG-INFO",
    "README.md",
    "pyproject.toml",
}
SDIST_DIRECTORIES = ("LICENSES/", "src/backread/", "tests/")
# It was about 160 KB when this test was written, against 33 MB before the include list.
SDIST_MAX_BYTES = 1_000_000


def test_sdist_holds_only_the_tool_its_tests_and_licences(tmp_path: Path) -> None:
    root = PYPROJECT.parent
    [built] = SdistBuilder(str(root)).build(directory=str(tmp_path), versions=["standard"])
    sdist = Path(built)
    assert sdist.stat().st_size < SDIST_MAX_BYTES, f"sdist is {sdist.stat().st_size:,} bytes"

    with tarfile.open(sdist) as archive:
        prefix = f"{sdist.name.removesuffix('.tar.gz')}/"
        names = {
            member.name.removeprefix(prefix) for member in archive.getmembers() if member.isfile()
        }
    unexpected = {
        name
        for name in names
        if name not in SDIST_TOP_LEVEL_FILES and not name.startswith(SDIST_DIRECTORIES)
    }
    assert not unexpected, f"unexpected files in the sdist: {sorted(unexpected)}"

    tool_source = {
        path.relative_to(root).as_posix() for path in (root / "src" / "backread").rglob("*.py")
    }
    assert tool_source <= names, f"missing from the sdist: {sorted(tool_source - names)}"
    assert {"pyproject.toml", "README.md"} | LICENCE_FILES <= names


def test_wheel_carries_the_licence_files(tmp_path: Path) -> None:
    [built] = WheelBuilder(str(PYPROJECT.parent)).build(
        directory=str(tmp_path), versions=["standard"]
    )
    with zipfile.ZipFile(built) as wheel:
        [dist_info] = {name.split("/")[0] for name in wheel.namelist() if ".dist-info/" in name}
        prefix = f"{dist_info}/licenses/"
        licences = {
            name.removeprefix(prefix) for name in wheel.namelist() if name.startswith(prefix)
        }
        metadata = wheel.read(f"{dist_info}/METADATA").decode()
    assert licences == LICENCE_FILES
    for name in LICENCE_FILES:
        assert f"License-File: {name}" in metadata
