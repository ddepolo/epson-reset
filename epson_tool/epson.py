"""Comandos Epson sobre USB.

- Comandos de control ("st", "di", "vi", "||" EEPROM) van por el canal D4 EPSON-CTRL.
  Formato: 2 letras + longitud (2 bytes little-endian) + payload.
- Limpieza y test de inyectores son comandos de "modo remoto" (ESC ( R ... REMOTE1) que se
  mandan como un trabajo crudo, FUERA de modo D4 (como hace gutenprint escputil).
"""
from __future__ import annotations

import logging
import re
import struct
import time
from dataclasses import dataclass, field

from .d4 import D4, Channel, D4Error

log = logging.getLogger("epson")

# --- modo remoto (trabajo crudo) -------------------------------------------
EXIT_PACKET_MODE = b"\x00\x00\x00\x1b\x01@EJL 1284.4\n@EJL     \n\x1b@"
REMOTE_START = b"\x1b@\x1b(R\x08\x00\x00REMOTE1"
REMOTE_END = b"\x1b\x00\x00\x00\x1b\x00"
JOB_END = b"\x0c\x1b\x00\x1b\x00"


def remote_cmd(name: str, *args: int) -> bytes:
    return name.encode("ascii") + struct.pack("<H", len(args)) + bytes(args)


def remote_job(*cmds: bytes) -> bytes:
    return EXIT_PACKET_MODE + REMOTE_START + b"".join(cmds) + REMOTE_END + JOB_END


def job_head_cleaning(group: int = 0) -> bytes:
    """Limpieza estándar. group 0 = todos los colores."""
    return remote_job(remote_cmd("CH", 0, group))


def job_nozzle_check() -> bytes:
    """Imprime el patrón de test de inyectores (secuencia de escputil)."""
    return remote_job(remote_cmd("VI", 0, 0), remote_cmd("NC", 0, 0x10), remote_cmd("NC", 0, 0))


# --- comandos de control ----------------------------------------------------
def ctrl_cmd(name: str, payload: bytes | int) -> bytes:
    if isinstance(payload, int):
        payload = bytes([payload])
    return name.encode("ascii") + struct.pack("<H", len(payload)) + payload


def eeprom_read_cmd(read_key: tuple[int, int], addr: int) -> bytes:
    a = ord("A")
    payload = bytes([read_key[0], read_key[1], a, ~a & 0xFF, ((a >> 1) & 0x7F) | ((a << 7) & 0x80),
                     addr & 0xFF, addr >> 8])
    return ctrl_cmd("||", payload)


def eeprom_write_cmd(read_key: tuple[int, int], write_key: bytes, addr: int, value: int) -> bytes:
    """Escritura: rk + 'B' ~'B' rot('B') + dirección LE + valor + write_key con cada byte +1."""
    b = ord("B")
    payload = bytes([read_key[0], read_key[1], b, ~b & 0xFF, ((b >> 1) & 0x7F) | ((b << 7) & 0x80),
                     addr & 0xFF, addr >> 8, value & 0xFF])
    payload += bytes(0 if k == 0 else k + 1 for k in write_key)
    return ctrl_cmd("||", payload)


_EE_RE = re.compile(rb"EE:([0-9A-Fa-f]{4})([0-9A-Fa-f]{2})")


def parse_eeprom_reply(reply: bytes, addr: int) -> int:
    m = _EE_RE.search(reply)
    if not m:
        if b":NA;" in reply:
            raise PermissionError(f"La impresora rechazó la lectura (read key incorrecta?): {reply!r}")
        raise ValueError(f"Respuesta EEPROM no reconocida: {reply!r}")
    got = int(m.group(1), 16)
    if got != addr:
        raise ValueError(f"La impresora respondió la dirección 0x{got:04X}, se pidió 0x{addr:04X}")
    return int(m.group(2), 16)


# --- parser de estado (@BDC ST2) ------------------------------------------------
STATUS = {0x00: "Error", 0x01: "Autoimpresión", 0x02: "Ocupada", 0x03: "Esperando", 0x04: "Lista",
          0x05: "Pausada", 0x07: "Limpiando", 0x08: "Envío de fábrica", 0x0A: "Apagándose",
          0x0F: "Test de inyectores", 0x11: "Cargando tinta"}
ERRORS = {0x00: "Error fatal", 0x01: "Error de interfaz", 0x02: "Tapa abierta", 0x04: "Atasco de papel",
          0x05: "Sin tinta", 0x06: "Sin papel", 0x0C: "Tamaño de papel", 0x10: "Almohadillas llenas (waste overflow)",
          0x11: "Esperando", 0x12: "Doble alimentación", 0x1A: "Cartucho/tapa abierta",
          0x41: "Pedido de mantenimiento", 0x47: "Error de papel", 0x4A: "Caja de mantenimiento casi llena"}
INK_COLORS = {0x00: "Negro", 0x01: "Cian", 0x02: "Magenta", 0x03: "Amarillo", 0x04: "Cian claro",
              0x05: "Magenta claro", 0x06: "Amarillo oscuro", 0x07: "Gris", 0x08: "Negro claro",
              0x09: "Rojo", 0x0A: "Azul", 0x0B: "Negro mate", 0x0C: "Gris claro", 0x0D: "Naranja"}


@dataclass
class Status:
    raw: bytes
    state: str = "?"
    error: str | None = None
    inks: list[tuple[str, int]] = field(default_factory=list)  # (color, nivel crudo)
    maintenance_box: list[str] = field(default_factory=list)
    serial: str | None = None
    unknown: dict[int, bytes] = field(default_factory=dict)


def parse_status(data: bytes) -> Status:
    i = data.find(b"BDC ST2\r\n")
    if i < 0:
        raise ValueError(f"No es una respuesta ST2: {data[:40]!r}")
    p = i + len(b"BDC ST2\r\n")
    ln = int.from_bytes(data[p:p + 2], "little")
    body = data[p + 2:p + 2 + ln]
    st = Status(raw=data)
    j = 0
    while j + 2 <= len(body):
        ftype, flen = body[j], body[j + 1]
        item = body[j + 2:j + 2 + flen]
        j += 2 + flen
        if ftype == 0x01 and item:
            st.state = STATUS.get(item[0], f"0x{item[0]:02X}")
        elif ftype == 0x02 and item:
            st.error = ERRORS.get(item[0], f"código 0x{item[0]:02X}")
        elif ftype == 0x0F and item:
            step, k = item[0], 1
            while step and k + 2 < len(item):
                st.inks.append((INK_COLORS.get(item[k + 1], f"0x{item[k + 1]:02X}"), item[k + 2]))
                k += step
        elif ftype == 0x37 and item:
            nb = item[0]
            names = {0: "no llena", 1: "casi llena", 2: "llena"}
            for k in range(1, len(item), nb):
                st.maintenance_box.append(names.get(item[k], f"0x{item[k]:02X}"))
        elif ftype == 0x1F:
            st.serial = item.decode("ascii", "replace").strip("\x00 ")
        else:
            st.unknown[ftype] = item
    return st


# --- sesión de control ----------------------------------------------------------
class EpsonCtrl:
    """Sesión D4 con el canal EPSON-CTRL abierto. Usar con `with`."""

    RETRIES = 3  # intentos por operación; entre intentos se rearma la sesión D4

    def __init__(self, transport):
        self.t = transport
        self.d4 = D4(transport)
        self.ch: Channel | None = None
        self.reconnects = 0

    def _open(self) -> None:
        self.t.drain()
        self.d4.reset_state()
        self.d4.enter()
        self.d4.init()
        self.ch = Channel(self.d4, "EPSON-CTRL")

    def _close(self) -> None:
        if self.ch:
            self.ch.close()
            self.ch = None
        self.d4.exit()

    def reconnect(self) -> None:
        """Rearma la sesión: Exit de D4, descarta lo pendiente y vuelve a entrar (como gutenprint)."""
        self.reconnects += 1
        log.warning("Sin respuesta de la impresora: rearmando la sesión D4 (reintento %d)", self.reconnects)
        try:
            self._close()
        except (D4Error, TimeoutError, OSError) as e:
            log.debug("Cierre durante reconexión: %s", e)
        time.sleep(0.5)
        self._open()

    def _retry(self, fn):
        for attempt in range(self.RETRIES):
            try:
                return fn()
            except (TimeoutError, D4Error) as e:
                if attempt == self.RETRIES - 1:
                    raise
                log.warning("%s", e)
                self.reconnect()

    def __enter__(self):
        try:
            self._open()
        except (TimeoutError, D4Error) as e:
            # la impresora pudo quedar en modo D4 de una sesión anterior cortada: salir y reintentar
            log.warning("Apertura de sesión: %s; reintentando", e)
            self.reconnect()
        return self

    def __exit__(self, *exc):
        try:
            self._close()
        except (D4Error, TimeoutError, OSError) as e:
            log.debug("Cierre: %s", e)

    def cmd(self, name: str, payload: bytes | int, expect: bytes | None = None) -> bytes:
        tag = expect or name.encode()
        return self._retry(lambda: self.ch.request(
            ctrl_cmd(name, payload), accept=lambda b: tag in b[:16] or name.encode() in b[:4]))

    def device_id(self) -> str:
        r = self.cmd("di", 1, b"@EJL ID")
        return r.decode("ascii", "replace").replace("@EJL ID", "").strip(" \r\n\x0c")

    def firmware(self) -> str:
        r = self.cmd("vi", 0, b"vi:")
        m = re.search(rb"vi:00:([^;]+)", r)
        return m.group(1).decode("ascii", "replace") if m else r.decode("ascii", "replace")

    def status(self) -> Status:
        return parse_status(self.cmd("st", 1, b"@BDC ST"))

    def eeprom_read(self, read_key: tuple[int, int], addr: int) -> int:
        # solo se acepta la respuesta de ESTA dirección: tras un reintento puede llegar tarde la de otra
        tag = b"EE:%04X" % addr

        def accept(b: bytes) -> bool:
            return tag in b.upper() or b":NA;" in b

        reply = self._retry(lambda: self.ch.request(eeprom_read_cmd(read_key, addr), accept=accept))
        return parse_eeprom_reply(reply, addr)

    def eeprom_write(self, read_key: tuple[int, int], write_key: bytes, addr: int, value: int,
                     verify: bool = True) -> None:
        """Escribe un byte y lo relee. Lanza excepción si la impresora lo rechaza o no queda grabado.

        Reintentar una escritura es seguro: vuelve a grabar el mismo valor en la misma dirección.
        """
        reply = self._retry(lambda: self.ch.request(eeprom_write_cmd(read_key, write_key, addr, value),
                                                    accept=lambda b: b"||:" in b or b":NA;" in b))
        if b":OK;" not in reply:
            raise PermissionError(f"Escritura rechazada en 0x{addr:04X} (write key incorrecta?): {reply!r}")
        if verify:
            got = self.eeprom_read(read_key, addr)
            if got != value:
                raise IOError(f"Escritura no grabada en 0x{addr:04X}: lee 0x{got:02X}, se esperaba 0x{value:02X}")

    def eeprom_read_many(self, read_key: tuple[int, int], addrs) -> dict[int, int]:
        return {a: self.eeprom_read(read_key, a) for a in addrs}


def send_raw_job(transport, job: bytes) -> None:
    """Envía un trabajo crudo (limpieza / test). La impresora no debe estar en modo D4."""
    transport.drain()
    transport.write(job, timeout=10.0)


__all__ = ["EpsonCtrl", "Status", "parse_status", "job_head_cleaning", "job_nozzle_check",
           "send_raw_job", "eeprom_read_cmd", "parse_eeprom_reply", "D4Error"]
