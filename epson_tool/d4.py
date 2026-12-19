"""IEEE 1284.4 ("D4" / DOT4), tal como lo usan las impresoras Epson.

Basado byte a byte en gutenprint src/escputil/d4lib.c.

Paquete: psid(1) ssid(1) length(2, big-endian, incluye cabecera) credit(1) control(1) + payload.
Las transacciones van por el socket 0; las respuestas traen el resultado en el byte 7.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, Protocol

log = logging.getLogger("epson.d4")

# 00 00 00 1B 01 "@EJL 1284.4\n@EJL\n@EJL\n"
ENTER_D4 = b"\x00\x00\x00\x1b\x01@EJL 1284.4\n@EJL\n@EJL\n"

CMD_INIT, CMD_OPEN, CMD_CLOSE, CMD_CREDIT, CMD_CREDIT_REQ = 0x00, 0x01, 0x02, 0x03, 0x04
CMD_EXIT, CMD_GET_SOCKET_ID, CMD_ERROR = 0x08, 0x09, 0x7F

RESULT_TEXT = {
    0x01: "falta de recursos", 0x02: "tamaño de paquete inválido", 0x03: "socket inválido",
    0x04: "sin crédito / reintentar", 0x05: "revisión no soportada", 0x06: "canal ya abierto",
    0x07: "canal no abierto", 0x0A: "nombre de servicio desconocido",
}


class Transport(Protocol):
    def write(self, data: bytes, timeout: float = ...) -> None: ...
    def read(self, n: int, timeout: float = ...) -> bytes: ...
    def drain(self, timeout: float = ...) -> bytes: ...


class D4Error(Exception):
    def __init__(self, msg: str, code: int | None = None):
        super().__init__(msg)
        self.code = code


def packet(psid: int, ssid: int, payload: bytes, credit: int = 0, control: int = 0) -> bytes:
    ln = 6 + len(payload)
    return bytes([psid, ssid, ln >> 8, ln & 0xFF, credit, control]) + payload


class D4:
    def __init__(self, t: Transport, timeout: float = 3.0):
        self.t = t
        self.timeout = timeout
        # paquetes de datos que llegaron mientras se esperaba otra cosa, por socket
        self.pending: dict[int, list[tuple[bytes, bytes]]] = {}

    def reset_state(self) -> None:
        self.pending.clear()

    def read_data(self, sock: int, timeout: float | None = None) -> tuple[bytes, bytes]:
        """Siguiente paquete de datos del socket (primero los que quedaron guardados)."""
        q = self.pending.get(sock)
        if q:
            return q.pop(0)
        while True:
            head, body = self.read_packet(timeout)
            if head[0] == sock:
                return head, body
            if head[0] == 0:
                log.debug("Respuesta de control tardía ignorada: %s", body[:4].hex(" "))
            else:
                self.pending.setdefault(head[0], []).append((head, body))

    # --- bajo nivel ------------------------------------------------------
    def read_packet(self, timeout: float | None = None) -> tuple[bytes, bytes]:
        """Devuelve (cabecera de 6 bytes, payload)."""
        timeout = self.timeout if timeout is None else timeout
        head = self.t.read(6, timeout)
        if len(head) < 6:
            raise TimeoutError("La impresora no respondió (cabecera D4)")
        ln = (head[2] << 8) | head[3]
        if ln < 6:
            raise D4Error(f"Longitud D4 inválida: {head.hex(' ')}")
        body = self.t.read(ln - 6, timeout)
        if len(body) < ln - 6:
            raise TimeoutError("Paquete D4 incompleto")
        return head, body

    def transaction(self, cmd: int, args: bytes = b"") -> bytes:
        """Envía un comando por el socket 0 y devuelve el payload de la respuesta (desde el byte de comando)."""
        self.t.write(packet(0, 0, bytes([cmd]) + args, credit=1))
        while True:
            head, body = self.read_packet()
            if head[0] == 0 and head[1] == 0:
                break
            # gutenprint: a veces la respuesta de datos llega antes que la del comando de control
            log.debug("Paquete de datos del socket %d guardado para después", head[0])
            self.pending.setdefault(head[0], []).append((head, body))
        if not body:
            raise D4Error("Respuesta D4 vacía")
        if body[0] == CMD_ERROR:
            raise D4Error(f"Error D4 (0x7F): {body.hex(' ')}")
        if body[0] != (cmd | 0x80):
            raise D4Error(f"Respuesta inesperada 0x{body[0]:02X} a comando 0x{cmd:02X}")
        if len(body) > 1 and body[1] != 0:
            raise D4Error(f"Comando 0x{cmd:02X}: resultado {body[1]} ({RESULT_TEXT.get(body[1], '?')})", body[1])
        return body

    # --- transacciones ---------------------------------------------------
    def enter(self, retries: int = 5) -> None:
        """Pasa la impresora a modo IEEE 1284.4."""
        for _ in range(retries):
            self.t.write(ENTER_D4)
            reply = self.t.read(8, 1.5)
            if any(reply):
                log.debug("Modo D4 aceptado: %s", reply.hex(" "))
                return
            time.sleep(0.2)
        raise D4Error("La impresora no aceptó el modo IEEE 1284.4")

    def init(self) -> None:
        self.transaction(CMD_INIT, b"\x10")

    def exit(self) -> None:
        try:
            self.transaction(CMD_EXIT)
        except (D4Error, TimeoutError) as e:
            log.debug("Exit D4: %s", e)

    def get_socket_id(self, name: str) -> int:
        body = self.transaction(CMD_GET_SOCKET_ID, name.encode("ascii"))
        return body[2]

    def open_channel(self, sock: int, snd: int = 0x0200, rcv: int = 0x0200) -> tuple[int, int]:
        args = bytes([sock, sock, snd >> 8, snd & 0xFF, rcv >> 8, rcv & 0xFF, 0, 0, 0, 0])
        for _ in range(5):
            try:
                body = self.transaction(CMD_OPEN, args)
                return (body[4] << 8) | body[5], (body[6] << 8) | body[7]
            except D4Error as e:
                if e.code == 6:
                    self.close_channel(sock)
                elif e.code == 4:
                    time.sleep(0.2)
                else:
                    raise
        raise D4Error(f"No se pudo abrir el canal {sock}")

    def close_channel(self, sock: int) -> None:
        self.transaction(CMD_CLOSE, bytes([sock, sock, 0]))

    def credit(self, sock: int, n: int = 1) -> None:
        self.transaction(CMD_CREDIT, bytes([sock, sock, n >> 8, n & 0xFF]))

    def credit_request(self, sock: int) -> int:
        body = self.transaction(CMD_CREDIT_REQ, bytes([sock, sock, 0x00, 0x80, 0xFF, 0xFF]))
        return (body[4] << 8) | body[5]


class Channel:
    """Canal D4 abierto (p. ej. EPSON-CTRL) con control de créditos."""

    def __init__(self, d4: D4, name: str):
        self.d4 = d4
        self.name = name
        self.sock = d4.get_socket_id(name)
        self.snd_size, self.rcv_size = d4.open_channel(self.sock)
        self.send_credit = 0
        log.debug("Canal %s abierto: socket %d, tamaños %d/%d", name, self.sock, self.snd_size, self.rcv_size)

    def close(self) -> None:
        try:
            self.d4.close_channel(self.sock)
        except (D4Error, TimeoutError) as e:
            log.debug("Cerrando %s: %s", self.name, e)

    def _ensure_credit(self) -> None:
        for _ in range(10):
            if self.send_credit > 0:
                return
            self.send_credit += self.d4.credit_request(self.sock)
            if not self.send_credit:
                time.sleep(0.1)
        raise D4Error("La impresora no otorga crédito para enviar")

    # Modo rápido: el crédito para la respuesta viaja en la cabecera del propio pedido (campo
    # credit), en vez de una transacción Credit aparte. Si la impresora no contesta así, se
    # vuelve al modo de gutenprint para el resto de la sesión.
    piggyback = True

    def write(self, data: bytes, eoj: bool = True, give_credit: int = 0) -> None:
        self._ensure_credit()
        self.d4.t.write(packet(self.sock, self.sock, data, credit=give_credit, control=1 if eoj else 0))
        self.send_credit -= 1

    def request(self, data: bytes, accept: Callable[[bytes], bool] | None = None,
                retries: int = 5) -> bytes:
        """Escribe un comando y devuelve la respuesta (como writeAndReadData de gutenprint).

        Se da crédito ANTES de enviar: si se da después, algunas impresoras mandan la
        respuesta mezclada con la del comando Credit.
        """
        self._ensure_credit()
        fast = self.piggyback
        if not fast:
            self.d4.credit(self.sock, 1)
        self.write(data, give_credit=1 if fast else 0)
        for _ in range(retries):
            try:
                head, body = self.d4.read_data(self.sock, timeout=1.0 if fast else None)
            except TimeoutError:
                if fast:
                    log.debug("Sin respuesta con crédito en la cabecera: paso al modo con Credit aparte")
                    self.piggyback = fast = False
                self.d4.credit(self.sock, 1)
                continue
            if head[4]:
                self.send_credit += head[4]  # crédito que nos devuelve la impresora
            if accept is None or accept(body):
                return body
            self.d4.credit(self.sock, 1)
        raise TimeoutError(f"Sin respuesta válida a {data[:2]!r}")
