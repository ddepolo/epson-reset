"""Datos por modelo (claves y direcciones de EEPROM).

La base sale de epson_print_conf (EUPL-1.2), importada a models_db.json con
`python tools/import_models.py`. LOCAL agrega o corrige modelos a mano y pisa a la base.

Formato de cada modelo:
  read_key: [k0, k1]            write_key: str (8 chars)
  main_waste / borderless_waste / third_waste: {"addrs": [...LSB primero], "divider": n}
  waste_reset: {addr: valor}    waste_reset_commit: {addr: máscara AND}  (opcional)
  serial: [addrs]   fatal_errors: [addrs, más reciente primero]   stats: {nombre: [addrs MSB primero]}
"""
from __future__ import annotations

import json
import re
from pathlib import Path

DB_PATH = Path(__file__).with_name("models_db.json")

# Correcciones/agregados propios. Pisan a la base importada.
LOCAL: dict[str, dict] = {
    "XP-205": {
        # XP-201 (MDL "XP-201 204 208 Series"): lectura, escritura y reset verificados 2026-12-03
        "aliases": ["XP-200", "XP-207", "XP-201", "XP-204", "XP-208"],
        "verified": ["XP-201"],
    },
    "ET-1110": {
        # grupo de reinkpy que incluye L3110/L3150/L5190; mismo plan que L3150 de epson_print_conf.
        # L3110: lectura, reset y verificación OK 2026-12-03
        "verified": ["L3110"],
    },
}


def _normalize(m: dict) -> dict:
    m = dict(m)
    m["read_key"] = tuple(m["read_key"])
    if isinstance(m.get("write_key"), str):
        m["write_key"] = m["write_key"].encode("latin1")
    for k in ("waste_reset", "waste_reset_commit"):
        if k in m:
            m[k] = {int(a): int(v) for a, v in m[k].items()}
    return m


def _load() -> dict[str, dict]:
    db = {}
    if DB_PATH.exists():
        db = json.loads(DB_PATH.read_text(encoding="utf8"))["models"]
    for name, over in LOCAL.items():
        db[name] = {**db.get(name, {}), **over}
    return {n: _normalize(m) for n, m in db.items() if "read_key" in m}


MODELS: dict[str, dict] = _load()


def _key(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def _index() -> dict[str, str]:
    idx = {}
    for name, m in MODELS.items():
        for a in m.get("aliases", []):
            idx.setdefault(_key(a), name)
    for name in MODELS:  # el nombre propio gana sobre un alias
        idx[_key(name)] = name
    return idx


_INDEX = _index()


def candidates(mdl: str) -> list[str]:
    """Nombres posibles a partir del MDL del Device ID.

    'XP-201 204 208 Series' -> ['XP-201 204 208', 'XP-201', 'XP-204', 'XP-208']
    'L3150 Series'          -> ['L3150']
    """
    n = re.sub(r"\b(SERIES|EPSON)\b", "", mdl.upper()).strip()
    out = [n] if n else []
    parts = n.split()
    if parts:
        out.append(parts[0])
        prefix = re.match(r"^([A-Z]+-?)", parts[0])
        for p in parts[1:]:
            if prefix and re.fullmatch(r"\d+[A-Z]*", p):
                out.append(prefix.group(1) + p)
    return out


def find_model(name: str) -> tuple[str, dict] | None:
    for c in candidates(name):
        hit = _INDEX.get(_key(c))
        if hit:
            return hit, MODELS[hit]
    return None


def waste_value(values: dict[int, int], addrs: list[int]) -> int:
    v = 0
    for a in reversed(addrs):
        v = (v << 8) | values[a]
    return v
