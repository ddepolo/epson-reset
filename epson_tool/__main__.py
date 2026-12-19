"""CLI: python -m epson_tool <comando>"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from . import __version__, fatal_errors, models, service
from .epson import EpsonCtrl, job_head_cleaning, job_nozzle_check, send_raw_job


def pick_printer(args):
    from .transport import list_printers
    printers = list_printers()
    if not printers:
        sys.exit("No hay impresoras USB conectadas (interfaz usbprint).")
    if args.device is not None:
        return printers[args.device]
    epson = [p for p in printers if "EPSON" in p.manufacturer.upper()]
    if not epson:
        sys.exit("No hay impresoras Epson USB. Usá `list` y --device N.")
    if len(epson) > 1:
        print(f"Hay {len(epson)} Epson conectadas, uso la primera. Elegí otra con --device N.")
    return epson[0]


def open_transport(p):
    from .transport import UsbPrintTransport
    return UsbPrintTransport(p.path)


def model_for(args, p):
    name = args.model or p.model
    found = models.find_model(name)
    if not found:
        sys.exit(f"Modelo '{name}' sin datos en models.py. Pasá --model o --rk.")
    return found


def cmd_list(args):
    from .transport import list_printers
    printers = list_printers()
    if not printers:
        print("No hay impresoras USB conectadas (interfaz usbprint).")
    for i, p in enumerate(printers):
        print(f"[{i}] {p.manufacturer} {p.model}\n    {p.path}\n    {p.device_id}")


def cmd_info(args):
    p = pick_printer(args)
    print(f"{p.manufacturer} {p.model}")
    with open_transport(p) as t, EpsonCtrl(t) as e:
        print("Device ID :", e.device_id().strip())
        print("Firmware  :", e.firmware().strip())


def cmd_status(args):
    p = pick_printer(args)
    with open_transport(p) as t, EpsonCtrl(t) as e:
        st = e.status()
    print(f"Estado: {st.state}")
    print(f"Error : {st.error or '-'}")
    for color, lvl in st.inks:
        print(f"  Tinta {color:<14} {lvl}")
    if st.maintenance_box:
        print("Caja de mantenimiento:", ", ".join(st.maintenance_box))
    if st.serial:
        print("Serie:", st.serial)
    if args.verbose:
        print("Crudo:", st.raw.hex(" "))


def cmd_clean(args):
    p = pick_printer(args)
    with open_transport(p) as t:
        send_raw_job(t, job_head_cleaning())
    print("Limpieza enviada.")


def cmd_nozzle(args):
    p = pick_printer(args)
    with open_transport(p) as t:
        send_raw_job(t, job_nozzle_check())
    print("Test de inyectores enviado.")


def read_key(args, p):
    if args.rk:
        a, b = (int(x, 0) for x in args.rk.split(","))
        return (a, b)
    return tuple(model_for(args, p)[1]["read_key"])


def cmd_eeprom_read(args):
    p = pick_printer(args)
    rk = read_key(args, p)
    with open_transport(p) as t, EpsonCtrl(t) as e:
        for a in args.addr:
            addr = int(a, 0)
            print(f"0x{addr:04X} ({addr}) = 0x{e.eeprom_read(rk, addr):02X}")


def cmd_eeprom_dump(args):
    p = pick_printer(args)
    rk = read_key(args, p)
    start, end = int(args.start, 0), int(args.end, 0)
    out = Path(args.out or f"{p.model.replace(' ', '_')}_eeprom_{start:04X}-{end:04X}.bin")
    data = bytearray()
    with open_transport(p) as t, EpsonCtrl(t) as e:
        for addr in range(start, end + 1):
            data.append(e.eeprom_read(rk, addr))
            if (addr - start) % 64 == 63:
                print(f"  {addr - start + 1}/{end - start + 1}")
    out.write_bytes(data)
    print(f"Guardado {len(data)} bytes en {out}")


def cmd_waste(args):
    p = pick_printer(args)
    name, m = model_for(args, p)
    with open_transport(p) as t, EpsonCtrl(t) as e:
        readings = service.read_waste(e, m)
    if readings and readings[0].percent is None:
        print("(sin divisor conocido para este modelo: valores crudos, sin %)")
    for r in readings:
        pct = f"~ {r.percent:.1f} %" if r.percent is not None else ""
        print(f"{r.label:<22} {r.value:>8}  {pct:<10} bytes {[hex(b) for b in r.raw]}")


def cmd_diag(args):
    p = pick_printer(args)
    name, m = model_for(args, p)
    with open_transport(p) as t, EpsonCtrl(t) as e:
        st = e.status()
        serial = service.read_serial(e, m)
        fatal = service.read_fatal_errors(e, m)
        stats = service.read_stats(e, m)
    print(f"Modelo: {name}   Estado: {st.state}   Error: {st.error or '-'}")
    if serial:
        print("Serie :", serial)
    table = fatal_errors.table_for(name)
    if fatal:
        print("Últimos errores fatales (más reciente primero):")
        for x in fatal:
            print("  " + fatal_errors.explain(x, table).line())
        if table:
            print(f"  (tabla {table.title}: {table.source})")
    elif not m.get("fatal_errors"):
        print("Este modelo no tiene en la base las direcciones del historial de errores fatales.")
    for label, v in stats.items():
        print(f"  {label:<42} {v}")


def cmd_error(args):
    """Explica un código de error fatal (sin impresora conectada)."""
    code = fatal_errors.parse_code(args.code)
    if args.table:
        tables = [fatal_errors.TABLES[args.table]]
    elif args.model:
        found = models.find_model(args.model)
        t = fatal_errors.table_for(found[0]) if found else None
        if not t:
            print(f"No hay tabla para '{args.model}'; busco en todas.")
        tables = [t] if t else list(fatal_errors.TABLES.values())
    else:
        tables = list(fatal_errors.TABLES.values())
    hits = [fatal_errors.explain(code, t) for t in tables if code in t.codes]
    if not hits:
        print(f"0x{code:02X}: no está en ninguna tabla ({', '.join(t.title for t in tables)}).")
    for h in hits:
        print(f"[{h.table.title}]  {h.line()}")
    if len(hits) > 1:
        print("Ojo: el significado depende de la familia; usá -m MODELO o --table.")


def cmd_reset_waste(args):
    p = pick_printer(args)
    name, m = model_for(args, p)
    problem = service.reset_problem(m)
    if problem:
        sys.exit(f"{name}: {problem}")
    if "verified" not in m:
        print(f"AVISO: {name} no fue probado por nosotros; datos de la comunidad. Usá --dry-run primero.")
    procs = service.epson_processes()
    if procs:
        print("AVISO: programas de Epson abiertos (pueden cortar la comunicación): "
              + ", ".join(sorted({p.name for p in procs})))
    with open_transport(p) as t, EpsonCtrl(t) as e:
        st = e.status()
        if st.error and "waste" not in st.error.lower():
            print(f"AVISO: el error actual ({st.error}) NO es de almohadillas; el reset no lo va a resolver.")
        print("Leyendo valores actuales y haciendo backup...")
        end = int(args.backup_end, 0) if args.backup_end else None
        rp = service.prepare_reset(e, name, m, full_backup=not args.no_full_backup, end=end)
        print(f"{name}  serie {rp.serial}  estado: {st.state} / {st.error or '-'}")
        print("\nDirección   actual -> nuevo")
        for a, old, new, note in rp.changes:
            mark = "  *" if old != new else ""
            print(f"  0x{a:04X}    0x{old:02X} -> 0x{new:02X}{mark}  {note}".rstrip())
        print(f"\nValores anteriores: {rp.restore_file}")
        if rp.eeprom_file:
            print(f"Backup completo:    {rp.eeprom_file}")
        if args.dry_run:
            print("\nSimulacro (--dry-run): no se escribió nada.")
            return
        if not rp.pending:
            print("\nNo hay nada que cambiar.")
            return
        if not args.yes and input("\n¿Escribir? Escribí SI para confirmar: ").strip().upper() != "SI":
            print("Cancelado, no se escribió nada.")
            return
        service.apply_reset(e, rp, log=lambda s: print("  " + s))
    print("\nReset completo. Apagá y prendé la impresora.")


def cmd_eeprom_restore(args):
    p = pick_printer(args)
    name, m = model_for(args, p)
    with open_transport(p) as t, EpsonCtrl(t) as e:
        service.restore(e, name, m, Path(args.file), log=lambda s: print("  " + s))


def cmd_models(args):
    for name in sorted(models.MODELS):
        m = models.MODELS[name]
        reset = "reset" if "waste_reset" in m and "write_key" in m and not m.get("waste_reset_error") else "solo lectura"
        ok = " [verificado: " + ", ".join(m["verified"]) + "]" if m.get("verified") else ""
        al = ", ".join(m.get("aliases", []))
        print(f"{name:<22} {reset:<13}{ok} {('(' + al + ')') if al else ''}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="epson_tool", description="Herramienta USB para impresoras Epson")
    ap.add_argument("--version", action="version", version=f"epson_tool {__version__}")
    ap.add_argument("-v", "--verbose", action="store_true", help="muestra el tráfico USB en hex")
    ap.add_argument("-d", "--device", type=int, help="índice de impresora (ver `list`)")
    ap.add_argument("-m", "--model", help="modelo a usar en lugar del detectado (ej. L3150)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="lista impresoras USB").set_defaults(fn=cmd_list)
    sub.add_parser("info", help="Device ID y firmware").set_defaults(fn=cmd_info)
    sub.add_parser("status", help="estado, errores y tintas").set_defaults(fn=cmd_status)
    sub.add_parser("clean", help="limpieza de cabezal").set_defaults(fn=cmd_clean)
    sub.add_parser("nozzle", help="imprime test de inyectores").set_defaults(fn=cmd_nozzle)
    r = sub.add_parser("eeprom-read", help="lee direcciones de EEPROM")
    r.add_argument("addr", nargs="+")
    r.add_argument("--rk", help="read key manual, ej. 151,7")
    r.set_defaults(fn=cmd_eeprom_read)
    d = sub.add_parser("eeprom-dump", help="backup de un rango de EEPROM a archivo")
    d.add_argument("--start", default="0")
    d.add_argument("--end", default="0xFF")
    d.add_argument("--out")
    d.add_argument("--rk")
    d.set_defaults(fn=cmd_eeprom_dump)
    sub.add_parser("waste", help="lee contadores de almohadillas").set_defaults(fn=cmd_waste)
    rw = sub.add_parser("reset-waste", help="resetea contadores de almohadillas (con backup)")
    rw.add_argument("--dry-run", action="store_true", help="hace backup y muestra el plan, sin escribir")
    rw.add_argument("--yes", action="store_true", help="no pedir confirmación")
    rw.add_argument("--no-full-backup", action="store_true", help="solo guarda las direcciones que cambia")
    rw.add_argument("--backup-end", help="última dirección del backup completo (por defecto, según el modelo)")
    rw.set_defaults(fn=cmd_reset_waste)
    rs = sub.add_parser("eeprom-restore", help="restaura un *_restore.json")
    rs.add_argument("file")
    rs.set_defaults(fn=cmd_eeprom_restore)
    sub.add_parser("models", help="modelos soportados").set_defaults(fn=cmd_models)
    sub.add_parser("diag", help="errores fatales guardados y estadísticas de uso").set_defaults(fn=cmd_diag)
    er = sub.add_parser("error", help="explica un código de error fatal, ej. `error 0x89 -m L220`")
    er.add_argument("code", help="código en hexadecimal (0x89, 89, 0021)")
    er.add_argument("--table", choices=sorted(fatal_errors.TABLES), help="tabla a usar")
    er.set_defaults(fn=cmd_error)
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING,
                        format="%(name)s %(message)s")
    args.fn(args)


if __name__ == "__main__":
    main()
