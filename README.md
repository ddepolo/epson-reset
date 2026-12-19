# epson_tool — herramienta USB para impresoras Epson

Herramienta para impresoras Epson por USB, sin dependencias (Python 3.10+, Windows).
Usa el driver estándar `usbprint` de Windows: **no hace falta Zadig** y la impresora sigue
imprimiendo normal. Cómo funciona la comunicación: [docs/protocolo.md](docs/protocolo.md).

> **Aviso.** Proyecto independiente, sin relación con Seiko Epson Corporation; "Epson" se usa solo
> para nombrar las impresoras compatibles. Se usa bajo tu responsabilidad: escribir la EEPROM puede
> dejar una impresora inutilizable (por eso se hace backup antes de cada escritura).
>
> **Resetear el contador no vacía las almohadillas.** El contador existe porque las almohadillas se
> llenan de tinta. Antes de resetearlo, cambiarlas, lavarlas o poner un tanque externo de desagüe; si
> no, la tinta rebalsa dentro de la impresora o sobre la mesa.

## Interfaz gráfica (EpsonTool.exe)

`dist\EpsonTool.exe` es un solo archivo portable (no necesita Python): copiarlo a un pendrive y
abrirlo en cualquier PC. Detecta la impresora USB y muestra estado, tintas y almohadillas, con botones
para test de inyectores, limpieza, reset de almohadillas (con backup automático), diagnóstico,
backup y restauración de EEPROM. Los backups se guardan en una carpeta `backups\` junto al .exe.
El reset pide confirmar dos veces. La segunda, después del backup, muestra los bytes a escribir, y
el botón Escribir queda desactivado hasta tildar la casilla. Enter y Escape cancelan.

- Regenerar el .exe: `powershell -File build.ps1` (corre las pruebas y empaqueta con PyInstaller).
- Abrir la interfaz sin empaquetar: `python epson_gui.pyw`.

## Uso por línea de comandos

```
python -m epson_tool list                 # impresoras USB y su Device ID
python -m epson_tool info                 # Device ID + firmware (por D4/EPSON-CTRL)
python -m epson_tool status               # estado, error, tintas, caja de mantenimiento
python -m epson_tool nozzle               # imprime test de inyectores
python -m epson_tool clean                # limpieza de cabezal
python -m epson_tool models               # modelos soportados
python -m epson_tool waste                # contadores de almohadillas
python -m epson_tool diag                 # últimos errores fatales (con significado) y estadísticas
python -m epson_tool error 0x89 [-m L220] # qué significa un código de error fatal (sin impresora)
python -m epson_tool reset-waste --dry-run   # backup + plan, sin escribir
python -m epson_tool reset-waste          # backup + reset verificado (pide confirmar)
python -m epson_tool eeprom-restore backups/<archivo>_restore.json
python -m epson_tool eeprom-read 48 49 47 [--rk 151,7]
python -m epson_tool eeprom-dump --start 0 --end 0xFF [--out backup.bin]
```

Opciones globales: `-v` (muestra todo el tráfico USB en hex), `-d N` (elige impresora), `-m MODELO`.

## Estructura

| Archivo | Qué hace |
|---|---|
| `epson_tool/transport.py` | Enumeración e I/O overlapped sobre `usbprint.sys` (ctypes) |
| `epson_tool/d4.py` | IEEE 1284.4 (D4): Init, GetSocketID, OpenChannel, créditos — según gutenprint `d4lib.c` |
| `epson_tool/epson.py` | Comandos `st`/`di`/`vi`/`||`, parser ST2, trabajos remotos `CH`/`NC` |
| `epson_tool/service.py` | Operaciones de alto nivel (contadores, diagnóstico, reset con backup), compartidas por CLI y GUI |
| `epson_tool/fatal_errors.py` | Tablas de códigos de error fatal por familia + qué revisar |
| `epson_tool/gui.py` | Interfaz gráfica (tkinter) |
| `epson_tool/models.py` | Carga la base de modelos + correcciones propias (`LOCAL`) |
| `epson_tool/models_db.json` | Base importada de epson_print_conf + reinkpy (generada, no editar) |
| `tools/import_models.py` | Regenera `models_db.json` desde `vendor/` (lee el código con `ast`, no lo ejecuta) |
| `tests/test_protocol.py` | Pruebas con impresora simulada: `python -m unittest` |

## Base de modelos

Dos fuentes abiertas, combinadas por `tools/import_models.py`:

1. [epson_print_conf](https://github.com/Ircama/epson_print_conf) (**EUPL-1.2**): 43 modelos con
   divisores para el %, estadísticas y errores fatales. Tiene prioridad.
2. [reinkpy](https://codeberg.org/atufi/reinkpy) (**AGPL-3.0**): completa ~1270 nombres más
   (L3110, L3210/L3250, L1210/L1250, L5190/L5290, L220, L210, L120, L4260…). Coincide con
   epson_print_conf en los 114 modelos que están en ambas. Si su sección incluye un modelo de
   epson_print_conf con las mismas claves, hereda de él el % y las estadísticas.

Las dos se incluyen en `vendor/` con su licencia. Para actualizarlas:

```
curl -L -o vendor/epson_print_conf/epson_print_conf.py https://raw.githubusercontent.com/Ircama/epson_print_conf/main/epson_print_conf.py
curl -L -o vendor/reinkpy/epson.toml https://codeberg.org/atufi/reinkpy/raw/branch/main/reinkpy/epson.toml
python tools/import_models.py
```

Sin soporte por ahora: modelos viejos con claves de 1 byte (Stylus C, etc.) y los que reinkpy
lista sin clave (TX125/TX135/T25 y similares: usan otro protocolo de EEPROM).

Los modelos que probamos se marcan en `LOCAL` de `models.py` (`verified`). En un modelo
no verificado, `reset-waste` avisa: correr primero con `--dry-run`.

## Códigos de error fatal

Cuando una impresora marca falla (luces alternando, "error de impresora"), el código queda en la
EEPROM. **El mismo número significa cosas distintas según la familia**, por eso hay una tabla por
familia en `fatal_errors.py`:

| Tabla | Modelos | Formato |
|---|---|---|
| XP-200 | XP-200/201/204/205/207/208 | 1 byte (0x89) |
| L220 | L220, y por generación L130/L310/L360 | 1 byte |
| L3110 | L3110/L3111, y por generación L3150/ET-1110 | 2 bytes (0x0021) |

- **Diagnóstico** lee el historial y explica cada código. Solo funciona si la base tiene las
  direcciones del historial; hoy, únicamente el grupo XP-205.
- **Buscar código de error** (o `error` en la línea de comandos) explica un código visto en otro
  programa, como el Adjustment Program de Epson. Si no sabe la familia, muestra todas las coincidencias.

Las tablas salen de chiplessprinter.com (no declara su fuente; no hay tabla pública oficial de
Epson). Usarlas como orientación. Las indicaciones de qué revisar son resúmenes propios por tipo
de error. Para sumar una familia, agregar la tabla y su entrada en `TABLE_FOR_GROUP`.

## Estado (2026-12-03)

Verificado en impresoras reales:

| Impresora | Grupo en la base | Qué se probó |
|---|---|---|
| XP-201 | XP-205 (epson_print_conf) | estado, info, diagnóstico, lectura y reset de almohadillas |
| L3110 | ET-1110 (reinkpy; mismo plan que L3150) | estado, test de inyectores, limpieza, backup, reset y que el 0 % se mantiene al reiniciar |

Sin verificar todavía: L3210/L3250, L1210/L1250, L5290, L220, L210, L120, L4260 (la L4260 muestra
los contadores en crudo, sin %). El modo rápido de lectura se probó en el L3110; en otras
impresoras, si no lo soporta, vuelve solo al modo de gutenprint.

## Problemas conocidos

- **Programas de Epson abiertos** (monitor de estado del driver completo): le hablan a la
  impresora en medio de la sesión y la cortan ("La impresora no respondió (cabecera D4)").
  La interfaz los detecta y ofrece cerrarlos antes de backup, reset y restauración; la línea
  de comandos solo avisa. La comunicación reintenta y rearma la sesión ante un corte.
- Si algo falla, la interfaz guarda el tráfico USB en `backups\error_*.log`; en la línea de
  comandos, correr con `-v`.

## Licencia

[AGPL-3.0](LICENSE). La base de modelos incluye datos de reinkpy (AGPL-3.0) y de epson_print_conf
(EUPL-1.2, compatible con la AGPL-3.0), así que el conjunto se distribuye bajo AGPL-3.0. Si
distribuís el programa (también el `.exe`) o lo ofrecés como servicio, tenés que ofrecer el código
fuente con tus cambios.

Créditos: el protocolo D4 sigue a `d4lib.c` de [gutenprint](https://gimp-print.sourceforge.net/)
(`escputil`). Las tablas de errores fatales salen de [chiplessprinter.com](https://chiplessprinter.com/).
