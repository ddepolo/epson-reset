"""Tabla de códigos de error fatal Epson (los que guarda la EEPROM y muestra el Adjustment Program).

Los códigos cambian según la familia: el mismo número significa cosas distintas en un XP-201,
una L220 o una L3110. Cada tabla dice de dónde sale. No hay tabla oficial pública de Epson:
estas son de chiplessprinter.com (sin fuente declarada), así que tomarlas como orientación.

Los nombres quedan en inglés, como en los manuales de servicio; `hint()` agrega en castellano
qué revisar según el tipo de error.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_INK_DEVICE = "Ink device error"


def _ink_block() -> dict[int, str]:
    return {c: _INK_DEVICE for c in range(0xB0, 0xD0)}


XP200 = {
    0x00: "Fatal error does not occur",
    0x01: "CR PID excess load error",
    0x02: "CR PID excess speed error",
    0x03: "CR PID reverse error",
    0x04: "CR PID lock error",
    0x05: "CR PID speed fall error",
    0x08: "CR LOAD POSITION reverse error",
    0x09: "CR LOAD POSITION excess speed error",
    0x0A: "CR LOAD POSITION excess load error",
    0x11: "ASF PID excess load error",
    0x12: "ASF PID excess speed error",
    0x13: "ASF PID reverse error",
    0x14: "ASF PID lock error",
    0x16: "ASF PID excess torque limitation error",
    0x18: "ASF LOAD POSITION reverse error",
    0x19: "ASF LOAD POSITION excess speed error",
    0x1A: "ASF LOAD POSITION excess load error",
    0x22: "Home position seeking error",
    0x30: "EEPROM access error",
    0x40: "Transistor abnormal temperature error",
    0x41: "X-Hot detection error before printing",
    0x42: "X-Hot detection error during flushing",
    0x50: "CR home position seeking error",
    0x51: "Carriage could not be unlocked",
    0x52: "Carriage could not be locked",
    0x55: "Paper out error in the front ASF",
    0x56: "Contact error at the ink replacement timing during power-off",
    0x57: "CD/DVD error",
    0x58: "PF motor drive error",
    0x59: "EJ frame error",
    0x5A: "CR error",
    0x5B: "Paper jam error",
    0x5E: "Case cover open error",
    0x5F: "Case cover open error",
    0x60: "PW sensor light emission is smaller than expected",
    0x61: "PW sensor light emission is greater than expected",
    0x63: "Paper sensor failure",
    0x70: "APG motor drive error",
    0x71: "APG home position seeking error",
    0x72: "APG motor drive error",
    0x7E: "No inspection mode error",
    0x80: "Circuit error or blowout of a fuse",
    0x83: "PIS no reflected light error",
    0x84: "Device gap abnormal error",
    0x88: "Excessive light error",
    0x89: "Insufficient light error",
    **_ink_block(),
    0xD1: "CR PID driving time error",
    0xD2: "CR LOAD POSITION driving time error",
    0xD3: "PF PID driving time error",
    0xD4: "PF BS driving time error",
    0xD5: "ASF PID driving time error",
    0xD6: "ASF BS driving time error",
    0xD7: "ASF SUB driving time error",
    0xF1: "PF PID excess load error",
    0xF2: "PF PID excess speed error",
    0xF3: "PF PID reverse error",
    0xF4: "PF PID lock error",
    0xF6: "PF PID excess torque limitation error",
    0xF8: "PF LOAD POSITION reverse error",
    0xF9: "PF LOAD POSITION excess speed error",
    0xFA: "PF LOAD POSITION excess load error",
    0xFC: "PF LOAD POSITION excess judgment error",
    0xFE: "PF PID excess speed or driving time error",
}

L220 = {
    0x00: "Fatal error does not occur",
    0x60: "Home position seeking error",
    0x61: "Deadlock avoidance error",
    0x62: "Contact error at the ink replacement timing",
    0x63: "Contact error at the ink replacement timing",
    0x64: "Paper jam cancelation disabled error",
    0x68: "Valve initialization contact point detection error",
    0x69: "I/S clutch operation contact point detection error",
    0x6B: "PF runaway error",
    0x6F: "Inspection mode error",
    0x7F: "Inspection mode error",
    0x81: "PIS environmental light error",
    0x82: "PIS continuous reflected light error",
    0x83: "PIS no reflected light error",
    0x84: "Device gap abnormal error",
    0x85: "PWM duty error",
    0x86: "PWM duty error",
    0x87: "No decision empty error",
    0x88: "Excessive light error",
    0x89: "Insufficient light error",
    0x8D: "Factor other than printer device error",
    0x8E: "Driver mismatch error",
    0x8F: "EEPROM access error",
    0x90: "PW sensor failure",
    0x91: "PW sensor failure",
    0x92: "Hot-plug disconnection paper jam error",
    0x93: "PE sensor failure",
    0x94: "PW sensor wrong light emission amount error",
    0x96: "Decompress pump motor driving time error",
    0x97: "Head drive circuit excessive voltage error",
    0x99: "IES process inspection error",
    0x9A: "Circuit error or blowout of a fuse",
    0x9B: "Transistor abnormal temperature error",
    0x9C: "X-Hot detection error before printing",
    0x9D: "X-Hot detection error during flushing",
    0x9E: "Head environment temperature error",
    0x9F: "No inspection mode error",
    **_ink_block(),
    0xD1: "ASF PID excess load error",
    0xD2: "ASF PID excess speed error",
    0xD3: "ASF PID reverse error",
    0xD4: "ASF PID lock error",
    0xD6: "ASF PID excess torque limitation error",
    0xD8: "ASF LOAD POSITION reverse error",
    0xD9: "ASF LOAD POSITION excess speed error",
    0xDA: "ASF LOAD POSITION excess load error",
    0xDE: "ASF PID driving time error",
    0xDF: "ASF LOAD POSITION driving time error",
    0xE1: "CR PID excess load error",
    0xE2: "CR PID excess speed error",
    0xE3: "CR PID reverse error",
    0xE4: "CR PID lock error",
    0xE5: "CR PID speed fall error",
    0xE8: "CR LOAD POSITION reverse error",
    0xE9: "CR LOAD POSITION excess speed error",
    0xEA: "CR LOAD POSITION excess load error",
    0xEE: "CR PID driving time error",
    0xEF: "CR LOAD POSITION driving time error",
    0xF1: "PF PID excess load error",
    0xF2: "PF PID excess speed error",
    0xF3: "PF PID reverse error",
    0xF4: "PF PID lock error",
    0xF6: "PF PID excess torque limitation error",
    0xF8: "PF LOAD POSITION reverse error",
    0xF9: "PF LOAD POSITION excess speed error",
    0xFA: "PF LOAD POSITION excess load error",
    0xFC: "PF LOAD POSITION excess judgment error",
    0xFE: "PF PID excess speed or driving time error",
    0xFF: "PF LOAD POSITION driving time error",
}

# Página de la L3110/L3111: códigos de 16 bits. La página trae además mecanismos que la L3110 no
# tiene (stacker, rollo, casetera, EJ2, RASF…); acá quedan solo los que aplican.
L3110 = {
    0x0000: "Fatal error does not occur",
    0x0002: "Unrecoverable firmware bug",
    0x0014: "CR PID driving time error",
    0x0015: "CR PID excess load error",
    0x0016: "CR PID excess speed error",
    0x0017: "CR PID reverse error",
    0x0018: "CR PID lock error",
    0x0019: "CR PID speed fall error",
    0x001B: "CR PID excess load error (firmware)",
    0x001E: "CR LOAD POSITION driving time error",
    0x001F: "CR LOAD POSITION excess load error",
    0x0020: "CR LOAD POSITION excess speed error",
    0x0021: "CR LOAD POSITION reverse error",
    0x0028: "PF PID driving time error",
    0x0029: "PF PID excess load error",
    0x002A: "PF PID excess speed error",
    0x002B: "PF PID reverse error",
    0x002C: "PF PID lock error",
    0x0032: "PF LOAD POSITION driving time error",
    0x0033: "PF LOAD POSITION excess load error",
    0x0034: "PF LOAD POSITION excess speed error",
    0x0035: "PF LOAD POSITION reverse error",
    0x003C: "ASF PID driving time error",
    0x003D: "ASF PID excess load error",
    0x003E: "ASF PID excess speed error",
    0x003F: "ASF PID reverse error",
    0x0040: "ASF PID lock error",
    0x0042: "ASF PID torsion limit error",
    0x0043: "Head temperature error",
    0x0046: "ASF LOAD POSITION driving time error",
    0x0047: "ASF LOAD POSITION excess load error",
    0x0048: "ASF LOAD POSITION excess speed error",
    0x0049: "ASF LOAD POSITION reverse error",
    0x0064: "I/S PID driving time error",
    0x0065: "I/S PID excess load error",
    0x0066: "I/S PID excess speed error",
    0x0067: "I/S PID reverse error",
    0x0068: "I/S PID lock error",
    0x006E: "I/S LOAD POSITION driving time error",
    0x006F: "I/S LOAD POSITION excess load error",
    0x0070: "I/S LOAD POSITION excess speed error",
    0x0071: "I/S LOAD POSITION reverse error",
    0x7531: "PE sensor wrong light emission amount error",
    0x7532: "PW sensor failure",
    0x7533: "PE sensor failure",
    0x7534: "Emergency stop error due to opened cover",
    0x7535: "Abnormal temperature of internal power supply unit",
    0x7536: "Abnormal temperature of internal power supply unit",
    0x7537: "PW detector error",
    0x7919: "X-Hot detection error before printing",
    0x791A: "X-Hot detection error during flushing",
    0x791B: "Transistor abnormal temperature error",
    0x791C: "Head abnormal temperature error",
    0x791D: "Head abnormal temperature error",
    0x791E: "Circuit error or blowout of a fuse",
    0x791F: "Cannot drop the voltage to temporarily avoid abnormal printing",
    0x7920: "VBS overvoltage error",
    0x7921: "Head FFC abnormal voltage error",
    0x7923: "HCS error",
}


@dataclass(frozen=True)
class Table:
    key: str
    title: str
    source: str
    codes: dict[int, str]
    width: int  # dígitos hex


TABLES = {
    "xp200": Table("xp200", "XP-200/201/204/205/207/208",
                   "https://chiplessprinter.com/epson-xp-201-204-208-error-code.html", XP200, 2),
    "l220": Table("l220", "L220 (y misma generación: L130/L310/L360)",
                  "https://chiplessprinter.com/epson-l220-error-code.html", L220, 2),
    "l3110": Table("l3110", "L3110/L3111 (y misma generación: L3150, ET-1110…)",
                   "https://chiplessprinter.com/epson-l3110-l3111-error-code.html", L3110, 4),
}

# Grupo de models_db -> tabla. Fuera de esta lista, no se adivina.
TABLE_FOR_GROUP = {"XP-205": "xp200", "L130": "l220", "ET-1110": "l3110", "L3150": "l3110"}

# Qué revisar, en castellano, según el tipo de error (orden: lo más específico primero).
HINTS = (
    (r"^Fatal error does not occur", "sin error"),
    (r"^Ink device", "chip o contactos del cartucho/tanque, placa CSIC del carro, cable/FFC, placa principal"),
    (r"PIS|Insufficient light|Excessive light|No decision empty|PWM duty",
     "sensor de tinta PIS y su placa reflectora, luz externa sobre el sensor, cartucho, placa principal"),
    (r"X-Hot|Transistor|Head|VBS|HCS|drop the voltage",
     "cabezal (térmico/cortocircuito), cable FFC del cabezal, placa principal"),
    (r"fuse|Circuit error", "placa principal (fusible/circuito quemado); revisar cabezal antes de cambiarla"),
    (r"^CR ", "carro: encoder y cinta encoder (limpiar), correa, motor CR, obstáculo o papel trabado, placa"),
    (r"^PF ", "avance de papel: encoder y disco/escala encoder, motor PF, engranajes, papel trabado, placa"),
    (r"^ASF|front ASF", "alimentador de hojas: papel trabado, engranajes del ASF, motor, encoder"),
    (r"^I/S|Valve|clutch|pump",
     "sistema de tinta (bomba, tapa/capping, válvula): mecanismo trabado o engranaje roto, motor"),
    (r"Home position|Carriage could not|Deadlock|Contact error|jam",
     "algo traba el carro: papel u objeto extraño, piezas deformadas, mecanismo de tinta"),
    (r"PW |PE |Paper sensor|PW detector", "sensor de papel (PW/PE) y su palanca, objeto en la platina, placa"),
    (r"cover", "sensor de tapa"),
    (r"power supply", "fuente de alimentación, cable de alimentación, placa"),
    (r"EEPROM|inspection|Inspection|Device gap|IES",
     "según el manual, solo ocurre en fábrica; si aparece, sospechar placa principal o firmware"),
    (r"firmware|Driver mismatch", "firmware o driver; probar reinstalar driver/actualizar firmware"),
    (r"APG", "mecanismo APG (separación del cabezal): sensor, motor, objeto extraño"),
    (r"CD/DVD|EJ frame", "bandeja de CD/DVD o marco de salida"),
)


@dataclass(frozen=True)
class Explained:
    code: int
    label: str | None  # None: el código no está en la tabla
    hint: str
    table: Table | None

    def code_str(self) -> str:
        w = self.table.width if self.table else 2
        return f"0x{self.code:0{w}X}"

    def line(self) -> str:
        if self.table is None:
            return f"{self.code_str()}  (sin tabla de códigos para este modelo)"
        if self.label is None:
            return f"{self.code_str()}  código desconocido en la tabla {self.table.title}"
        h = f"  -> revisar: {self.hint}" if self.hint and self.code else ""
        return f"{self.code_str()}  {self.label}{h}"


def hint(label: str) -> str:
    for pat, text in HINTS:
        if re.search(pat, label):
            return text
    return ""


def table_for(group: str | None) -> Table | None:
    key = TABLE_FOR_GROUP.get(group or "")
    return TABLES[key] if key else None


def explain(code: int, table: Table | None) -> Explained:
    if table is None:
        return Explained(code, None, "", None)
    label = table.codes.get(code)
    return Explained(code, label, hint(label) if label else "", table)


def search(code: int) -> list[Explained]:
    """El código en todas las tablas (para cuando no se sabe la familia)."""
    return [explain(code, t) for t in TABLES.values() if code in t.codes]


def parse_code(s: str) -> int:
    """'0x89', '89', '89h', '0089' -> 0x89 (siempre hexadecimal, como lo muestran los programas)."""
    s = s.strip().lower().removesuffix("h")
    return int(s.removeprefix("0x"), 16)
