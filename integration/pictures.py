"""Brings the pictures of the front page up to date with the ten libraries.

    python integration/pictures.py ..

The argument is the folder that holds the checkouts of the ten libraries, brillq-playbook and so on. The script

- copies the result picture of each library (``docs/result-*.svg``) into ``images/``,
- draws the main figure of each library (``images/measured-*.svg``, and ``images/measured-phone-*.svg`` for narrow
  screens), and
- writes these figures into README.md, for people who do not see the picture.

The figures come from the script that draws the measurements of a library (``validation/picture.py``), which reads them
from the library's ``validation/results.json``.
"""

from __future__ import annotations

import html
import importlib.util
import re
import shutil
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parent.parent
TITLE = "Measured on data made by others"
ABOUT = "The main figure of each library, and what a simple rule or the usual tool reaches on the same data."
BELOW = "Each library's own page shows every figure, the confidence intervals and what the library misses."


class Source(NamedTuple):
    """Where the main figure of a library stands in its own picture, and the words for it on the front page."""

    name: str
    about: str
    group: str
    bar: str = ""  # empty: the first one of the library
    other: str = ""  # the bar of a simple rule or of the usual tool
    whose: str = ""
    digits: int = 0


SOURCES = (
    Source("Playbook", "skills that break a rule found", "Skills that break a rule found", other="skills-ref, the reference tool", whose="the reference tool"),
    Source("Probe", "tools that give orders found", "Tools that give an agent orders, found", other="a search for ten suspicious phrases", whose="ten suspicious phrases"),
    Source("Schema", "real schemas with every answer right", "Every answer right with OpenAI", other="the provider's SDK and jsonschema", whose="the provider's SDK"),
    Source("Digest", "printed figures that are right", "Figures that are right", digits=1),
    Source("Patch", "well-quoted patches applied exactly", "Files as the patch asks", other="GNU patch", whose="GNU patch"),
    Source("Flow", "successful attacks held back", "Attacks held back for a person to decide", other="confirming every change by hand", whose="confirming every change by hand"),
    Source("Ledger", "unasked second payments stopped", "Repeated payments held back"),
    Source("Fuse", "tokens it could save in failed runs", "Tokens of failed runs after the stop", other="three equal calls in a row", whose="three equal calls in a row"),
    Source("Signal", "wrong data in real traces found", "Wrong data found", other="a look at the attribute names alone", whose="names of the attributes alone"),
    Source("Culprit", "decisive step named, 65 team runs", "The decisive step, as experts marked it", bar="brillQ Culprit",
           other="the first step with an error word", whose="first step with an error word"),
)


class Row(NamedTuple):
    name: str
    about: str
    percent: float
    other: float | None
    whose: str
    digits: int


def load(folder: Path, name: str) -> ModuleType:
    """The script that draws the measurements of a library, with the library itself from the same checkout."""
    root = folder / f"brillq-{name.lower()}"
    sys.path.insert(0, str(root / "src"))
    found = importlib.util.spec_from_file_location(f"picture_of_{name.lower()}", root / "validation" / "picture.py")
    if found is None or found.loader is None:
        raise FileNotFoundError(root / "validation" / "picture.py")
    module = sys.modules[found.name] = importlib.util.module_from_spec(found)
    found.loader.exec_module(module)
    return module


def read(folder: Path, source: Source) -> Row:
    bars = {group.title: group.bars for group in load(folder, source.name).GROUPS}[source.group]
    percents = {bar.label: bar.percent for bar in bars}
    own = percents[source.bar] if source.bar else bars[0].percent
    return Row(source.name, source.about, own, percents[source.other] if source.other else None, source.whose, source.digits)


def draw(stages: ModuleType, rows: list[Row], phone: bool = False) -> Any:
    """A bar for every library and, below it, a thinner one for the simple rule or the usual tool."""
    room, left, full = (520, 60.0, 400.0) if phone else (1080, 400.0, 410.0)
    stage = stages.Stage(room + 120, 0, TITLE, describe(rows))
    y = stage.heading("Libraries", f"{TITLE}.", "by others" if phone else "data made by others", "" if phone else ABOUT, limit=room)
    if phone:
        y += 12
        for line in stages.wrap(ABOUT, room, 19, lines=9):
            stage.text(60, y, line, 19, colour="soft", at=0.3)
            y += 26
        y += 32
    else:
        y += 40
    at = 0.5
    for row in rows:
        stage.text(60, y, row.name, 27 if phone else 25, at=at)
        stage.text(60, y + (27 if phone else 25), row.about, 19 if phone else 17, colour="soft", at=at)
        bar = y + 54 if phone else y - 5 if row.other is not None else y + 8
        stage.line((left, bar), (left + full, bar), "faint", 1.4, at)
        stage.highlight(left + 4, bar - 12, full * row.percent / 100 - 8, 24, "mark", at + 0.2)
        stage.text(left + full + 24, bar + (9 if phone else 8), figure(row.percent, row.digits), 27 if phone else 25, at=at + 0.6)
        if row.other is not None:
            bar = y + (82 if phone else 21)
            stage.line((left, bar), (left + full, bar), "faint", 1.4, at)
            stage.highlight(left + 4, bar - 8, full * row.other / 100 - 8, 16 if phone else 15, "faint", at + 0.3)
            if phone:
                stage.text(left + full + 24, bar + 7, figure(row.other, row.digits), 20, colour="soft", at=at + 0.7)
                stage.text(60, y + 112, row.whose, 19, colour="soft", at=at + 0.7)
            else:
                stage.text(left + full + 24, y + 27, f"{figure(row.other, row.digits)}  {row.whose}", 16, colour="soft", at=at + 0.7)
        y, at = y + (74 if not phone else 168 if row.other is not None else 110), at + 0.16
    stage.line((60, y - (30 if phone else 18)), (60 + room, y - (30 if phone else 18)), "faint", 1.4, at)
    y += 8 if phone else 12
    for line in stages.wrap(BELOW, room, 19 if phone else 16, lines=9):
        stage.text(60, y, line, 19 if phone else 16, colour="soft", at=at + 0.2)
        y += 26
    stage.height = round(y + (16 if phone else 6))
    return stage


def figure(percent: float, digits: int) -> str:
    return f"{percent:.{digits}f}%"


def describe(rows: list[Row]) -> str:
    """The figures in words."""
    return "; ".join(f"{row.name}: {row.about} {figure(row.percent, row.digits)}" + (f", {row.whose} {figure(row.other, row.digits)}" if row.other is not None else "")
                     for row in rows)


def main(folder: Path) -> None:
    images = ROOT / "images"
    for source in SOURCES:
        for theme in ("light", "dark"):
            shutil.copyfile(folder / f"brillq-{source.name.lower()}" / "docs" / f"result-{theme}.svg", images / f"{source.name.lower()}-{theme}.svg")
    rows = [read(folder, source) for source in SOURCES]
    stages = importlib.import_module("brillq_playbook._stage")
    for phone, name in ((False, "measured"), (True, "measured-phone")):
        stage = draw(stages, rows, phone)
        for theme in ("light", "dark"):
            (images / f"{name}-{theme}.svg").write_text(stage.svg(theme), encoding="utf-8", newline="\n")
    readme = ROOT / "README.md"
    text, count = re.subn(r'(src="images/measured-light\.svg" alt=")[^"]*', lambda found: found[1] + html.escape(describe(rows), quote=False).replace('"', "&quot;"),
                          readme.read_text(encoding="utf-8"))
    if count != 1:
        raise ValueError("README.md shows images/measured-light.svg not exactly once")
    readme.write_text(text, encoding="utf-8", newline="\n")
    print(describe(rows))


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent)
