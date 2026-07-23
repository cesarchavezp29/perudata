"""
Censo 2025 — Censos Nacionales 2025 (XIII de Población, VIII de Vivienda, IV de
Comunidades).

Unlike ENAHO/ENDES/EPEN/EEA — which INEI publishes as OPEN microdata ZIPs on the
srienaho portal — Peru's population-and-housing census is NOT distributed as
downloadable microdata there. It never has been (there is no CPV entry among the
srienaho surveys for 2007, 2017 or 2025). Historically the census is served only
as REDATAM aggregate tabulations, and the 2025 round is delivered through an
auth-gated Angular dashboard (censos2025.inei.gob.pe) whose backends are locked:

  - data API  multiproyecto.inei.gob.pe/api/v1  -> SSO-gated (auth/sso/exchange)
  - GeoServer geoservercpv2025.inei.gob.pe      -> 401 Authorization Required
  - a "/descarga-de-datos" route exists in the dashboard but hits the SSO API

So there is nothing to download yet the way the other surveys download. What this
module ships is a PROBE: it checks every channel through which INEI could open the
2025 census — the srienaho microdata portal, the GeoServer, and the dashboard API
— and tells you which, if any, has become reachable. Run it periodically (it is
the census analogue of the package's watch-new-year check); when a channel opens,
perudata can add a real loader.

Quickstart
----------
    from perudata import censo

    censo.probe()          # prints a per-channel status table, returns rows
    censo.surveys()        # the srienaho survey list, filtered to censuses
"""
from __future__ import annotations

import ssl
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from . import _core

# --- discovered endpoints (see module docstring; reverse-engineered from the
# censos2025 dashboard bundle 2026-07) ---------------------------------------
MICRODATA_LIST = (_core.BASE.rsplit("/descarga", 1)[0].replace(
    "/iinei/srienaho", "/microdatos")
    + "/Consulta_por_Encuesta.asp?CU=19558")
DASHBOARD = "https://censos2025.inei.gob.pe/redatam/"
GEOSERVER_WFS = ("https://geoservercpv2025.inei.gob.pe/geoserver/ows"
                 "?service=WFS&version=2.0.0&request=GetCapabilities")
API_ROOT = "https://multiproyecto.inei.gob.pe/api/v1"

# A population/housing census entry, if it ever appears in the microdata portal,
# is a CENSO (not an encuesta) whose name carries a población/vivienda marker.
# We require BOTH so the ENAHO alias "Vivienda, Empleo e Ingreso" and the
# "Población Venezolana" surveys do not trip it, and we exclude the unrelated
# censuses that already ship (agropecuario, económico, universitario,
# penitenciario, comisarías, abastos, infraestructura...).
_CPV_TOKENS = ("poblaci", "vivienda", "xiii de", "viii de")
_NOT_CPV = ("agropecuar", "econ", "universitar", "penitenc", "comisar",
            "abastos", "mercado", "infraestructura", "municipal", "enaho",
            "venezolan", "egresad")


def _http_status(url: str, timeout: int = 25) -> tuple[int, str]:
    """(http_code, note) for a URL. 0 means the connection never completed
    (DNS/TLS/refused). A 401/403 still means the host is ALIVE but protected."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = Request(url, headers={"User-Agent": _core.UA,
                                "Referer": "https://censos2025.inei.gob.pe/"})
    try:
        with urlopen(req, timeout=timeout, context=ctx) as r:
            return int(r.status), "ok"
    except HTTPError as e:
        return int(e.code), f"HTTP {e.code}"
    except (URLError, TimeoutError, OSError) as e:
        return 0, f"{type(e).__name__}"


def surveys(census_only: bool = True):
    """The srienaho microdata survey list. With census_only=True (default),
    returns just the census entries — proving whether a Población y Vivienda
    (CPV) census has appeared, which is the channel perudata would load from.
    Returns a list of survey names (empty if the portal is unreachable)."""
    import re
    blob = _core.get(MICRODATA_LIST, timeout=40)
    if not blob:
        return []
    html = blob.decode("latin-1", "replace")
    names = sorted(set(re.findall(r'<option value="([^"]+)"', html)))
    if not census_only:
        return names
    return [n for n in names if "censo" in n.lower() or "cpv" in n.lower()
            or "poblaci" in n.lower()]


def _is_cpv(name: str) -> bool:
    """Whether a survey name is a Población y Vivienda census — a CENSO carrying
    a población/vivienda marker, excluding the ENAHO alias ('Vivienda, Empleo e
    Ingreso'), the Población Venezolana surveys, and the unrelated censuses
    (agropecuario/económico/universitario/penitenciario/...)."""
    low = name.lower()
    if any(x in low for x in _NOT_CPV):
        return False
    # 'CPV' is itself the population-census abbreviation -> sufficient alone;
    # otherwise require a CENSO carrying a población/vivienda marker.
    return "cpv" in low or ("censo" in low
                            and any(t in low for t in _CPV_TOKENS))


def cpv_available() -> bool:
    """True only if a Población y Vivienda (CPV) census — i.e. THE census, not
    the agropecuario/económico/etc. ones — is downloadable from the srienaho
    microdata portal. This is the single check that flips when the 2025 census
    microdata (or any CPV) becomes openly downloadable the way ENAHO is."""
    return any(_is_cpv(n) for n in surveys(census_only=False))


def probe(verbose: bool = True):
    """Check every channel through which INEI could open the Censo 2025 and
    report which, if any, is reachable. Returns a list of per-channel dicts
    {channel, url, http, open, note}; prints a table when verbose.

    `open` is the actionable flag: True means that channel now serves data
    without authentication (worth wiring a loader to). Today all data channels
    are closed — the dashboard is up but its API is SSO-gated and the GeoServer
    returns 401 — so the census is not yet openly scrapeable."""
    rows = []

    # 1. srienaho microdata portal — the channel perudata already uses.
    cpv = cpv_available()
    reachable = bool(surveys(census_only=False))
    rows.append({
        "channel": "srienaho microdata (ZIP)",
        "url": MICRODATA_LIST.split("?")[0],
        "http": 200 if reachable else 0,
        "open": cpv,
        "note": ("CPV census listed -> downloadable!" if cpv else
                 "no Población y Vivienda entry (only agro/econ/etc.)"
                 if reachable else "portal unreachable"),
    })

    # 2. dashboard SPA — publication front-end (aggregate results).
    code, _ = _http_status(DASHBOARD)
    rows.append({
        "channel": "results dashboard (SPA)",
        "url": DASHBOARD, "http": code, "open": False,
        "note": "published, aggregate results only" if code == 200
                else "not up",
    })

    # 3. GeoServer — geographic layers. 401 = alive but protected; 200 = OPEN.
    code, _ = _http_status(GEOSERVER_WFS)
    rows.append({
        "channel": "GeoServer WFS",
        "url": GEOSERVER_WFS.split("?")[0], "http": code,
        "open": code == 200,
        "note": "OPEN — WFS layers scrapeable!" if code == 200
                else "401/403, token-gated" if code in (401, 403)
                else "unreachable",
    })

    # 4. dashboard data API — SSO-gated hub.
    code, _ = _http_status(API_ROOT)
    rows.append({
        "channel": "dashboard API (/api/v1)",
        "url": API_ROOT, "http": code,
        "open": code == 200,
        "note": "reachable — inspect for open endpoints" if code == 200
                else "SSO-gated / refused",
    })

    if verbose:
        any_open = any(r["open"] for r in rows)
        print("Censo 2025 — channel probe\n" + "-" * 58)
        for r in rows:
            flag = "OPEN " if r["open"] else "closed"
            print(f"  [{flag}] {r['channel']:<26} http {r['http']:<3}  "
                  f"{r['note']}")
        print("-" * 58)
        if any_open:
            print("A channel is OPEN — the census can now be pulled. "
                  "Wire a loader to it.")
        else:
            print("No open data channel yet. Census microdata is NOT "
                  "downloadable the way ENAHO/ENDES/EPEN/EEA are; only "
                  "preliminary aggregate results are published. Re-run to "
                  "watch for a channel opening.")
    return rows
