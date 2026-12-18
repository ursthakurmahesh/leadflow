"""Write a self-contained copy of the dashboard into docs/, for GitHub Pages.

The hosted page is a recording of one real run, not a live server: it inlines the
leads and their audit trails so a reviewer can click through the output without
running anything. The same page served by `python3 -m leadflow.server` calls the
API instead. Nothing here is hand-written; every field comes from the store.

    python3 scripts/build_static.py
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

os.environ.setdefault("LEADFLOW_SEED_DEMO", "1")
os.environ.setdefault("LEADFLOW_DB", os.path.join(tempfile.mkdtemp(), "static.db"))

from leadflow import web  # noqa: E402

BANNER = """<div style="margin:0 32px;padding:10px 14px;border:1px solid #f0e6dc;background:#fff;
border-radius:12px;font-size:12.5px;color:#63534a">This page is a recording of one real run of the
workflow, inlined so it needs no server. The live version is
<code>python3 -m leadflow.server</code>, and the code that produced these decisions is in the
<a href="https://github.com/ursthakurmahesh/leadflow">repository</a>.</div>"""


def build_live() -> None:
    """The page the hosted deployment serves: the same file, calling the API.

    Vercel serves `public/` as the static root, so this has to exist as a file
    rather than being rendered by a function.
    """
    out = pathlib.Path(__file__).resolve().parents[1] / "public"
    out.mkdir(exist_ok=True)
    (out / "index.html").write_text(web.dashboard_html())
    print(f"wrote {out / 'index.html'}")


def main() -> None:
    if "--live" in sys.argv:
        build_live()
        return
    leads = web.list_leads(50)["leads"]
    details = {lead["id"]: web.lead_detail(lead["id"]) for lead in leads}
    data = {"leads": leads, "details": details}

    page = web.dashboard_html().replace("/*__DATA__*/ null", json.dumps(data, default=str))
    page = page.replace("<main>", BANNER + "\n<main>", 1)

    out = pathlib.Path(__file__).resolve().parents[1] / "docs"
    out.mkdir(exist_ok=True)
    (out / "index.html").write_text(page)
    print(f"wrote {out / 'index.html'} with {len(leads)} leads")


if __name__ == "__main__":
    main()
