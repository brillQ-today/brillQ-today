"""What the ten libraries have in common, checked on the packages as they are installed."""

import hashlib
import importlib
import json
import os
import re
import subprocess
import sys
from importlib.metadata import distribution
from pathlib import Path

import pytest

LIBRARIES = ("playbook", "probe", "schema", "digest", "patch", "flow", "ledger", "fuse", "signal", "culprit")
READS_A_FILE = {"playbook": ["validate"], "probe": ["lint"], "schema": ["check"], "digest": ["table"], "patch": ["check"], "flow": ["audit"],
                "ledger": ["--db"], "fuse": ["replay"], "signal": ["check"], "culprit": ["analyze"]}
each = pytest.mark.parametrize("name", LIBRARIES)

# Runs a library as its command does, but ends the program as soon as it reaches for the network.
OFFLINE = """
import runpy, sys
def guard(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto", "urllib.Request"):
        print("reached for the network:", event, args, file=sys.stderr, flush=True)
        import os
        os._exit(99)
sys.addaudithook(guard)
module = sys.argv.pop(1)
sys.argv[0] = module
runpy.run_module(module, run_name="__main__", alter_sys=True)
"""


def package(name):
    return importlib.import_module(f"brillq_{name}")


def run(name, *arguments, **options):
    return subprocess.run([sys.executable, "-c", OFFLINE, f"brillq_{name}", *map(str, arguments)], stdin=subprocess.DEVNULL,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"},  # Windows would write to a pipe in its own code page
                          capture_output=True, text=True, encoding="utf-8", timeout=120, **options)


@each
def test_needs_nothing_but_python(name):
    found = distribution(f"brillq-{name}")
    assert not [needed for needed in found.requires or () if "extra ==" not in needed]  # an extra is optional
    assert found.version == package(name).__version__
    assert found.metadata["Requires-Python"] == ">=3.10" and found.metadata["License-Expression"] == "Apache-2.0 AND OFL-1.1"
    assert Path(package(name).__file__).with_name("py.typed").is_file()


def test_the_requirements_name_the_ten():
    lines = Path(__file__).with_name("requirements.txt").read_text(encoding="utf-8").splitlines()
    assert lines[1:] == [f"brillq-{name} @ git+https://github.com/brillQ-today/brillq-{name}" for name in LIBRARIES]


def test_all_ten_load_together_without_any_other_package():
    code = f"""
import importlib, json, sys
before = set(sys.modules)
for name in {LIBRARIES}: importlib.import_module("brillq_" + name)
loaded = {{name.split(".")[0] for name in set(sys.modules) - before}}
print(json.dumps([name for name in loaded if "site-packages" in (getattr(sys.modules[name], "__file__", None) or "")]))
"""
    done = subprocess.run([sys.executable, "-W", "error", "-c", code], capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    assert not [name for name in json.loads(done.stdout) if not name.startswith("brillq_")]


@pytest.mark.parametrize("shared", ["_console.py", "_stage.py", "assets/title.woff2", "assets/mono.woff2", "assets/hand.woff2"])
def test_all_ten_speak_and_draw_with_the_same_code(shared):
    copies = {name: hashlib.sha256((Path(package(name).__file__).parent / shared).read_bytes()).hexdigest() for name in LIBRARIES}
    assert len(set(copies.values())) == 1, copies


@each
def test_the_command_introduces_itself(name):
    version, welcome, help_text = run(name, "--version"), run(name), run(name, "--help")
    assert version.stdout.strip() == f"brillq-{name} {package(name).__version__}"
    assert welcome.returncode == 0 and welcome.stdout.startswith(f"brillQ {name.capitalize()} ") and f"brillq-{name} demo" in welcome.stdout
    assert help_text.returncode == 0 and help_text.stdout.startswith(f"usage: brillq-{name} ")


@each
def test_wrong_input_gets_one_clear_line_and_the_exit_code_2(name, tmp_path):
    after = ["pending"] if name == "ledger" else []
    missing = run(name, *READS_A_FILE[name], tmp_path / "missing.json", *after)
    assert (missing.returncode, missing.stdout) == (2, "")
    assert missing.stderr.rstrip("\n") == f"brillq-{name}: no such file or folder: {tmp_path / 'missing.json'}"
    unknown = run(name, "no-such-command")
    assert unknown.returncode == 2 and "Traceback" not in unknown.stderr
    assert unknown.stderr.splitlines()[-1].startswith(f"brillq-{name}: error: ")


@each
def test_the_demo_works_offline_and_its_report_is_one_file_of_its_own(name, tmp_path):
    page, picture = tmp_path / "result.html", tmp_path / "result.svg"
    first, second = run(name, "demo", "--report", page, cwd=tmp_path), run(name, "demo", "--report", picture, cwd=tmp_path)
    assert first.returncode == second.returncode == 0, first.stderr + second.stderr
    assert first.stdout == second.stdout and f"brillq-{name}" in first.stdout
    assert sorted(path.name for path in tmp_path.iterdir()) == ["result.html", "result.svg"]
    html, svg = page.read_text(encoding="utf-8"), picture.read_text(encoding="utf-8")
    assert html.lower().startswith("<!doctype html>") and svg.startswith("<svg ")
    for text in (html, svg):
        loaded = re.findall(r"""(?:src|srcset|url|@import|<link)[^>]{0,20}?["'(]\s*(https?:[^"')\s]+)""", text)
        assert not loaded, f"the report loads {loaded[0]}"
        assert "prefers-reduced-motion" in text and "font/woff2;base64," in text


def test_two_words_for_waiting_on_a_person_are_two_errors():
    """Flow and Ledger both raise ApprovalRequired. A program that uses both can tell them apart."""
    flow, ledger = package("flow").ApprovalRequired, package("ledger").ApprovalRequired
    assert not issubclass(flow, ledger) and not issubclass(ledger, flow)
