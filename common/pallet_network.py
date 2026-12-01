"""Pallet network charges from the charging matrix, per order.

The matrix (data/pallet_network/pallet_network_matrix.csv, or PALLET_MATRIX_PATH in .env) has one row per
postcode district or area: Zone, Postcode, Economy Quarter/Half/Full, Next Day Quarter/Half/Full, Notes.
A district is looked up as itself (B17), then as its postcode area (SP from SP4). Prices are per pallet.

An order's pallets: its pallet count rounded up (at least 1). Pallet size by weight per pallet, from the
pallet definitions (height is not in the orders file, so weight decides): up to 250 kg quarter, up to
500 kg half, else full (oversize is charged as full). Service: settings.toml [cost] pallet_service
("Economy" or "Next Day"). Without the matrix, or for a district not in it, the flat [cost] pallet_rate
per pallet is used and counted as a miss.
"""
import math
import os
import re
from pathlib import Path

from settings import SETTINGS

C = SETTINGS.get("cost", {})
ROOT = Path(__file__).resolve().parents[1]
SIZES = [("Quarter", 250), ("Half", 500), ("Full", float("inf"))]
FLAT = float(C.get("pallet_rate", 70) or 0)
SERVICE = str(C.get("pallet_service", "Economy")).strip()

SERVICES = ["Economy", "Next Day"]
_rates = {}            # service -> {postcode -> {size: price}}
_misses = set()        # districts priced at the flat rate


def matrix_path():
    p = (os.getenv("PALLET_MATRIX_PATH") or "").strip().strip('"').strip("'")
    return Path(p) if p else ROOT / "data" / "pallet_network" / "pallet_network_matrix.csv"


def _money(text):
    m = re.search(r"[\d.,]+", str(text or ""))
    try:
        return float(m.group(0).replace(",", "")) if m else None
    except ValueError:
        return None


def rates(service=None):
    """postcode (district or area, upper case) -> {"Quarter": £, "Half": £, "Full": £}; {} with no matrix.
    service: "Economy" or "Next Day" (default: [cost] pallet_service)."""
    service = service or SERVICE
    if service in _rates:
        return _rates[service]
    out = _rates[service] = {}
    path = matrix_path()
    if not path.is_file():
        print(f"Pallet network matrix not found ({path}): flat {FLAT:,.2f} per pallet ([cost] pallet_rate)")
        return out
    import csv
    for enc in ("utf-8-sig", "cp1252"):
        try:
            with open(path, newline="", encoding=enc) as f:
                rows = list(csv.DictReader(f))
            break
        except UnicodeDecodeError:
            continue
    else:
        raise SystemExit(f"Pallet network matrix could not be read: {path}")
    for r in rows:
        pc = str(r.get("Postcode", "")).strip().upper()
        if not pc:
            continue
        prices = {size: _money(r.get(f"{service} {size}")) for size, _ in SIZES}
        if all(v is not None for v in prices.values()):
            out[pc] = prices
    print(f"Pallet network matrix: {len(out):,} postcodes, {service} prices ({path.name})")
    return out


def size_of(kg, pallets):
    """(pallet count, pallet size) of an order: count rounded up, size by weight per pallet."""
    n = max(1, math.ceil(float(pallets or 0) - 1e-9))
    per = float(kg or 0) / n
    return n, next(size for size, top in SIZES if per <= top)


def price(district, size, service=None):
    """Price per pallet of this size to a district, or None if the matrix has neither it nor its area."""
    r = rates(service)
    d = str(district or "").strip().upper().split("|", 1)[0]
    hit = r.get(d) or r.get(re.match(r"[A-Z]*", d).group(0))
    return hit[size] if hit else None


def order_cost(district, kg, pallets):
    """Pallet network charge for one order (district = its postcode district or stop key)."""
    n, size = size_of(kg, pallets)
    p = price(district, size)
    if p is None:
        _misses.add(str(district or "").split("|", 1)[0])
        p = FLAT
    return n * p


def misses():
    """Districts priced at the flat rate (not in the matrix)."""
    return sorted(_misses)


def describe():
    """One line on how pallet network cost is worked out, for notes."""
    if rates():
        return (f"Pallet network cost: the charging matrix ({matrix_path().name}, {SERVICE} service), per pallet by "
                "postcode and pallet size; an order's pallets rounded up, size by weight per pallet (quarter up to "
                "250 kg, half up to 500 kg, else full)" + (f"; {len(_misses)} districts not in the matrix at the flat "
                                                           f"{FLAT:,.2f} per pallet" if _misses else ""))
    return f"Pallet network cost: flat {FLAT:,.2f} per pallet ([cost] pallet_rate); no charging matrix found"
