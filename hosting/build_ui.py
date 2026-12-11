#!/usr/bin/env python3
"""Build the public interface for the VPS. The output contains static files only."""
import argparse
from pathlib import Path
import re
import shutil
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import BASE, ui_revision
from mobile_access import ASSETS


def build(root):
    revision=ui_revision()
    web=BASE/"web"
    versioned=root/"scout-ui"/revision
    versioned.mkdir(parents=True,exist_ok=True)
    for url in ASSETS-{"/"}:
        shutil.copyfile(web/url[1:],versioned/url[1:])
    shell=(web/"index.html").read_text()
    shell=shell.replace("__UI_REVISION__",revision).replace("</title>",'</title>\n<link rel="preload" as="fetch" crossorigin="anonymous" href="/api/state?mode=work&amp;view=shortlist">')
    shell=re.sub(r'((?:href|src)=")(/[^"?#]+)(")',
                 lambda m:m[1]+(f"/scout-ui/{revision}"+m[2] if m[2] in ASSETS else m[2])+m[3],shell)
    (root/"index.html").write_text(shell)
    return revision


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    print(build(parser.parse_args().output))
