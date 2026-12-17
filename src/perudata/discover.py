"""Discover INEI microdata releases that the hard-coded code tables do not know yet.

INEI publishes each release under a numeric "proyecto" code and never announces it. The tables in enaho.YEAR_CODE
and panel.PANEL_CODE were filled by hand, so new releases went unnoticed (the 2020-2024 and 2021-2025 panels sat on
the portal for a year). This module probes codes above the highest known one and classifies each hit by reading only
the zip's central directory (an HTTP range request on its last 64 KB), never the whole file:

  panel      <code>-Modulo1478.zip holds sumaria-AAAA-BBBB...panel.dta  -> panel release BBBB
  annual     <code>-Modulo34.zip   holds sumaria-AAAA.dta                -> annual ENAHO AAAA
  quarterly  <code>-Modulo01.zip   holds enaho01-AAAA-100.dta and the quarterly deflator file, and the code has no
             Modulo34                                                     -> ENAHO quarterly release of AAAA

Discoveries are saved to <data_dir>/_discovered_codes.json and merged into the tables at import, so every later
call (enaho.load, panel.download) sees them. Codes already classified are not probed again.
"""
from __future__ import annotations

import json
import re
import struct
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request

from . import _core

FILE = "_discovered_codes.json"
WINDOW = 40          # codes probed above the highest known one


def _store(out=None) -> Path:
    return _core.data_dir(out) / FILE


def load_discovered(out=None) -> dict:
    p = _store(out)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"panel": {}, "annual": {}, "quarterly": {}, "probed": []}


def _range(url: str, rng: str) -> tuple[bytes, str] | None:
    req = Request(url, headers={"User-Agent": _core.UA, "Range": f"bytes={rng}"})
    for attempt in range(3):
        try:
            with _core.urlopen(req, timeout=60) as r:
                return r.read(), r.headers.get("Content-Range", "")
        except HTTPError as e:
            if e.code in (404, 416):
                return None
            raise
        except (URLError, OSError):        # a network failure is not "this release does not exist": say so
            if attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))


def zip_names(url: str) -> list[str] | None:
    """File names inside a remote zip, from its central directory. None when the zip does not exist."""
    head = _range(url, "0-0")
    if head is None:
        return None
    m = re.search(r"/(\d+)$", head[1])
    if not m:
        return []
    size = int(m.group(1))
    tail = _range(url, f"{max(0, size - 65536)}-{size - 1}")
    if tail is None:
        return []
    buf, names, i = tail[0], [], 0
    while True:
        i = buf.find(b"PK\x01\x02", i)
        if i < 0 or i + 46 > len(buf):
            break
        n, e, c = struct.unpack("<HHH", buf[i + 28:i + 34])
        names.append(buf[i + 46:i + 46 + n].decode("cp437", "replace"))
        i += 46 + n + e + c
    return names


def _url(code: int, module: str) -> str:
    return f"{_core.BASE}/STATA/{code}-Modulo{module}.zip"


def classify(code: int) -> tuple[str, int, list[str]] | None:
    names = zip_names(_url(code, "1478"))
    if names:
        for n in names:
            m = re.search(r"sumaria-(20\d\d)-(20\d\d)", n.lower())
            if m:
                return "panel", int(m.group(2)), names
    names = zip_names(_url(code, "34"))
    if names:
        for n in names:
            m = re.search(r"sumaria-(20\d\d)\.dta", n.lower())
            if m:
                return "annual", int(m.group(1)), names
    # A quarterly release has the dwelling module and no sumaria (looked for above). Most ship no deflator file, so that
    # file is not a test of anything: of the releases of 2022 to 2026 only two carried it.
    names = zip_names(_url(code, "01"))
    if names:
        for n in names:
            m = re.search(r"enaho01[-_](20\d\d)[-_]100(?!.*panel)", n.lower())
            if m:
                return "quarterly", int(m.group(1)), names
    return None


def discover(known_max: int, out=None, window: int = WINDOW, verbose: bool = True) -> list[dict]:
    """Probe codes above known_max (and above anything already discovered). Returns the new releases."""
    st = load_discovered(out)
    done = {int(c) for c in st["probed"]}           # codes already classified; misses are probed again each run
    top = max([known_max, *done])
    new = []
    for code in range(known_max + 1, top + window + 1):
        if code in done:
            continue
        hit = classify(code)
        if hit is None:
            continue
        kind, year, _ = hit
        if kind == "quarterly":
            st["quarterly"].setdefault(str(year), [])
            if code not in st["quarterly"][str(year)]:
                st["quarterly"][str(year)].append(code)
        else:
            st[kind][str(year)] = code
        st["probed"].append(code)
        new.append({"kind": kind, "year": year, "code": code})
        if verbose:
            print(f"  new INEI release: {kind} {year} -> code {code}")
    _store(out).parent.mkdir(parents=True, exist_ok=True)
    _store(out).write_text(json.dumps(st, indent=1), encoding="utf-8")
    return new


def merge_into_tables(out=None) -> None:
    """Add discovered codes to enaho.YEAR_CODE and panel.PANEL_CODE (hand-verified entries win)."""
    from . import enaho, panel
    try:
        st = load_discovered(out)
    except Exception:
        return
    for y, c in st.get("annual", {}).items():
        enaho.YEAR_CODE.setdefault(int(y), int(c))
    for y, c in st.get("panel", {}).items():
        panel.PANEL_CODE.setdefault(int(y), int(c))
