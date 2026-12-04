"""One module per recommendation source. Every module in this folder is used automatically.

To add a scraper, put a file here with NAME, search(title, author=None) and similar_to(book_id, matched=None),
and give it a section named NAME in config.yaml with delay_seconds, max_similar and impersonate
(not needed if the source only loads pages with fetch: browser).
sources/readow.py is a short one to copy.
"""

import importlib
import pkgutil
import sys

INTERFACE = ("NAME", "search", "similar_to")


def discover() -> list:
    """Every source module in this folder, in file name order. One that cannot be loaded is reported, not fatal."""
    found = []
    for entry in sorted(pkgutil.iter_modules(__path__), key=lambda e: e.name):
        if entry.name == "common":
            continue
        try:
            module = importlib.import_module(f"{__name__}.{entry.name}")
        except Exception as error:  # a broken scraper must not stop the others
            print(f"sources/{entry.name}.py could not be loaded, so it is not searched: "
                  f"{type(error).__name__}: {error}", file=sys.stderr, flush=True)
            continue
        missing = [name for name in INTERFACE if not hasattr(module, name)]
        if missing:
            print(f"sources/{entry.name}.py is not searched: it lacks {', '.join(missing)}.", file=sys.stderr,
                  flush=True)
            continue
        found.append(module)
    return found
