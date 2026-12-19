"""Operaciones de alto nivel, compartidas por la CLI y la interfaz gráfica.

Todas reciben una sesión EpsonCtrl abierta y el dict del modelo; no imprimen nada.
"""
from __future__ import annotations

import datetime
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import models
from .epson import EpsonCtrl

WASTE_LABELS = (("Principal", "main_waste"), ("Sin bordes", "borderless_waste"), ("Tercero", "third_waste"))


def app_dir() -> Path:
    """Carpeta de la app: junto al .exe si está empaquetado, si no la raíz del proyecto."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def backup_dir() -> Path:
    d = app_dir() / "backups"
    d.mkdir(exist_ok=True)
    return d


# --- procesos de Epson que interfieren ---------------------------------------------
@dataclass
class EpsonProcess:
    pid: int
    name: str
    path: str


def _powershell(script: str, timeout: float = 20) -> str:
    import subprocess
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, text=True, timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.stdout


def epson_processes() -> list[EpsonProcess]:
    """Programas de Epson (monitor de estado, etc.) que pueden hablarle a la impresora en medio
    de una sesión y cortarla. Otros programas de servicio también piden cerrarlos."""
    script = (
        "Get-Process | Where-Object { $_.Id -ne $PID -and ("
        "$_.Company -match 'EPSON' -or $_.Path -match '\\\\spool\\\\drivers\\\\' -or "
        "$_.ProcessName -match '^E_[A-Z0-9]{4,}$') } | "
        "ForEach-Object { '{0}|{1}|{2}' -f $_.Id, $_.ProcessName, $_.Path }")
    out = []
    try:
        text = _powershell(script)
    except (OSError, ValueError):
        return out
    for line in text.splitlines():
        parts = line.strip().split("|", 2)
        if len(parts) == 3 and parts[0].isdigit():
            if parts[1].lower() in ("epsontool", "python", "pythonw"):
                continue
            out.append(EpsonProcess(int(parts[0]), parts[1], parts[2]))
    return out


def stop_processes(procs: list[EpsonProcess]) -> list[str]:
    """Cierra los procesos; devuelve los que no se pudieron cerrar."""
    import subprocess
    failed = []
    for p in procs:
        r = subprocess.run(["taskkill", "/PID", str(p.pid), "/F"], capture_output=True, text=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0:
            failed.append(p.name)
    return failed


# --- lecturas -------------------------------------------------------------------
@dataclass
class WasteReading:
    label: str
    value: int
    percent: float | None
    raw: list[int]


def read_waste(e: EpsonCtrl, m: dict) -> list[WasteReading]:
    rk = tuple(m["read_key"])
    out = []
    for label, key in WASTE_LABELS:
        w = m.get(key)
        if w:
            vals = e.eeprom_read_many(rk, w["addrs"])
            v = models.waste_value(vals, w["addrs"])
            out.append(WasteReading(label, v, v / w["divider"], [vals[a] for a in w["addrs"]]))
    if not out:
        for g in m.get("counters", []):
            vals = e.eeprom_read_many(rk, g["addrs"])
            out.append(WasteReading(g["desc"], models.waste_value(vals, g["addrs"]), None,
                                    [vals[a] for a in g["addrs"]]))
    return out


def read_serial(e: EpsonCtrl, m: dict) -> str:
    if not m.get("serial"):
        return ""
    ser = e.eeprom_read_many(tuple(m["read_key"]), m["serial"])
    return bytes(ser[a] for a in m["serial"]).decode("ascii", "replace").strip("\x00 ")


def read_fatal_errors(e: EpsonCtrl, m: dict) -> list[int]:
    if not m.get("fatal_errors"):
        return []
    fe = e.eeprom_read_many(tuple(m["read_key"]), m["fatal_errors"])
    return [fe[a] for a in m["fatal_errors"]]


def read_stats(e: EpsonCtrl, m: dict) -> dict[str, int]:
    rk = tuple(m["read_key"])
    out = {}
    for label, addrs in m.get("stats", {}).items():
        vals = e.eeprom_read_many(rk, addrs)
        v = 0
        for a in addrs:  # MSB primero
            v = (v << 8) | vals[a]
        out[label] = v
    return out


# --- reset de almohadillas --------------------------------------------------------
def reset_problem(m: dict) -> str | None:
    """Motivo por el que no se puede resetear este modelo, o None."""
    if "waste_reset" not in m or "write_key" not in m:
        return "no hay mapa de reset o clave de escritura para este modelo"
    if m.get("waste_reset_error"):
        return f"la base marca el reset como no soportado: {m['waste_reset_error']}"
    return None


def backup_end(m: dict) -> int:
    """Última dirección a respaldar: al menos 0x3FF y todo lo que el modelo usa, redondeado a 256."""
    addrs = [*m.get("waste_reset", {}), *m.get("waste_reset_commit", {}), *m.get("serial", []),
             *m.get("fatal_errors", [])]
    for _, k in WASTE_LABELS:
        addrs += m.get(k, {}).get("addrs", [])
    for g in m.get("counters", []):
        addrs += g["addrs"]
    for v in m.get("stats", {}).values():
        addrs += v
    if m.get("mem_high"):
        addrs.append(m["mem_high"])
    return max([0x3FF, *addrs]) | 0xFF


@dataclass
class ResetPlan:
    name: str
    model: dict
    serial: str
    before: dict[int, int]
    restore_file: Path
    eeprom_file: Path | None
    changes: list[tuple[int, int, int, str]] = field(default_factory=list)  # (addr, antes, después, nota)

    @property
    def pending(self) -> list[tuple[int, int, int, str]]:
        return [c for c in self.changes if c[1] != c[2]]


def prepare_reset(e: EpsonCtrl, name: str, m: dict, full_backup: bool = True, end: int | None = None,
                  progress: Callable[[int, int], None] | None = None) -> ResetPlan:
    """Lee los valores actuales, guarda los backups y arma el plan. No escribe nada."""
    problem = reset_problem(m)
    if problem:
        raise ValueError(f"{name}: {problem}")
    rk, plan, commit = tuple(m["read_key"]), m["waste_reset"], m.get("waste_reset_commit", {})
    serial = read_serial(e, m)
    before = e.eeprom_read_many(rk, list(dict.fromkeys([*plan, *commit])))
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = backup_dir() / f"{name}_{serial or 'sin-serie'}_{stamp}"
    restore_file = Path(f"{base}_restore.json")
    restore_file.write_text(json.dumps({"model": name, "serial": serial,
                                        "values": {str(a): v for a, v in before.items()}}, indent=2),
                            encoding="utf8")
    eeprom_file = None
    if full_backup:
        last = end if end is not None else backup_end(m)
        data = bytearray()
        for a in range(last + 1):
            data.append(e.eeprom_read(rk, a))
            if progress and a % 32 == 31:
                progress(a + 1, last + 1)
        eeprom_file = Path(f"{base}_eeprom.bin")
        eeprom_file.write_bytes(data)
    rp = ResetPlan(name, m, serial, before, restore_file, eeprom_file)
    rp.changes = [(a, before[a], v, "") for a, v in plan.items()]
    rp.changes += [(a, before[a], before[a] & mask, f"confirmación AND 0x{mask:02X}") for a, mask in commit.items()]
    return rp


def apply_reset(e: EpsonCtrl, rp: ResetPlan, log: Callable[[str], None] = lambda s: None) -> None:
    """Escribe el plan (cada byte se relee para verificar). La confirmación va al final."""
    m = rp.model
    rk, wk = tuple(m["read_key"]), m["write_key"]
    for a, v in m["waste_reset"].items():
        if rp.before[a] != v:
            e.eeprom_write(rk, wk, a, v)
            log(f"0x{a:04X} = 0x{v:02X}  OK (verificado)")
    for a, mask in m.get("waste_reset_commit", {}).items():
        prev = e.eeprom_read(rk, a)
        if prev & mask != prev:
            e.eeprom_write(rk, wk, a, prev & mask)
            log(f"0x{a:04X} = 0x{prev & mask:02X}  OK confirmación (verificado)")


def restore(e: EpsonCtrl, name: str, m: dict, file: Path, log: Callable[[str], None] = lambda s: None) -> None:
    data = json.loads(Path(file).read_text(encoding="utf8"))
    if data["model"] != name:
        raise ValueError(f"El archivo es de {data['model']}, la impresora es {name}")
    rk, wk = tuple(m["read_key"]), m["write_key"]
    for a, v in data["values"].items():
        e.eeprom_write(rk, wk, int(a), v)
        log(f"0x{int(a):04X} = 0x{v:02X}  OK")
