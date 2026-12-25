#!/usr/bin/env python3
"""Build the static site for GitHub Pages in docs/.

    python build_site.py              # then commit docs/ and push

The site runs app.py in the browser with stlite (Streamlit on WebAssembly), so
it needs no server. It ships a copy of data/analysis.db without the PGN text;
everything in docs/ is public once pushed. Re-run after analysing new games.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

STLITE = "1.13.0"  # bundles Streamlit 1.65
SOURCES = ["app.py", "analyze.py", "report.py", "patterns.py", "lessons.py", "board.py", "config.toml"]  # config: move-grade cut-offs
# python-chess publishes no wheel on PyPI, so one is built here and served from docs/.
PYPI = ["rich", "pandas", "altair"]

PAGE = """<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Chess analyzer</title>
    <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@stlite/browser@{stlite}/build/stlite.css">
  </head>
  <body>
    <div id="root"></div>
    <script type="module">
      import {{ mount }} from "https://cdn.jsdelivr.net/npm/@stlite/browser@{stlite}/build/stlite.js";
      const here = (path) => new URL(path, window.location.href).href;
      const files = {files};
      mount(
        {{
          entrypoint: "app.py",
          streamlitConfig: {{ "client.toolbarMode": "viewer", "theme.primaryColor": "#257de0" }},
          requirements: [here({wheel}), ...{pypi}],
          files: Object.fromEntries(Object.entries(files).map(([name, path]) => [name, {{ url: here(path) }}])),
        }},
        document.getElementById("root"),
      );
    </script>
  </body>
</html>
"""


def copy_database(source: Path, target: Path) -> int:
    """Copy the analysis database without the PGN text; returns the number of games."""
    src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
        dst.execute("UPDATE games SET pgn = NULL")
        dst.commit()
        dst.execute("VACUUM")
        return dst.execute("SELECT COUNT(*) FROM games").fetchone()[0]
    finally:
        src.close()
        dst.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the GitHub Pages site in docs/.")
    parser.add_argument("--db", type=Path, default=Path("data/analysis.db"))
    parser.add_argument("--out", type=Path, default=Path("docs"))
    args = parser.parse_args(argv)

    root = Path(__file__).resolve().parent
    out = args.out
    if out.exists():
        shutil.rmtree(out)
    (out / "app").mkdir(parents=True)
    (out / ".nojekyll").touch()

    files = {}
    for name in SOURCES:
        shutil.copy(root / name, out / "app" / name)
        files[name] = f"app/{name}"

    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--quiet",
            "--no-deps",
            "--wheel-dir",
            str(out / "wheels"),
            f"chess=={version('chess')}",
        ],
        check=True,
    )
    wheel = next((out / "wheels").glob("chess-*.whl"))

    if args.db.exists():
        games = copy_database(args.db, out / "analysis.db")
        files["data/analysis.db"] = "analysis.db"
        print(f"{games} game(s) from {args.db}")
    else:
        print(f"{args.db} not found: building the site without data")

    (out / "index.html").write_text(
        PAGE.format(
            stlite=STLITE, files=json.dumps(files), wheel=json.dumps(f"wheels/{wheel.name}"), pypi=json.dumps(PYPI)
        ),
        encoding="utf-8",
    )
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    print(f"Built {out}/ ({size / 1e6:.1f} MB). Commit and push it to publish.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
