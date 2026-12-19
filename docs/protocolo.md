# Cómo se comunica epson_tool con la impresora

Todo esto es protocolo público. Las implementaciones de referencia son `d4lib.c` y `escputil` de
[gutenprint](https://gimp-print.sourceforge.net/),
[epson_print_conf](https://github.com/Ircama/epson_print_conf) y
[reinkpy](https://codeberg.org/atufi/reinkpy).

## Transporte USB (Windows)

- Usa el driver de clase `usbprint.sys` que Windows instala para cualquier impresora USB. No hace
  falta WinUSB ni Zadig, y la impresora sigue imprimiendo desde el spooler.
- La impresora se encuentra por la interfaz de dispositivo `GUID_DEVINTERFACE_USBPRINT`
  `{28d78fad-5a12-11d1-ae5b-0000f803a8c2}` (SetupAPI) y se abre con `CreateFile`.
- La lectura y la escritura son overlapped, con `CancelIoEx` cuando se vence el tiempo.
- El Device ID IEEE 1284 se pide con `IOCTL_USBPRINT_GET_1284_ID` (`0x220034`).

Código: [`epson_tool/transport.py`](../epson_tool/transport.py).

## IEEE 1284.4 ("D4")

1. Pasar la impresora a modo 1284.4:
   `00 00 00 1B 01 "@EJL 1284.4\n@EJL\n@EJL\n"`.
2. Cada paquete lleva una cabecera de 6 bytes: socket origen, socket destino, longitud total
   (big endian, incluye la cabecera), crédito y control.
3. Las transacciones van por el socket 0. El código de resultado está en el byte 7 de la respuesta.
   - `Init` (0x00, revisión 0x10).
   - `GetSocketID` (0x09) con el nombre `EPSON-CTRL`.
   - `OpenChannel` (0x01).
   - `Credit` (0x03) y `CreditRequest` (0x04).
   - `CloseChannel` (0x02) y `Exit` (0x08).
4. Créditos: la impresora solo contesta si tiene crédito. Además del `Credit` explícito de
   gutenprint, se puede mandar crédito 1 en la cabecera del paquete de datos, lo que lleva la lectura
   de 66 a 44 ms en una L3110. Si la impresora no contesta así, se vuelve al método de gutenprint.
5. Si se corta la sesión (por ejemplo, porque el monitor de estado de Epson le habla a la impresora
   en el medio), se hace `Exit` y se rearma: modo 1284.4, `Init` y `OpenChannel`, hasta 3 intentos.

Código: [`epson_tool/d4.py`](../epson_tool/d4.py).

## Comandos de control (canal EPSON-CTRL)

Cada comando lleva 2 letras, la longitud (2 bytes little endian) y los datos.

| Comando | Para qué |
|---|---|
| `di 01 00 01` | Device ID |
| `st 01 00 01` | Estado, en formato "@BDC ST2" |
| `vi 01 00 00` | Versión de firmware |
| `\|\|` | Lectura y escritura de EEPROM |

### Estado (ST2)

Después de `@BDC ST2\r\n` vienen 2 bytes de longitud y después campos de tipo, longitud y valor:

- `0x01`: estado (0 = error, 4 = lista…).
- `0x02`: código de error (0x00 = error fatal, 0x10 = almohadillas llenas…).
- `0x0F`: niveles de tinta.
- `0x37`: caja de mantenimiento.

### EEPROM

- Lectura: `|| 07 00 rk0 rk1 41 BE A0 lo hi`. Responde `EE:AAAAVV`, con la dirección y el valor en
  hexadecimal, o `:NA;` si la clave no es la del modelo.
- Escritura: `|| 10 00 rk0 rk1 42 BD 21 lo hi valor` + la write key del modelo (8 bytes, cada uno
  +1). Responde `||:42:OK;`.
- `rk0 rk1` es la read key de 2 bytes del modelo. Las claves, las direcciones de los contadores y los
  valores de reset salen de la base de modelos (`epson_tool/models_db.json`).
- Cada escritura se relee para verificarla. Antes de un reset se guarda un backup de los bytes que
  cambian y de la EEPROM entera.

Código: [`epson_tool/epson.py`](../epson_tool/epson.py) y [`epson_tool/service.py`](../epson_tool/service.py).

## Trabajos en modo remoto (limpieza y test)

La limpieza y el test de inyectores se mandan como trabajo de impresión crudo, fuera de D4. Así lo hace
`escputil`:

```
salir del modo paquete + ESC @ + ESC ( R 08 00 00 "REMOTE1" + comandos + ESC 00 00 00 ESC 00
+ FF ESC 00 ESC 00
```

- Limpieza de cabezal: `CH 02 00 00 00`.
- Test de inyectores: `VI 02 00 00 00`, `NC 02 00 00 10` y `NC 02 00 00 00`.

## Red (no implementado)

Las impresoras con red aceptan los mismos comandos de control por SNMP, codificados en el OID
`1.3.6.1.4.1.1248.1.2.2.44.1.1.2.1` (así lo usa epson_print_conf). En firmwares recientes, escribir
la EEPROM por red está bloqueado; hay que hacerlo por USB.

## Modelos que no están en la base

Se puede capturar el tráfico USB del programa de servicio oficial de Epson (Adjustment Program) con
Wireshark y USBPcap. Las lecturas y escrituras `||` muestran las claves y las direcciones.
