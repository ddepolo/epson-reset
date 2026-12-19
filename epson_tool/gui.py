"""Interfaz gráfica (tkinter). Ejecutar: python -m epson_tool.gui"""
from __future__ import annotations

import logging
import os
import queue
import threading
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import __version__, fatal_errors, models, service
from .epson import EpsonCtrl, job_head_cleaning, job_nozzle_check, send_raw_job

log = logging.getLogger("epson.gui")

INK_COLORS = {"Negro": "#222222", "Cian": "#00a0e0", "Magenta": "#e0007a", "Amarillo": "#f0d000",
              "Cian claro": "#7fd4f5", "Magenta claro": "#f58fc4", "Gris": "#888888"}


def confirm_dialog(parent, title: str, text: str, check: str, ok: str) -> bool:
    """Confirmación que no se acepta por accidente: el botón queda desactivado hasta tildar la
    casilla, el foco arranca en Cancelar y Enter/Escape cancelan."""
    d = tk.Toplevel(parent)
    d.title(title)
    d.transient(parent)
    d.resizable(False, False)
    result = {"ok": False}
    frm = ttk.Frame(d, padding=14)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text=text, justify="left", font=("Consolas", 9)).pack(anchor="w")
    var = tk.BooleanVar(value=False)
    btns = ttk.Frame(frm)

    def close(accept: bool):
        result["ok"] = accept and var.get()
        d.destroy()
    ok_btn = ttk.Button(btns, text=ok, state="disabled", command=lambda: close(True))
    cancel = ttk.Button(btns, text="Cancelar", command=lambda: close(False))
    ttk.Checkbutton(frm, text=check, variable=var,
                    command=lambda: ok_btn.configure(state="normal" if var.get() else "disabled")
                    ).pack(anchor="w", pady=(12, 8))
    btns.pack(fill="x")
    cancel.pack(side="right")
    ok_btn.pack(side="right", padx=(0, 8))
    d.bind("<Escape>", lambda _: close(False))
    d.bind("<Return>", lambda _: close(False))
    d.protocol("WM_DELETE_WINDOW", lambda: close(False))
    d.update_idletasks()
    x = parent.winfo_rootx() + (parent.winfo_width() - d.winfo_width()) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - d.winfo_height()) // 3
    d.geometry(f"+{max(x, 0)}+{max(y, 0)}")
    cancel.focus_set()
    d.grab_set()
    parent.wait_window(d)
    return result["ok"]


class TrafficLog(logging.Handler):
    """Guarda en memoria las últimas líneas de tráfico USB/D4; los avisos van también a la ventana."""

    def __init__(self, app: "App", size: int = 800):
        super().__init__(level=logging.DEBUG)
        from collections import deque
        self.app = app
        self.lines = deque(maxlen=size)
        self.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d %(name)s %(message)s", "%H:%M:%S"))

    def emit(self, record):
        self.lines.append(self.format(record))
        if record.levelno >= logging.WARNING:
            self.app.write("Aviso: " + record.getMessage())

    def dump(self, error: str) -> Path:
        import datetime
        f = service.backup_dir() / f"error_{datetime.datetime.now():%Y%m%d-%H%M%S}.log"
        p = self.app.printer
        head = [f"Error: {error}", f"Impresora: {p.model if p else '-'}  {p.device_id if p else ''}", ""]
        f.write_text("\n".join(head + list(self.lines)), encoding="utf8")
        return f


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.traffic = TrafficLog(self)
        lg = logging.getLogger("epson")
        lg.setLevel(logging.DEBUG)
        lg.addHandler(self.traffic)
        lg.propagate = False
        self.title(f"Epson Tool {__version__}")
        self.geometry("880x640")
        self.minsize(760, 560)
        self.printers = []
        self.busy = False
        self._ui_queue: queue.Queue = queue.Queue()
        self._build()
        self.after(50, self._drain_ui_queue)
        self.after(100, self.find_printers)

    # ------------------------------------------------------------------ UI
    def _build(self):
        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Title.TLabel", font=("Segoe UI", 11, "bold"))
        style.configure("Big.TLabel", font=("Segoe UI", 10))

        top = ttk.Frame(self, padding=(10, 10, 10, 4))
        top.pack(fill="x")
        ttk.Label(top, text="Impresora:").pack(side="left")
        self.cb = ttk.Combobox(top, state="readonly", width=60)
        self.cb.pack(side="left", padx=6)
        self.cb.bind("<<ComboboxSelected>>", lambda e: self.on_select())
        ttk.Button(top, text="Buscar", command=self.find_printers).pack(side="left")
        self.model_lbl = ttk.Label(self, text="", padding=(12, 0), foreground="#555")
        self.model_lbl.pack(fill="x")

        body = ttk.Frame(self, padding=10)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)

        # --- estado + almohadillas
        info = ttk.Frame(body)
        info.grid(row=0, column=0, sticky="nsew")
        info.columnconfigure(0, weight=1)
        info.columnconfigure(1, weight=1)

        st = ttk.LabelFrame(info, text="Estado", padding=8)
        st.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        self.vars = {k: tk.StringVar(value="-") for k in ("estado", "error", "serie", "firmware")}
        for i, (k, label) in enumerate((("estado", "Estado"), ("error", "Error"),
                                        ("serie", "Serie"), ("firmware", "Firmware"))):
            ttk.Label(st, text=label + ":").grid(row=i, column=0, sticky="w")
            ttk.Label(st, textvariable=self.vars[k], style="Big.TLabel").grid(row=i, column=1, sticky="w", padx=6)
        self.ink_frame = ttk.Frame(st)
        self.ink_frame.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 0))

        wf = ttk.LabelFrame(info, text="Almohadillas (waste ink)", padding=8)
        wf.grid(row=0, column=1, sticky="nsew")
        self.waste_frame = wf

        # --- botones
        btns = ttk.Frame(body, padding=(10, 0, 0, 0))
        btns.grid(row=0, column=1, rowspan=2, sticky="ns")
        self.buttons = []
        for text, cmd in (("Actualizar", self.refresh),
                          ("Test de inyectores", self.nozzle),
                          ("Limpieza de cabezal", self.clean),
                          ("Reset almohadillas…", self.reset_waste),
                          ("Diagnóstico", self.diag),
                          ("Buscar código de error…", self.lookup_error),
                          ("Backup EEPROM", self.backup),
                          ("Restaurar backup…", self.restore),
                          ("Carpeta de backups", self.open_backups)):
            b = ttk.Button(btns, text=text, command=cmd, width=22)
            b.pack(fill="x", pady=3)
            self.buttons.append(b)

        # --- registro
        lf = ttk.LabelFrame(body, text="Registro", padding=4)
        lf.grid(row=1, column=0, sticky="nsew", pady=(10, 0))
        lf.rowconfigure(0, weight=1)
        lf.columnconfigure(0, weight=1)
        self.text = tk.Text(lf, height=12, wrap="word", font=("Consolas", 9), state="disabled")
        self.text.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(lf, command=self.text.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.text["yscrollcommand"] = sb.set

        bottom = ttk.Frame(self, padding=(10, 0, 10, 8))
        bottom.pack(fill="x")
        self.status = ttk.Label(bottom, text="")
        self.status.pack(side="left")
        self.progress = ttk.Progressbar(bottom, length=220, mode="determinate")
        self.progress.pack(side="right")

    # ------------------------------------------------------------ helpers
    def ui(self, fn, *a):
        """Ejecuta fn en el hilo de la interfaz."""
        self._ui_queue.put((fn, a))

    def _drain_ui_queue(self):
        try:
            while True:
                fn, a = self._ui_queue.get_nowait()
                fn(*a)
        except queue.Empty:
            pass
        self.after(50, self._drain_ui_queue)

    def write(self, msg: str):
        def _w():
            self.text["state"] = "normal"
            self.text.insert("end", msg + "\n")
            self.text.see("end")
            self.text["state"] = "disabled"
        self.ui(_w)

    def set_busy(self, busy: bool, msg: str = ""):
        def _s():
            self.busy = busy
            for b in self.buttons:
                b["state"] = "disabled" if busy else "normal"
            self.status["text"] = msg
            if not busy:
                self.progress["value"] = 0
            self.config(cursor="watch" if busy else "")
        self.ui(_s)

    def set_progress(self, done: int, total: int):
        self.ui(lambda: self.progress.configure(maximum=total, value=done))

    def run(self, msg: str, work, done=None):
        """Corre work() en un hilo; done(resultado) vuelve al hilo de la interfaz."""
        if self.busy:
            return
        self.set_busy(True, msg)

        def target():
            # se libera la interfaz ANTES de llamar a done, así done puede lanzar otra operación
            try:
                res = work()
            except Exception as ex:  # noqa: BLE001
                log.debug(traceback.format_exc())
                self.write(f"ERROR: {ex}")
                try:
                    f = self.traffic.dump(f"{ex}\n{traceback.format_exc()}")
                    self.write(f"Detalle del tráfico USB guardado en: {f}")
                except OSError:
                    pass
                self.set_busy(False, "")
                self.ui(messagebox.showerror, "Error", str(ex))
                return
            self.set_busy(False, "")
            if done:
                self.ui(done, res)
        threading.Thread(target=target, daemon=True).start()

    @property
    def printer(self):
        i = self.cb.current()
        return self.printers[i] if 0 <= i < len(self.printers) else None

    def model(self):
        p = self.printer
        return models.find_model(p.model) if p else None

    def session(self):
        from .transport import UsbPrintTransport
        p = self.printer
        if not p:
            raise RuntimeError("No hay impresora seleccionada")
        t = UsbPrintTransport(p.path)
        return t, EpsonCtrl(t)

    def need_model(self):
        found = self.model()
        if not found:
            raise RuntimeError(f"El modelo '{self.printer.model}' no está en la base de modelos")
        return found

    # ------------------------------------------------------------ acciones
    def find_printers(self):
        def work():
            from .transport import list_printers
            return [p for p in list_printers() if "EPSON" in p.manufacturer.upper()]

        def done(ps):
            self.printers = ps
            self.cb["values"] = [f"{p.model}" for p in ps]
            if ps:
                self.cb.current(0)
                self.write(f"Encontradas {len(ps)} impresora(s) Epson USB.")
                self.on_select()
            else:
                self.cb.set("")
                self.model_lbl["text"] = "No hay impresoras Epson conectadas por USB."
                self.write("No hay impresoras Epson conectadas por USB.")
        self.run("Buscando impresoras…", work, done)

    def on_select(self):
        found = self.model()
        if found:
            name, m = found
            src = m.get("source", "")
            ver = "  ·  verificado" if m.get("verified") else "  ·  sin verificar (datos de la comunidad)"
            reset = "" if not service.reset_problem(m) else "  ·  sin reset"
            self.model_lbl["text"] = f"Datos de modelo: {name} ({src}){ver}{reset}"
        else:
            self.model_lbl["text"] = "Modelo sin datos en la base: solo estado, test y limpieza."
        self.refresh()

    def refresh(self):
        found = self.model()

        def work():
            t, e = self.session()
            with t, e:
                st = e.status()
                fw = e.firmware()
                serial, waste = "", []
                if found:
                    serial = service.read_serial(e, found[1])
                    waste = service.read_waste(e, found[1])
            return st, fw, serial or (st.serial or ""), waste

        self.run("Leyendo estado…", work, self.show_status)

    def show_status(self, res):
        st, fw, serial, waste = res
        self.vars["estado"].set(st.state)
        self.vars["error"].set(st.error or "-")
        self.vars["serie"].set(serial or "-")
        self.vars["firmware"].set(fw)
        for w in self.ink_frame.winfo_children():
            w.destroy()
        for i, (color, lvl) in enumerate(st.inks):
            ttk.Label(self.ink_frame, text=color).grid(row=i, column=0, sticky="w")
            c = tk.Canvas(self.ink_frame, width=160, height=12, highlightthickness=1, highlightbackground="#bbb")
            c.grid(row=i, column=1, padx=6, pady=1)
            c.create_rectangle(0, 0, int(160 * min(lvl, 100) / 100), 12,
                               fill=INK_COLORS.get(color, "#666"), width=0)
            ttk.Label(self.ink_frame, text=f"{lvl}%").grid(row=i, column=2, sticky="w")
        for w in self.waste_frame.winfo_children():
            w.destroy()
        if not waste:
            ttk.Label(self.waste_frame, text="Sin datos para este modelo").pack(anchor="w")
        for r in waste:
            row = ttk.Frame(self.waste_frame)
            row.pack(fill="x", pady=2)
            ttk.Label(row, text=r.label, width=14).pack(side="left")
            if r.percent is not None:
                pb = ttk.Progressbar(row, length=150, maximum=100, value=min(r.percent, 100))
                pb.pack(side="left", padx=4)
                ttk.Label(row, text=f"{r.percent:.1f} %").pack(side="left")
            else:
                ttk.Label(row, text=f"{r.value} (crudo)").pack(side="left")
        self.write(f"Estado: {st.state}  ·  Error: {st.error or '-'}  ·  " +
                   "  ".join(f"{r.label}: {r.percent:.1f}%" if r.percent is not None else f"{r.label}: {r.value}"
                             for r in waste))

    def nozzle(self):
        if not messagebox.askokcancel("Test de inyectores", "Cargá una hoja A4 en la impresora.\n\n¿Imprimir el test?"):
            return

        def work():
            from .transport import UsbPrintTransport
            with UsbPrintTransport(self.printer.path) as t:
                send_raw_job(t, job_nozzle_check())
        self.run("Enviando test…", work, lambda _: self.write("Test de inyectores enviado."))

    def clean(self):
        if not messagebox.askokcancel("Limpieza de cabezal",
                                      "La limpieza consume tinta y suma al contador de almohadillas.\n\n¿Continuar?"):
            return

        def work():
            from .transport import UsbPrintTransport
            with UsbPrintTransport(self.printer.path) as t:
                send_raw_job(t, job_head_cleaning())
        self.run("Enviando limpieza…", work,
                 lambda _: self.write("Limpieza enviada. Esperá a que la impresora termine (luz fija)."))

    def diag(self):
        def work():
            name, m = self.need_model()
            t, e = self.session()
            with t, e:
                return name, service.read_fatal_errors(e, m), service.read_stats(e, m)

        def done(res):
            name, fatal, stats = res
            self.write(f"--- Diagnóstico {name}")
            table = fatal_errors.table_for(name)
            if fatal:
                self.write("Últimos errores fatales (más reciente primero):")
                for x in fatal:
                    self.write("  " + fatal_errors.explain(x, table).line())
                if table:
                    self.write(f"  (tabla {table.title}: {table.source})")
            else:
                self.write("  Este modelo no tiene en la base las direcciones del historial de errores "
                           "fatales. Si ves el código en otro programa, usá «Buscar código de error».")
            for k, v in stats.items():
                self.write(f"  {k}: {v}")
        self.run("Leyendo diagnóstico…", work, done)

    def lookup_error(self):
        """Explica un código de error fatal visto en otro lado (Adjustment Program u otro programa)."""
        s = simpledialog.askstring("Buscar código de error",
                                   "Código de error fatal en hexadecimal (ej. 0x89, 89, 0021):", parent=self)
        if not s:
            return
        try:
            code = fatal_errors.parse_code(s)
        except ValueError:
            messagebox.showerror("Código", f"«{s}» no es un número hexadecimal.")
            return
        found = self.model()
        table = fatal_errors.table_for(found[0]) if found else None
        hits = [fatal_errors.explain(code, table)] if table and code in table.codes else fatal_errors.search(code)
        self.write(f"--- Código 0x{code:02X}")
        if not hits:
            self.write("  No está en ninguna tabla (" +
                       ", ".join(t.title for t in fatal_errors.TABLES.values()) + ").")
        for h in hits:
            self.write(f"  [{h.table.title}]  {h.line()}")
        if len(hits) > 1:
            self.write("  Ojo: el significado depende de la familia de la impresora.")

    def backup(self):
        def work():
            name, m = self.need_model()
            t, e = self.session()
            with t, e:
                serial = service.read_serial(e, m)
                end = service.backup_end(m)
                rk = tuple(m["read_key"])
                data = bytearray()
                for a in range(end + 1):
                    data.append(e.eeprom_read(rk, a))
                    if a % 32 == 31:
                        self.set_progress(a + 1, end + 1)
            import datetime
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            f = service.backup_dir() / f"{name}_{serial or 'sin-serie'}_{stamp}_eeprom.bin"
            f.write_bytes(data)
            return f
        self.guard_epson(lambda: self.run("Backup de EEPROM…", work, lambda f: self.write(f"Backup guardado: {f}")))

    def guard_epson(self, action):
        """Antes de una operación larga: si hay programas de Epson abiertos, ofrecer cerrarlos."""
        def done(procs):
            if procs:
                names = ", ".join(sorted({p.name for p in procs}))
                self.write(f"Programas de Epson abiertos: {names}")
                ans = messagebox.askyesnocancel(
                    "Programas de Epson abiertos",
                    f"Están abiertos estos programas de Epson:\n\n{names}\n\n"
                    "Pueden hablarle a la impresora en medio de la operación y cortarla.\n\n"
                    "Sí: cerrarlos ahora (vuelven a abrirse al reiniciar la PC)\n"
                    "No: seguir igual\nCancelar: no hacer nada", icon="warning")
                if ans is None:
                    return
                if ans:
                    failed = service.stop_processes(procs)
                    self.write("Cerrados." if not failed else f"No se pudieron cerrar: {', '.join(failed)}")
            action()
        self.run("Buscando programas de Epson…", service.epson_processes, done)

    def reset_waste(self):
        try:
            name, m = self.need_model()
        except RuntimeError as ex:
            messagebox.showerror("Reset", str(ex))
            return
        problem = service.reset_problem(m)
        if problem:
            messagebox.showerror("Reset", f"{name}: {problem}")
            return
        if not messagebox.askokcancel(
                "Reset de almohadillas",
                f"¿Iniciar el reset de almohadillas de {self.printer.model}?\n\n"
                "Primero se hace un backup (no escribe nada) y después se pide confirmar.",
                icon="warning", default="cancel"):
            return

        def work():
            t, e = self.session()
            with t, e:
                st = e.status()
                self.write("Haciendo backup antes del reset…")
                rp = service.prepare_reset(e, name, m, progress=self.set_progress)
            return st, rp

        self.guard_epson(lambda: self.run("Preparando reset (backup)…", work, self._confirm_reset))

    def _confirm_reset(self, res):
        st, rp = res
        self.write(f"Backup: {rp.restore_file.name}" + (f", {rp.eeprom_file.name}" if rp.eeprom_file else ""))
        if not rp.pending:
            messagebox.showinfo("Reset", "Los contadores ya están en cero. No hay nada que cambiar.")
            return
        lines = [f"Modelo: {rp.name}   Serie: {rp.serial or '-'}", ""]
        if "verified" not in rp.model:
            lines += ["⚠ Modelo no probado por nosotros (datos de la comunidad).", ""]
        if st.error and "waste" not in st.error.lower():
            lines += [f"⚠ El error actual es «{st.error}»: NO es de almohadillas,", "   el reset no lo va a resolver.", ""]
        lines.append(f"Se van a escribir {len(rp.pending)} byte(s):")
        lines += [f"   0x{a:04X}:  0x{o:02X} → 0x{n:02X}  {note}" for a, o, n, note in rp.pending]
        lines += ["", "Backup guardado."]
        if not confirm_dialog(self, "Confirmar reset de almohadillas", "\n".join(lines),
                              check="Entiendo: escribir en la EEPROM de la impresora", ok="Escribir"):
            self.write("Reset cancelado: no se escribió nada.")
            return

        def work():
            t, e = self.session()
            with t, e:
                service.apply_reset(e, rp, log=self.write)

        def done(_):
            self.write("Reset completo. Apagá y prendé la impresora.")
            messagebox.showinfo("Reset", "Reset completo y verificado.\n\nApagá y prendé la impresora.")
            self.refresh()
        self.run("Escribiendo…", work, done)

    def restore(self):
        f = filedialog.askopenfilename(title="Archivo de restauración", initialdir=service.backup_dir(),
                                       filetypes=[("Restauración", "*_restore.json")])
        if not f:
            return
        if not messagebox.askyesno("Restaurar", f"¿Escribir en la impresora los valores de\n{Path(f).name}?"):
            return

        def work():
            name, m = self.need_model()
            t, e = self.session()
            with t, e:
                service.restore(e, name, m, Path(f), log=self.write)
        self.guard_epson(lambda: self.run("Restaurando…", work,
                                          lambda _: (self.write("Restauración completa."), self.refresh())))

    def open_backups(self):
        os.startfile(service.backup_dir())  # noqa: S606 - abre el Explorador de Windows


def main():
    logging.basicConfig(level=logging.WARNING)
    try:  # nitidez en pantallas con escalado (125 %, 150 %...)
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    App().mainloop()


if __name__ == "__main__":
    main()
