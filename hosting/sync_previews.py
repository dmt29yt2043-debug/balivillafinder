#!/usr/bin/env python3
"""Refresh the VPS preview files through the existing private reverse tunnel."""
import io
import json
import os
from pathlib import Path
import re
import sys
import tarfile
import tempfile
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT=Path("/srv/bali-villa-scout/previews/scout-preview")
FILES=re.compile(r"[a-f0-9]{24}/[1-9][0-9]?/(?:[a-f0-9]{24}|base)/(?:480|640|800|view)\.(?:webp|jpg|png)")
VARIANTS=("480","640","800","view")
EXTENSIONS=("webp","jpg","png")


def write_file(path, data):
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o755)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as dest:
        name=dest.name
        dest.write(data)
    try:
        os.chmod(name,0o644)
        os.replace(name,path)
    finally:
        Path(name).unlink(missing_ok=True)


def sync(host,key):
    def fetch(path):
        req=Request("http://127.0.0.1:18767/_scout/media/"+path,
                    headers={"Host":host,"X-Scout-Proxy":key,"X-Scout-Media-Key":key})
        with urlopen(req,timeout=120) as response:return response.read()

    catalog=json.loads(fetch("catalog"))
    missing={}
    for villa,slot,revision in catalog:
        folder=ROOT/villa/str(slot)/revision
        if not all(any((folder/f"{variant}.{ext}").is_file() for ext in EXTENSIONS) for variant in VARIANTS):
            missing.setdefault(villa,{})[slot]=revision

    def copy(item):
        villa, slots=item
        query=urlencode([("slot",slot) for slot in slots])
        with tarfile.open(fileobj=io.BytesIO(fetch(villa+"?"+query)),mode="r:") as archive:
            count=0
            for entry in archive:
                if not entry.isfile() or not FILES.fullmatch(entry.name):raise ValueError("Invalid preview path")
                owner,slot,revision,_=entry.name.split("/")
                if owner!=villa or slots.get(int(slot))!=revision:continue
                with archive.extractfile(entry) as stream:
                    write_file(ROOT/entry.name,stream.read())
                count+=1
            return count

    copied=failed=0
    for villa,slots in missing.items():
        entries=list(slots.items())
        for start in range(0,len(entries),2):
            try:copied+=copy((villa,dict(entries[start:start+2])))
            except (OSError,ValueError,tarfile.TarError):
                failed+=1
            # Yield between small batches so the interactive panel shares the tunnel.
            time.sleep(.5)
    print(f"{len(catalog)} photos in catalog; {copied} previews written; {failed} batches unavailable")
    return int(bool(failed))


if __name__=="__main__":
    sys.exit(sync(os.environ["SCOUT_DOMAIN"],os.environ["VILLA_PROXY_KEY"]))
