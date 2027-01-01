# UEFI Shell y pantalla virtual del A05

El perfil `qemu-shell` arranca la [Shell de TianoCore](https://github.com/tianocore/edk2/tree/2970e5699ba6267f3384ffab20f96647578aebc8/ShellPkg/Application/Shell) desde el volumen del firmware. Se puede escribir desde una terminal y comprobar los píxeles del panel virtual. [Ver la captura completa de la prueba DEBUG](assets/qemu-shell.png).

## Repetir la prueba

Partir de la [compilación de EDK II](../README.md) y del [emulador con el GIC del A05](emulacion.md#preparación). Usar en `EDK2` la ruta al árbol de TianoCore fijado en `sources.lock.json`. En `EMU` se indica la ruta al ejecutable de QEMU adaptado. El árbol de prueba mínimo está en el repositorio.

```sh
python3 tools/build_sec_qemu.py --edk2 "$EDK2" --phone --services qemu-shell
FD=build/sec-phone-services-qemu-shell/Build/GalaxyA05-LabShell/DEBUG_GCC/FV/A05_LAB_SHELL.fd
python3 tests/check_phone_shell.py --a05-emulator "$EMU" "$FD" --capture build/a05-shell.png \
  --capture-handoff build/a05-handoff.png
```

Para abrir una sesión interactiva, usar una terminal de al menos 80 columnas y 50 filas.

```sh
python3 tests/check_phone_shell.py --a05-emulator "$EMU" "$FD" --interactive
```

Probar `mode`, `memmap` y `ver`. Con `exit 0`, la Shell devuelve el control a BDS y la CPU espera. Para salir de QEMU, pulsar Ctrl+A y después X. La sesión usa el puerto serie virtual PL011. El único sistema de archivos es el volumen de firmware de solo lectura, sin discos ni red. Para ejecutar el conjunto de pruebas con el DTB local, añadir `local/board.dtb` después de `"$FD"`. Para RELEASE, compilar con `--release` y sustituir `DEBUG_GCC` por `RELEASE_GCC`.

## Cómo interpretar la RAM

Estos valores proceden de una ejecución DEBUG en EL1 con la máquina de 4 GiB. Los recuentos libres dependen de los módulos cargados y del momento de la consulta.

| Medición | MiB | Cómo se obtiene |
| --- | ---: | --- |
| Bancos declarados | 3 631,238 | 929 597 páginas en 20 rangos del DTB |
| Páginas reservadas dentro de esos bancos | 25,371 | 6 495 páginas |
| Total de `memmap` | 3 605,867 | Bancos menos reservas |
| Libres durante A05SelfTest | 3 593,766 | `GetMemoryMap` antes de iniciar la Shell |
| Libres durante `memmap` | 3 591,785 | 919 497 páginas, 3 766 259 712 bytes |
| Memoria convencional al terminar los servicios de arranque | 3 591,570 | Mapa entregado al cargador de prueba en una sesión separada |

El [comando de TianoCore](https://github.com/tianocore/edk2/blob/2970e5699ba6267f3384ffab20f96647578aebc8/ShellPkg/Library/UefiShellDebug1CommandsLib/MemMap.c) muestra en «Total Memory» un entero en MB y el valor en bytes. La tabla convierte los bytes a MiB. La diferencia entre los 4 GiB de la máquina y la suma de los bancos ya queda fuera del inventario de SEC. Solo se descuentan las reservas que se solapan con bancos declarados. El perfil de placa mantiene su [límite de 64 MiB para DXE](emulacion.md#cuánta-ram-ve-el-firmware).

## Qué se comprueba

1. El [arnés](../tests/shell_fixture.py) añade bajo `/chosen` un [simple-framebuffer](https://www.kernel.org/doc/Documentation/devicetree/bindings/display/simple-framebuffer.yaml) de 720 × 1600, formato `x8r8g8b8` y paso de 2880 o 2944 bytes por fila. SEC valida esos datos, el framebuffer heredado y las reservas del ensayo de RAM antes de dibujar.
2. El [controlador propio](../A05Pkg/Drivers/A05Gop/Gop.c) publica un único modo del [protocolo GOP](https://uefi.org/specs/UEFI/2.11/12_Protocols_Console_Support.html). La biblioteca `FrameBufferBltLib` realiza las operaciones de dibujo. Los controladores de consola de TianoCore envían texto al panel y al puerto serie virtual.
3. [BDS](../A05Pkg/Drivers/A05Bds/Console.c) conecta ambas consolas, selecciona 80 × 50 y muestra la medición de A05SelfTest. Resuelve la ruta completa de cada aplicación en el volumen de firmware y la entrega a `LoadImage`.
4. La [prueba](../tests/check_phone_shell.py) escribe comandos por serie y valida la respuesta, el mapa completo de `memmap`, las marcas de ejecución, la integridad del DTB y el retorno de la aplicación. Mediante QMP lee la superficie antes y después de los comandos. Compara los píxeles visibles de los dos pasos de fila y verifica las guardas a ambos lados.
5. Cada árbol y compilación cubre cuatro regresos a BDS, cuatro salidas de los servicios de arranque y 26 rechazos de descripciones inválidas en EL1 y EL2. Con el árbol público y el reconstruido de fábrica en DEBUG y RELEASE se completaron 136 casos, incluidos 16 regresos satisfactorios a BDS y 16 traspasos al cargador.

## Probar la entrega de memoria a un cargador

En la sesión interactiva se puede ejecutar [A05Handoff.efi](../A05Pkg/Applications/Handoff/Handoff.c). El controlador oficial [FvSimpleFileSystemDxe](https://github.com/tianocore/edk2/tree/2970e5699ba6267f3384ffab20f96647578aebc8/MdeModulePkg/Universal/FvSimpleFileSystemDxe) expone los archivos EFI de ese mismo volumen en `FS0:`.

```text
map -r
ls fs0:\A05Handoff.efi
fs0:\A05Handoff.efi
```

La aplicación guarda el modo GOP, registra la notificación de salida y pide el mapa con `GetMemoryMap`. A continuación invoca [ExitBootServices](https://uefi.org/specs/UEFI/2.11/07_Services_Boot_Services.html#efi-boot-services-exitbootservices). En una sesión nueva se puede usar `fs0:\A05Handoff.efi -retry` para que la primera clave caduque al asignar una página adicional. Tras recibir `EFI_INVALID_PARAMETER`, el cargador vuelve a pedir el mapa y usa la clave nueva. En ambos casos se exige una sola notificación de salida.

Al finalizar ya no se puede escribir en la Shell. El cargador consulta la hora mediante los servicios de ejecución, pinta una [franja verde](assets/qemu-handoff.png) en el caso normal o azul tras reintentar y deja la CPU en espera. Usa la dirección y el paso de fila guardados antes de salir. La franja aparece en la captura de QMP. Para cerrar la máquina virtual desde el terminal, usar Ctrl+A y después X.

El [verificador](../tests/exit_report.py) lee en `x19` la dirección del informe de 128 bytes. En la misma página se guarda el mapa de la primera aplicación y en las 16 siguientes se reserva espacio para el mapa final. La prueba contrasta los rangos, el tipo de memoria del cargador y de las tablas, las dos sumas CRC, la retirada de las interfaces de arranque y la posición de la franja. El código de A05SelfTest se comprueba contra el primer mapa porque sus páginas se pueden reasignar cuando la aplicación devuelve el control.

Esta prueba finaliza en la aplicación de laboratorio. El [ensayo con Linux](linux.md) comprueba por separado el traspaso a un sistema operativo en QEMU.

El formato y el paso de fila se proporcionan expresamente para QEMU. En el arranque real, los [bordes de las franjas](pantalla.md#paso-de-fila-observado) respaldan el paso de 2944 bytes. El orden de canales sigue abierto. La captura procede de la memoria de la máquina virtual. En el teléfono ya se observaron las [marcas del perfil mínimo](hardware.md) sobre el panel que inicializó LK. Quedan por probar GOP y la entrada física. El [empaquetador](paquetes.md) rechaza este perfil.

## Ensayar el cambio del enlace eMMC

Después de `map -r`, `fs0:\A05Handoff.efi -timing` ejecuta el [modelo de registros de P15](registros-enlace.md). En RAM comprueba 529 pasos y cinco fallos. La salida satisfactoria incluye `A05 SIM REGS 529 DDR 47999985 FAST 191999939 BACK 1`. Las frecuencias son nominales.

Después de `map -r`, ejecutar `fs0:\A05Handoff.efi -linksim`. El [ensayo de ida y vuelta](cambio-enlace.md) reúne los ajustes simulados de HS200 y HS400 con el control de estado y datos. El resultado esperado incluye `A05 SIM DDR HS200 HS400 DDR STEPS 31 PAGE 4096 BACK 1`. Se usa una página privada en RAM.

## Verificar las escrituras cortas en RAM

La [carga de escritura de One UI](almacenamiento.md#escritura-corta-desde-one-ui) se puede ensayar en el perfil `qemu-shell`. [RamWrite.c](../A05Pkg/Applications/Handoff/RamWrite.c) usa una instancia privada de `EFI_BLOCK_IO_PROTOCOL`. Sus funciones solo copian memoria de una asignación de la aplicación. La instancia no se publica, no busca otros dispositivos y no acepta destinos por parámetro. El empaquetador de Android rechaza este perfil. Los perfiles de eMMC del teléfono mantienen la escritura bloqueada.

```text
map -r
fs0:\A05Handoff.efi -qd1ram
fs0:\A05Handoff.efi -qd1fault
```

La primera variante ejecuta tres rondas. Cada ronda contiene 16 peticiones de 1 MiB, 128 de 128 KiB y 256 de 4 KiB. Los datos, la semilla de cada fila y las posiciones relativas siguen el [ensayo de Android](../tools/a05_read_bench.c). La ventana de 256 MiB comienza llena de `0xCC` para detectar cambios fuera de los destinos. La aplicación prepara los datos, solicita una escritura síncrona por vez y conserva una copia temporal de cada fila. `FlushBlocks` transfiere la fila completa a la ventana de RAM. Después lee todos los bloques y compara cada byte. Esta copia no representa persistencia ni predice el tiempo de sincronización de la tarjeta.

La prueba rechaza llamadas con un identificador de medio incorrecto, un LBA fuera de rango, una solicitud desordenada, una longitud nula o un búfer ajeno a la fila. También prueba la lectura prematura y las llamadas a `FlushBlocks` fuera de secuencia. Cinco páginas con patrón de control separan las áreas. La aplicación limpia y libera 289 MiB más esas cinco páginas al terminar.

* `-qd1ram` debe finalizar con `A05 RAM VERIFIED 103809024 BYTES 7DC8F87F`. El CRC32 corresponde a **toda la ventana**, incluidos los huecos. Cada línea `ROW` indica la ronda, los bytes por operación, el número de solicitudes, el CRC32 de los desplazamientos y el de los datos de la fila.
* `-qd1fault` cambia un bit del byte 2048 de la última página después de copiar la última fila. Debe aparecer `A05 RAM MISMATCH 3 4096 256` y la Shell debe recibir `EFI_CRC_ERROR`. No se emite la línea de éxito.

Para repetirlo en la PC, usar los FD de la primera sección y el [arnés](../tests/check_ram_write.py). El [cálculo independiente de la PC](../tests/ram_write_plan.py) reconstruye las nueve filas y la ventana final.

```sh
for forma in mblocks ranks contiguous; do
  python3 tests/check_ram_write.py "$FD" --a05-emulator "$EMU" --ram-shape "$forma"
done
```

Los [resultados de QEMU](results/qemu-ram-write.json) cubren DEBUG y RELEASE, el árbol sintético y el de fábrica, las tres descripciones de RAM y la entrada en EL1 y EL2. En cada combinación se inició una segunda máquina con los mismos comandos y argumentos adicionales que causan el retorno antes de reservar memoria. Los mapas de ambas máquinas coincidieron antes y después de cada prueba. En DEBUG con `ranks` o `contiguous` los dos arranques añadieron la misma página de 4 KiB a `BS_Data` de la Shell. El monitor verificó que las máquinas carecían de discos. No se calcularon tiempos de eMMC.

### Contador de escrituras y vaciado en RAM

En la Shell de laboratorio, `-qd1clock` ejecuta el mismo plan de 99 MiB con el contador de `TimerLib`. `-qd1clockfault` altera el último bloque como `-qd1fault`. Ambos usan únicamente la asignación privada. La [prueba de escritorio](../tests/check_ram_write.py) exige una máquina sin discos. **El firmware para el teléfono sigue sin implementar escrituras de sectores.**

* El tiempo de cada operación abarca una sola llamada síncrona a `WriteBlocks`. El tiempo de fila incluye también el trabajo entre llamadas. La primera invocación de `FlushBlocks` se cronometra por separado, como [el control con `fdatasync`](../tools/a05_read_bench.c). La validación, la segunda invocación deliberadamente inválida y el ordenamiento de las muestras quedan fuera de los tres intervalos.
* El contador debe avanzar desde 0 hasta el máximo de 64 bits a una frecuencia entre 1 MHz y 1 GHz. La aplicación comprueba el orden de las muestras aun si el contador vuelve a cero. Rechaza llamadas de cero pulsos o de más de un segundo, operaciones que terminen pasados cuatro segundos de fila y tiempos de fila o vaciado superiores a cinco segundos. También rechaza un vaciado de cero pulsos.
* Solo después de comprobar cada byte leído, el CRC de toda la ventana, la limpieza y la liberación de la asignación se imprimen `A05 RAM HZ` y nueve líneas `A05 RAM T`. Cada una contiene el índice de fila desde 1, el tiempo de fila, p50, p95 y el tiempo del vaciado, en pulsos. Los percentiles usan los rangos 8 y 16, 64 y 122, 128 y 244. Un fallo en la última comprobación descarta todos los tiempos. Las líneas `ROW` anteriores sirven para localizar el fallo.

#### Dos comprobaciones independientes

En el [informe de la prueba](results/qemu-ram-clock.json), `diskless_shell` recoge la frecuencia del contador virtual de QEMU, 62,5 MHz. Se verificaron 24 arranques cronometrados con ambas compilaciones, dos árboles, EL1 y EL2 y tres formas de RAM. Otras ocho ejecuciones conservaron las órdenes sin temporizador. Cada arranque activo ejecutó un caso completo y el error tardío en la operación 1200, intercalados con la [simulación del enlace](cambio-enlace.md). Los mapas de memoria coincidieron con los de 32 controles. El informe omite las velocidades de copia de RAM.

Por separado, `replay` registra los [ensayos de los objetos AArch64](../tests/check_write_replay.py) con un [contador simulado](../tests/ReplayRamClock.c) de 13 MHz. La instancia privada de Block I/O realiza las copias y lecturas de verificación. Los tiempos inyectados proceden de la [traza de escritura de One UI](results/oneui-trace-write.jsonl) o de las pruebas de límites. Cada recorrido completo consume 2427 lecturas del contador, dos por solicitud y tres por fila. El tiempo sobrante de la fila se coloca después de la última llamada. El vaciado conserva su propio intervalo.

| Entrada del contador | 1 MiB | 128 KiB | 4 KiB |
| --- | ---: | ---: | ---: |
| Llamadas a `pwrite`, margen en pulsos por operación | −20 983 | +89 | −55 |
| Desde el primer envío hasta la última finalización, margen en pulsos | −11 880 | +1435 | +876 |
| Mediana de los pulsos separados de `fdatasync` por fila | 220 | 216 | 223 |

Se compara cada tamaño con los [tres límites de la prueba corta](almacenamiento.md#presupuesto-de-tiempo-por-fila) usando el menor margen de caudal, p50 y p95. El segundo ensayo conserva los [intervalos de bloque](tiempos-bloque.md#cómo-interpretar-el-margen) y quita el tiempo externo a esos intervalos. En 1 MiB, el p95 del bloque excedía el objetivo en unos 914 µs. Este cálculo describe las esperas registradas en One UI. La RAM no modela la programación de las celdas ni la persistencia de los datos en la eMMC.

Por compilación hubo siete recorridos completos y 16 paradas previstas. Se comprobó el límite exacto y un pulso de exceso en cada indicador. Se provocaron saltos de reloj, errores al reservar y liberar páginas y alteraciones en una página de control, la última lectura y un byte de la ventana fuera de los destinos. El entorno comprobó la puesta a cero de la asignación antes de liberarla y repitió un recorrido tras los fallos.

Para repetir el informe completo, conservar ambos árboles de compilación con sus objetos y bibliotecas. Además de los requisitos de la Shell se necesitan `aarch64-linux-gnu-gcc`, las bibliotecas estáticas de Linux AArch64, `qemu-aarch64` y el DTB de fábrica. Se pueden omitir juntos `--board` y `--a05-emulator` para repetir solo la inyección de tiempos. Las huellas del FD pueden cambiar con el directorio de compilación.

```sh
ws=$(mktemp -d)
python3 tools/build_sec_qemu.py --edk2 "$EDK2" --phone --services qemu-shell --workspace "$ws"
python3 tools/build_sec_qemu.py --edk2 "$EDK2" --phone --services qemu-shell --workspace "$ws" --release
base="$ws/Build/GalaxyA05-LabShell"
python3 tests/check_write_replay.py "$base/RELEASE_GCC/FV/A05_LAB_SHELL.fd" \
  "$base/DEBUG_GCC/FV/A05_LAB_SHELL.fd" --edk2 "$EDK2" --board "$STOCK/board.dtb" --a05-emulator "$EMU"
python3 -m unittest discover -s tests -p 'test_write_replay.py'
```

## Ensayar la selección de fase HS400

Tras `map -r`, ejecutar `fs0:\A05Handoff.efi -hs200` para el [ensayo de CMD21](enlace-emmc.md#calibración-simulada-de-hs200). Las dos líneas `A05 SIM` indican el flanco, el centro, el ancho de la franja y las palabras de prueba, seguidas por los seis fallos simulados que se rechazaron.

Para HS400, ejecutar `fs0:\A05Handoff.efi -strobe`. Las dos líneas `A05 SIM` muestran la elección para un conjunto artificial de respuestas y el rechazo de tres fallos. El [ensayo de estrobo](enlace-emmc.md#calibración-simulada-del-estrobo-de-lectura) solo funciona en la Shell de laboratorio y conserva el aislamiento de la eMMC.

## Probar cada palabra libre

En [este arranque DEBUG con dos rangos de 2 GiB](results/qemu-ram-ranks.json), el cargador comprobó **3 766 034 432 bytes** libres después de salir de los servicios de arranque. Son 919 442 páginas de 4096 bytes en 26 regiones. En EL1 y EL2 se verificaron por separado las 470 754 304 palabras de 64 bits. El resultado corresponde a la máquina virtual. El A05 físico sigue pendiente de prueba.

La Shell había contado 919 498 páginas libres al pedir `memmap` como primer comando. El ensayo de la captura anterior consulta el modo de texto y ejecuta `echo` antes de `memmap`, y obtuvo 919 497 páginas. Después se carga otra aplicación y se reserva espacio para el mapa definitivo. La cobertura de la prueba se calcula sobre ese último mapa.

Se completaron 24 ensayos sin discrepancias y cuatro controles con un error provocado. El árbol sintético y el de fábrica dieron los mismos recuentos en EL1 y EL2. Cada cifra es el número de páginas que se escribieron y se leyeron dos veces.

| Descripción de RAM | DEBUG | RELEASE |
| --- | ---: | ---: |
| 20 intervalos de LK | 919 441 | 919 463 |
| Dos rangos de 2 GiB | 919 442 | 919 464 |
| Un rango de 4 GiB | 919 442 | 919 464 |

Para repetir la prueba usar el mismo FD de Shell, un anfitrión Linux de 64 bits little-endian, un compilador C nativo (`cc`) y al menos 4 GiB libres en `/dev/shm`, además de la memoria del emulador. Cada ejecución crea un archivo temporal privado de RAM compartida y lo elimina al cerrar QEMU. No se conecta almacenamiento del teléfono.

```sh
python3 tests/check_phone_ram.py --a05-emulator "$EMU" --ram-shape ranks "$FD" \
  --report build/a05-ram.json
python3 tests/check_phone_ram.py --a05-emulator "$EMU" --ram-shape ranks "$FD" \
  --inject --report build/a05-ram-fault.json
```

1. [El arnés](../tests/check_phone_ram.py) abre la Shell y ejecuta `A05Handoff.efi -ramtest`. La aplicación espera una señal del arnés. Si se ejecuta a mano en la consola interactiva, se quedará esperando. El anfitrión detiene la máquina, comprueba la salida de servicios y coteja cada descriptor con el DTB antes de dar la señal.
2. [El cargador AArch64](../A05Pkg/Applications/Handoff/RamTest.c) escribe en todas las páginas de tipo [EfiConventionalMemory](https://uefi.org/specs/UEFI/2.11/07_Services_Boot_Services.html#memory-allocation-services). En cada palabra de 64 bits guarda su dirección física combinada con una máscara mediante XOR. Las regiones permanecen escritas a la vez para que dos direcciones que compartan memoria produzcan un error. El cargador lee cada valor, escribe su complemento y vuelve a leerlo.
3. En cada patrón, [un segundo programa](../tests/fixtures/read-guest-ram.c) contrasta de forma independiente todas las palabras usando el [archivo de memoria de QEMU](https://www.qemu.org/docs/master/system/invocation.html). Se comprueban 1 064 886 272 bytes situados a partir de `0x100000000` en el caso DEBUG con dos rangos. La RAM empieza en `0x40000000`, por lo que el último GiB de la máquina utiliza direcciones de más de 32 bits.
4. El anfitrión compara también las reservas y los huecos fuera de los bancos. Se verifica aparte la reserva de pantalla de 16 449 536 bytes y la única franja permitida tras el éxito. La palabra situada justo debajo de la pantalla pertenece a la memoria libre y recibe ambos patrones.
5. Con `--inject` el anfitrión cambia un único bit de la última palabra libre después de comprobar el primer patrón, con QEMU detenido. Se exige que el cargador indique la dirección exacta, el valor esperado, el valor leído y `EFI_DEVICE_ERROR`. [En el control DEBUG](results/qemu-ram-fault.json) se detectó el cambio en `0x13f8a7ff8` desde ambos niveles de excepción.

## Apagado y reinicio en el emulador

[El ensayo de energía](../tests/check_phone_power.py) comprueba la llamada UEFI [ResetSystem](https://uefi.org/specs/UEFI/2.11/08_Services_Runtime_Services.html) desde la Shell y desde el cargador de prueba tras `ExitBootServices`. Se usa el mismo FD de Shell que en las pruebas anteriores. El [resumen de una ejecución DEBUG](results/qemu-power.json) recoge las llamadas de EL1 y EL2. **Este comando solo controla QEMU.** El A05 en modo Download permanece fuera del alcance de la prueba.

```sh
python3 tests/check_phone_power.py --a05-emulator "$EMU" --ram-shape ranks "$FD" \
  --report build/a05-power.json
```

| Petición desde la [Shell de TianoCore](https://github.com/tianocore/edk2/blob/2970e5699ba6267f3384ffab20f96647578aebc8/ShellPkg/Library/UefiShellLevel2CommandsLib/Reset.c) | Opción de A05Handoff.efi | Última función PSCI en `x0` | Motivo en QMP |
| --- | --- | --- | --- |
| `reset -s` | `-shutdown` | `SYSTEM_OFF` (`0x84000008`) | `guest-shutdown` |
| `reset -c` | `-cold` | `SYSTEM_RESET` (`0x84000009`) | `guest-reset` |
| `reset -w` | `-warm` | `SYSTEM_RESET` (`0x84000009`) | `guest-reset` |

La biblioteca oficial [ArmPsciResetSystemLib](https://github.com/tianocore/edk2/blob/2970e5699ba6267f3384ffab20f96647578aebc8/ArmPkg/Library/ArmPsciResetSystemLib/ArmPsciResetSystemLib.c) consulta primero si se admite `SYSTEM_RESET2` para el reinicio en caliente. Con este modelo se observan dos llamadas SMC y la última es un reinicio normal. Queda sin probar un reinicio en caliente que conserve el estado.

El arnés pide a QEMU que mantenga la máquina detenida al recibir ambas clases de petición (`-no-reboot -no-shutdown`). Comprueba el [evento del invitado](https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html#event-SHUTDOWN), la instrucción `SMC #0` en una región de código de tiempo de ejecución, el valor de `x0` y la traza del nivel de excepción correspondiente. Para la segunda ruta exige además la salida satisfactoria de los servicios de arranque antes de la primera llamada PSCI. En total se verificaron 144 peticiones en DEBUG y RELEASE con ambos niveles de excepción, los dos árboles de prueba y las tres descripciones de RAM. El caso normal de A05Handoff.efi sigue terminando en espera.
