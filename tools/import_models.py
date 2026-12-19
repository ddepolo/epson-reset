"""Importa la base de modelos de epson_print_conf a epson_tool/models_db.json.

El archivo fuente se lee con `ast` y se evalúa solo un subconjunto seguro de expresiones
(literales, range, list, +, -, *); NUNCA se ejecuta.

Uso:
    python tools/import_models.py [ruta/a/epson_print_conf.py]
Por defecto usa vendor/epson_print_conf/epson_print_conf.py.
Fuente: https://github.com/Ircama/epson_print_conf (EUPL-1.2).
"""
from __future__ import annotations

import ast
import json
import operator
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "vendor" / "epson_print_conf" / "epson_print_conf.py"
OUT = ROOT / "epson_tool" / "models_db.json"

_BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}


def safe_eval(node):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [safe_eval(e) for e in node.elts]
    if isinstance(node, ast.Dict):
        return {safe_eval(k): safe_eval(v) for k, v in zip(node.keys, node.values)}
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -safe_eval(node.operand)
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        return _BINOPS[type(node.op)](safe_eval(node.left), safe_eval(node.right))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        args = [safe_eval(a) for a in node.args]
        if node.func.id == "range":
            return list(range(*args))
        if node.func.id in ("list", "tuple"):
            return list(args[0]) if args else []
        if node.func.id == "chain":  # itertools.chain
            return [x for a in args for x in a]
    raise ValueError(f"expresión no soportada: {ast.dump(node)[:80]}")


def find_printer_config(tree) -> ast.Dict:
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "PRINTER_CONFIG"
                                                for t in node.targets):
            return node.value
    raise SystemExit("No se encontró PRINTER_CONFIG")


def load_raw(src: Path) -> tuple[dict, list[str]]:
    tree = ast.parse(src.read_text(encoding="utf8"))
    d = find_printer_config(tree)
    raw, problems = {}, []
    for k, v in zip(d.keys, d.values):
        name = safe_eval(k)
        entry = {}
        for kk, vv in zip(v.keys, v.values):
            key = safe_eval(kk)
            try:
                entry[key] = safe_eval(vv)
            except ValueError as e:
                problems.append(f"{name}.{key}: {e}")
        raw[name] = entry
    return raw, problems


def expand(raw: dict) -> dict:
    """Resuelve same-as (recursivo) igual que epson_print_conf: el modelo pisa al base."""
    done: dict[str, dict] = {}

    def resolve(name, stack=()):
        if name in done:
            return done[name]
        e = dict(raw[name])
        base = e.pop("same-as", None)
        if base and base in raw and base not in stack:
            e = {**resolve(base, stack + (name,)), **e}
            e.pop("alias", None) if "alias" not in raw[name] else None
        done[name] = e
        return e

    for n in raw:
        resolve(n)
    return done


def convert(name: str, e: dict) -> dict | None:
    if "read_key" not in e:
        return None
    m: dict = {"read_key": list(e["read_key"])}
    if e.get("write_key") is not None:
        wk = e["write_key"]
        m["write_key"] = wk.decode("latin1") if isinstance(wk, bytes) else str(wk)
    for src, dst in (("main_waste", "main_waste"), ("borderless_waste", "borderless_waste"),
                     ("third_waste", "third_waste")):
        w = e.get(src)
        if isinstance(w, dict) and w.get("oids"):
            m[dst] = {"addrs": list(w["oids"]), "divider": w.get("divider", 1)}
    if isinstance(e.get("raw_waste_reset"), dict):
        m["waste_reset"] = {str(int(a)): int(v) for a, v in e["raw_waste_reset"].items()}
    elif "main_waste" in m:
        # ruta legacy de epson_print_conf: poner a 0 los contadores principal y sin bordes
        addrs = m["main_waste"]["addrs"] + m.get("borderless_waste", {}).get("addrs", [])
        m["waste_reset"] = {str(a): 0 for a in dict.fromkeys(addrs)}
        m["waste_reset_legacy"] = True
    if isinstance(e.get("waste_reset_commit"), dict):
        m["waste_reset_commit"] = {str(int(a)): int(v) for a, v in e["waste_reset_commit"].items()}
    if e.get("waste_reset_commit_error"):
        m["waste_reset_error"] = str(e["waste_reset_commit_error"])
    if e.get("serial_number"):
        m["serial"] = list(e["serial_number"])
    if e.get("last_printer_fatal_errors"):
        m["fatal_errors"] = list(e["last_printer_fatal_errors"])
    if isinstance(e.get("stats"), dict):
        m["stats"] = {k: list(v) if isinstance(v, list) else [v] for k, v in e["stats"].items()}
    if e.get("alias"):
        m["aliases"] = list(e["alias"])
    if e.get("idProduct"):
        m["idProduct"] = e["idProduct"]
    return m


REINKPY = ROOT / "vendor" / "reinkpy" / "epson.toml"


INHERIT = ("waste_reset_commit", "main_waste", "borderless_waste", "third_waste", "serial",
           "fatal_errors", "stats")


def reinkpy_models(path: Path, known: set[str], by_name: dict[str, tuple[str, dict]]) -> tuple[dict, int]:
    """Convierte reinkpy/epson.toml (AGPL-3.0). Solo agrega nombres que no estén en `known`.

    - rkey 0xHHLL -> read_key [LL, HH]; wkey viene ya desplazado +1 (se deshace).
    - Plan de reset: cada grupo con `reset` usa esos valores; los grupos "Waste counter" van a 0.
      (Verificado: coincide con epson_print_conf en los 114 modelos que están en ambas bases.)
    - Solo modelos con claves de 2 bytes (rlen = wlen = 2); los viejos usan otro formato de comando.
    """
    import tomllib
    data = tomllib.loads(path.read_text(encoding="utf8"))["EPSON"]
    out, skipped = {}, 0
    for e in data:
        new = [n for n in e["models"] if n.upper() not in known]
        if not new:
            continue
        if "rkey" not in e or e.get("rlen") != 2 or e.get("wlen") != 2 or "mem_low" in e:
            skipped += len(new)
            continue
        m: dict = {"read_key": [e["rkey"] & 0xFF, e["rkey"] >> 8], "source": "reinkpy"}
        wk = e.get("wkey")
        if wk and all(0x21 < ord(c) < 0x80 for c in wk):
            m["write_key"] = "".join(chr(ord(c) - 1) for c in wk)
        plan, counters = {}, []
        for g in e.get("mem", []):
            if "reset" in g:
                plan.update(zip(g["addr"], g["reset"]))
            elif "waste counter" in g["desc"].lower():
                plan.update({a: 0 for a in g["addr"]})
            counters.append({"addrs": list(g["addr"]), "desc": g["desc"]})
        if plan:
            m["waste_reset"] = {str(a): v for a, v in plan.items()}
        m["counters"] = counters
        # Si la misma sección de reinkpy incluye un modelo de epson_print_conf con las mismas
        # claves y el mismo plan de reset, heredar lo que reinkpy no tiene (confirmación, %, stats).
        for other in e["models"]:
            hit = by_name.get(other.upper())
            if hit and list(hit[1]["read_key"]) == m["read_key"] and hit[1].get("write_key") == m.get("write_key")                     and hit[1].get("waste_reset") == m.get("waste_reset"):
                for k in INHERIT:
                    if k in hit[1]:
                        m[k] = hit[1][k]
                m["inherited_from"] = hit[0]
                break
        if "mem_high" in e:
            m["mem_high"] = e["mem_high"]
        name = new[0]
        if len(new) > 1:
            m["aliases"] = new[1:]
        out[name] = m
        known.update(n.upper() for n in new)
    return out, skipped


def main():
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else SRC
    raw, problems = load_raw(src)
    models = {}
    for name, e in sorted(expand(raw).items()):
        m = convert(name, e)
        if m:
            m["source"] = "epson_print_conf"
            models[name] = m
    known = {n.upper() for n in models} | {a.upper() for m in models.values() for a in m.get("aliases", [])}
    if REINKPY.exists():
        by_name = {}
        for n, mm in models.items():
            for a in [n, *mm.get("aliases", [])]:
                by_name[a.upper()] = (n, mm)
        extra, skipped = reinkpy_models(REINKPY, known, by_name)
        n_names = sum(1 + len(m.get("aliases", [])) for m in extra.values())
        print(f"reinkpy: +{len(extra)} grupos ({n_names} nombres); {skipped} nombres viejos omitidos (otro formato)")
        models.update(extra)
    out = {"source": "epson_print_conf (EUPL-1.2) + reinkpy (AGPL-3.0)", "models": models}
    OUT.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf8")
    n_alias = sum(len(m.get("aliases", [])) for m in models.values())
    n_reset = sum(1 for m in models.values() if "waste_reset" in m and "write_key" in m)
    print(f"{len(raw)} entradas leídas, {len(models)} modelos con read_key (+{n_alias} alias), "
          f"{n_reset} con reset de waste. -> {OUT}")
    for p in problems:
        print("  omitido:", p)


if __name__ == "__main__":
    main()
