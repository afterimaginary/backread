"""The tool stays dependency-free and the experiment package stays importable."""

import importlib
import pkgutil
import subprocess
import sys
import tomllib
from pathlib import Path

import backread
import backread_exp

PYPROJECT = Path(__file__).parents[1] / "pyproject.toml"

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
