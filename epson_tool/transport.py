"""Transporte USB en Windows sobre el driver estándar usbprint.sys.

No requiere reemplazar el driver (Zadig/WinUSB): abre la interfaz de dispositivo
GUID_DEVINTERFACE_USBPRINT con CreateFile y usa ReadFile/WriteFile (bidireccional).
Todas las operaciones son overlapped para poder aplicar timeouts.
"""
from __future__ import annotations

import ctypes
import logging
import time
from ctypes import wintypes
from dataclasses import dataclass

log = logging.getLogger("epson.usb")

setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


def _guid(s: str) -> GUID:
    import uuid
    u = uuid.UUID(s)
    g = GUID()
    g.Data1, g.Data2, g.Data3 = u.fields[0], u.fields[1], u.fields[2]
    for i, b in enumerate(u.bytes[8:]):
        g.Data4[i] = b
    return g


GUID_DEVINTERFACE_USBPRINT = _guid("28d78fad-5a12-11d1-ae5b-0000f803a8c2")


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("InterfaceClassGuid", GUID),
                ("Flags", wintypes.DWORD), ("Reserved", ctypes.c_void_p)]


class OVERLAPPED(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p),
                ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD),
                ("hEvent", wintypes.HANDLE)]


DIGCF_PRESENT = 0x02
DIGCF_DEVICEINTERFACE = 0x10
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x1
FILE_SHARE_WRITE = 0x2
OPEN_EXISTING = 3
FILE_FLAG_OVERLAPPED = 0x40000000
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
ERROR_IO_PENDING = 997
ERROR_NO_MORE_ITEMS = 259
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 0x102
IOCTL_USBPRINT_GET_1284_ID = 0x220034
IOCTL_USBPRINT_SOFT_RESET = 0x220040

setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
setupapi.SetupDiEnumDeviceInterfaces.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(GUID),
                                                 wintypes.DWORD, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [wintypes.HANDLE, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
                                                      ctypes.c_void_p, wintypes.DWORD,
                                                      ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                 wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
kernel32.CreateEventW.restype = wintypes.HANDLE
kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(OVERLAPPED)]
kernel32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(OVERLAPPED)]
kernel32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                     ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(OVERLAPPED)]
kernel32.GetOverlappedResult.argtypes = [wintypes.HANDLE, ctypes.POINTER(OVERLAPPED), ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(OVERLAPPED)]
kernel32.ResetEvent.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


@dataclass
class UsbPrinter:
    path: str
    device_id: str  # IEEE 1284 Device ID ("MFG:EPSON;CMD:...;MDL:L3150 Series;...")

    @property
    def fields(self) -> dict[str, str]:
        out = {}
        for part in self.device_id.split(";"):
            if ":" in part:
                k, v = part.split(":", 1)
                out[k.strip().upper()] = v.strip()
        return out

    @property
    def manufacturer(self) -> str:
        f = self.fields
        return f.get("MFG") or f.get("MANUFACTURER", "")

    @property
    def model(self) -> str:
        f = self.fields
        return f.get("MDL") or f.get("MODEL", "")


def list_device_paths() -> list[str]:
    hdev = setupapi.SetupDiGetClassDevsW(ctypes.byref(GUID_DEVINTERFACE_USBPRINT), None, None,
                                         DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    if hdev == INVALID_HANDLE_VALUE:
        raise ctypes.WinError(ctypes.get_last_error())
    paths = []
    try:
        i = 0
        while True:
            ifd = SP_DEVICE_INTERFACE_DATA()
            ifd.cbSize = ctypes.sizeof(ifd)
            if not setupapi.SetupDiEnumDeviceInterfaces(hdev, None, ctypes.byref(GUID_DEVINTERFACE_USBPRINT),
                                                        i, ctypes.byref(ifd)):
                if ctypes.get_last_error() == ERROR_NO_MORE_ITEMS:
                    break
                raise ctypes.WinError(ctypes.get_last_error())
            i += 1
            need = wintypes.DWORD()
            setupapi.SetupDiGetDeviceInterfaceDetailW(hdev, ctypes.byref(ifd), None, 0, ctypes.byref(need), None)
            buf = ctypes.create_string_buffer(need.value)
            # cbSize de SP_DEVICE_INTERFACE_DETAIL_DATA_W: 8 en 64 bits, 6 en 32 bits
            ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0] = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            if not setupapi.SetupDiGetDeviceInterfaceDetailW(hdev, ctypes.byref(ifd), buf, need, None, None):
                raise ctypes.WinError(ctypes.get_last_error())
            paths.append(ctypes.wstring_at(ctypes.addressof(buf) + 4))
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(hdev)
    return paths


def list_printers() -> list[UsbPrinter]:
    out = []
    for p in list_device_paths():
        try:
            with UsbPrintTransport(p) as t:
                out.append(UsbPrinter(p, t.get_device_id()))
        except OSError as e:
            log.warning("No se pudo abrir %s: %s", p, e)
            out.append(UsbPrinter(p, ""))
    return out


class UsbPrintTransport:
    """Canal crudo bidireccional con la impresora."""

    def __init__(self, path: str):
        self.path = path
        self.h = kernel32.CreateFileW(path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                      None, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, None)
        if self.h == INVALID_HANDLE_VALUE:
            raise ctypes.WinError(ctypes.get_last_error())
        self._event = kernel32.CreateEventW(None, True, False, None)
        self._rxbuf = bytearray()

    # --- context manager -------------------------------------------------
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if self.h:
            kernel32.CloseHandle(self._event)
            kernel32.CloseHandle(self.h)
            self.h = None

    # --- I/O overlapped --------------------------------------------------
    def _io(self, fn, buf, n: int, timeout: float, *, ioctl: int | None = None, inbuf=None) -> int:
        ov = OVERLAPPED()
        kernel32.ResetEvent(self._event)
        ov.hEvent = self._event
        done = wintypes.DWORD()
        if ioctl is None:
            ok = fn(self.h, buf, n, None, ctypes.byref(ov))
        else:
            ok = kernel32.DeviceIoControl(self.h, ioctl, inbuf, 0, buf, n, None, ctypes.byref(ov))
        if not ok:
            err = ctypes.get_last_error()
            if err != ERROR_IO_PENDING:
                raise ctypes.WinError(err)
            r = kernel32.WaitForSingleObject(self._event, int(timeout * 1000))
            if r == WAIT_TIMEOUT:
                kernel32.CancelIoEx(self.h, ctypes.byref(ov))
        if not kernel32.GetOverlappedResult(self.h, ctypes.byref(ov), ctypes.byref(done), True):
            err = ctypes.get_last_error()
            if err == 995:  # ERROR_OPERATION_ABORTED (timeout)
                return 0
            raise ctypes.WinError(err)
        return done.value

    def write(self, data: bytes, timeout: float = 5.0) -> None:
        log.debug("TX %3d  %s", len(data), _hex(data))
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        n = self._io(kernel32.WriteFile, buf, len(data), timeout)
        if n != len(data):
            raise TimeoutError(f"Escritura incompleta: {n}/{len(data)} bytes")

    def _read_some(self, timeout: float) -> bytes:
        buf = ctypes.create_string_buffer(4096)
        n = self._io(kernel32.ReadFile, buf, 4096, timeout)
        data = buf.raw[:n]
        if data:
            log.debug("RX %3d  %s", len(data), _hex(data))
        return data

    def read(self, n: int, timeout: float = 3.0) -> bytes:
        """Lee exactamente n bytes (o menos si vence el timeout)."""
        deadline = time.monotonic() + timeout
        while len(self._rxbuf) < n:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            chunk = self._read_some(min(left, 1.0))
            if not chunk:
                time.sleep(0.02)
            self._rxbuf += chunk
        out = bytes(self._rxbuf[:n])
        del self._rxbuf[:n]
        return out

    def drain(self, timeout: float = 0.3) -> bytes:
        """Descarta lo que haya pendiente de leer."""
        data = bytes(self._rxbuf)
        self._rxbuf.clear()
        while True:
            chunk = self._read_some(timeout)
            if not chunk:
                return data
            data += chunk

    def get_device_id(self) -> str:
        buf = ctypes.create_string_buffer(1024)
        n = self._io(None, buf, 1024, 2.0, ioctl=IOCTL_USBPRINT_GET_1284_ID)
        raw = buf.raw[:n]
        if len(raw) < 2:
            return ""
        ln = int.from_bytes(raw[:2], "big")
        return raw[2:ln].decode("ascii", "replace")


def _hex(b: bytes, limit: int = 96) -> str:
    s = b[:limit].hex(" ")
    return s + (" …" if len(b) > limit else "")
