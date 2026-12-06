"""Put the training file inside the training notebook, so Colab or Kaggle runs it with no uploads.

    .venv\\Scripts\\python -m distill.embed_data data\\distill\\run1

Writes train.jsonl and val.jsonl from that folder into distill/train_reviewer.ipynb, gzipped and
base64-encoded (about 260 KB for run 1), in a cell just before the data cell. Each file carries its
SHA-256, so a damaged copy stops the notebook instead of training on it. Run this again after
rebuilding the training file: it replaces the old cell. In the notebook, the data cell then finds
the two files next to it, as if they had been uploaded.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
from datetime import date
from pathlib import Path

NOTEBOOK = Path(__file__).with_name("train_reviewer.ipynb")
FILES = ("train.jsonl", "val.jsonl")
TITLE = "#@title Training data (embedded)"
DATA_CELL_START = "import glob, json, os"  # the data cell, which reads the files this cell writes

# Runs in the notebook. Underscored names keep its globals out of the way of later cells.
WRITER = '''for _name, (_sha256, _blob) in EMBEDDED.items():
    _data = gzip.decompress(base64.b64decode(_blob))
    assert hashlib.sha256(_data).hexdigest() == _sha256, f"{_name} came out different from the original"
    with open(_name, "wb") as _f:
        _f.write(_data)
    _count = sum(1 for _line in _data.split(b"\\n") if _line.strip())
    print(f"wrote {_name}: {_count} examples")'''


def pack(data: bytes) -> str:
    return base64.b64encode(gzip.compress(data, compresslevel=9, mtime=0)).decode("ascii")


def count_examples(data: bytes) -> int:
    return sum(1 for line in data.split(b"\n") if line.strip())


def cell_source(folder: Path, files: dict[str, bytes], today: str) -> str:
    sizes = ", ".join(f"{name} ({count_examples(data)} examples)" for name, data in files.items())
    entries = "\n".join(
        f'    "{name}": ("{hashlib.sha256(data).hexdigest()}", "{pack(data)}"),' for name, data in files.items())
    return "\n".join([
        TITLE + ' { display-mode: "form" }',
        f"# From {folder.as_posix()} on {today}: {sizes}.",
        "# Written by `python -m distill.embed_data`. The data cell below reads these files; to train",
        "# on other files, delete this cell and upload them instead.",
        "import base64, gzip, hashlib",
        "",
        "EMBEDDED = {",
        entries,
        "}",
        WRITER,
    ])


def as_lines(text: str) -> list[str]:
    """A notebook cell's source: lines that keep their newline, except the last."""
    lines = text.split("\n")
    return [line + "\n" for line in lines[:-1]] + [lines[-1]]


def embed(notebook: dict, folder: Path, today: str | None = None) -> dict:
    """The notebook with the embedded-data cell replaced, or added just before the data cell."""
    files = {name: (folder / name).read_bytes() for name in FILES}
    cell = {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {"cellView": "form"},
        "outputs": [],
        "source": as_lines(cell_source(folder, files, today or date.today().isoformat())),
    }
    cells = notebook["cells"]
    code = [(i, "".join(c["source"])) for i, c in enumerate(cells) if c["cell_type"] == "code"]
    old = [i for i, source in code if source.startswith(TITLE)]
    if old:
        cells[old[0]] = cell
        return notebook
    data = [i for i, source in code if source.startswith(DATA_CELL_START)]
    if not data:
        raise SystemExit(f"no data cell (one starting with {DATA_CELL_START!r}) in the notebook")
    cells.insert(data[0], cell)
    return notebook


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, help="a folder with train.jsonl and val.jsonl, e.g. data\\distill\\run1")
    parser.add_argument("--notebook", type=Path, default=NOTEBOOK)
    args = parser.parse_args()
    notebook = json.loads(args.notebook.read_text(encoding="utf-8"))
    embed(notebook, args.folder)
    text = json.dumps(notebook, indent=1, ensure_ascii=False) + "\n"
    args.notebook.write_text(text, encoding="utf-8", newline="\n")
    sizes = {name: count_examples((args.folder / name).read_bytes()) for name in FILES}
    print(f"{args.notebook}: embedded {sizes} from {args.folder} ({len(text.encode('utf-8')) / 1e3:.0f} KB)")


if __name__ == "__main__":
    main()
