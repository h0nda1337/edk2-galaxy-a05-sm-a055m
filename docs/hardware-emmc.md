# Lectura física de la eMMC en el SM-A055M

## P15 en el teléfono

El 31 de diciembre de 2026 UTC el [perfil `emmc-pll`](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/tree/099ee103119a3e7e8af933e4dd3c7dc23a05898c) repitió la prueba de P14. **La GPT primaria declara una cabecera de 512 bytes.** El campo `Z512` explica el rechazo del perfil inicial, que exigía 92 bytes. No se cambió la tabla de particiones.

| Lectura QD1 | P15 en MB/s | Meta en MB/s | p50 de P15 en µs | Meta p50 en µs | p95 de P15 en µs | Meta p95 en µs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 16 × 1 MiB secuencial | 84,108 | 289,478 | 12 431,308 | 3595,769 | 12 719,000 | 3851,077 |
| 128 × 128 KiB secuencial | 83,268 | 215,914 | 1569,616 | 598,770 | 1570,154 | 654,538 |
| 256 × 4 KiB aleatoria | 27,428 | 21,344 | 130,154 | 175,154 | 186,770 | 232,000 |

Las cifras son medianas de tres rondas en un único arranque. La lectura aleatoria superó la [referencia de One UI](almacenamiento.md#referencia-para-la-prueba-corta-de-edk-ii) en caudal y en los dos percentiles. Las lecturas secuenciales quedaron por debajo del objetivo. La referencia se tomó en F2FS. P15 leyó una ventana de `super` y comprobó sus datos con la misma secuencia que P14. El [control EROFS](control-sistema.md) cubre esas posiciones en One UI.

La [transcripción de una fotografía](results/a05-pll-panel.json) conserva las cuatro líneas. El [registro de la prueba](results/a05-pll-hardware.json) separa los datos mostrados de los controles deducidos del código. Con `V1 X3`, DXE había validado la GPT primaria y la muestra de fábrica, comparado 33 MiB por DMA contra PIO y verificado 99 MiB cronometrados. El [análisis de los campos de reloj](reloj-emmc.md#resultado-físico-de-p15) mantiene la frecuencia efectiva como desconocida.

Se envió únicamente `boot.img` en las dos transferencias. El diagnóstico terminó de instalarse a las 02:41:23 UTC y el original se restituyó a las 02:42:57. A las 02:44:02 ADB indicó arranque terminado, configuración conservada y versión `A055MUBUGDZB2` para sistema y arranque. La comprobación usó los paquetes locales, las respuestas de transporte y ADB. No se releyó la partición instalada. El diagnóstico de EDK II solo midió lecturas.

```sh
python3 tools/audit_emmc_read.py docs/results/a05-pll-panel.json
python3 tools/compare_emmc_read.py docs/results/a05-pll-panel.json
python3 -m unittest discover -s tests -p 'test_p15_hardware.py'
```

## P14 en el teléfono

El **31 de diciembre de 2026 UTC** el [perfil `emmc-observe`](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/tree/74576db661b30a560ad7f6dc0a0f406d384dcddb) completó la primera prueba de rendimiento de lectura en la eMMC del SM-A055M. **La lectura aleatoria de 4 KiB cumplió las tres metas de One UI.** Las dos filas secuenciales quedaron por debajo del caudal objetivo y superaron los tiempos de respuesta objetivo. No se midió escritura de EDK II en la tarjeta.

| Lectura QD1 | MB/s P14 | MB/s meta | p50 P14 (µs) | p50 meta (µs) | p95 P14 (µs) | p95 meta (µs) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 16 × 1 MiB secuencial | 84,108 | 289,478 | 12 431,462 | 3595,769 | 12 718,462 | 3851,077 |
| 128 × 128 KiB secuencial | 83,265 | 215,914 | 1569,770 | 598,770 | 1570,462 | 654,538 |
| 256 × 4 KiB aleatoria | **27,354** | 21,344 | **130,077** | 175,154 | **186,539** | 232,000 |

Cada columna recoge la mediana de tres rondas. Son 1200 llamadas a `ReadBlocks` con una sola pendiente y **99 MiB cronometrados y comprobados**. El contador de tiempo marcó 13 MHz. Las velocidades están en MB/s decimales. La [meta original](almacenamiento.md#referencia-para-la-prueba-corta-de-edk-ii) usa un archivo de One UI sobre F2FS. P14 lee bloques directamente en la ventana de sistema de `super`. Frente a esa referencia, 4 KiB ganó un 28,16 % de caudal y redujo p50 y p95 en un 25,74 % y un 19,60 %. Son los resultados de un arranque con una muestra acotada, sin extrapolarlos al rendimiento de todas las aplicaciones.

El [control de One UI en EROFS](control-sistema.md) usa la misma zona y secuencia de posiciones que P14. En orden de la tabla obtuvo 112,598, 74,413 y 22,048 MB/s. P14 mejoró las tres métricas en 128 KiB y 4 KiB frente a ese control. En 1 MiB mejoró solo el p95 (12,718 frente a 13,601 ms). Este control ayuda a distinguir el efecto de cambiar de zona y de ruta de lectura. Las metas siguen siendo las de F2FS.

### Qué demuestra el panel

La [primera toma](results/a05-observe-pio.json) muestra `V0 PIO` y `CHECK FACTORY SAMPLE`. El encabezado de preparación conserva el valor inicial de `V`. Las otras dos tomas muestran el **mismo resultado de una ejecución**.

```text
A05P14 122142720 H01 T57 R8 L0A C02200199 P0101 G0 V1 X3
SEQ 1M 84.108 MB/S P50 12431462 P95 12718462 NS
SEQ 128K 83.265 MB/S P50 1569770 P95 1570462 NS
RND 4K 27.354 MB/S P50 130077 P95 186539 NS F00C65D40
```

* Se compararon tres lecturas del LBA 1. La [comprobación de GPT](../A05Pkg/Drivers/A05Dxe/Gpt.c) aceptó la cabecera primaria, su CRC y el arreglo de entradas. `V1` implica una cabecera de 93 a 512 bytes con extensión nula, arreglo en LBA 2 y entradas de 128 bytes. La marca 8 exigía 92 bytes exactos. Si la tabla se mantuvo, esa diferencia basta para explicar `GPT LAYOUT`. El panel omite el tamaño exacto. No se modificó la GPT.
* [El controlador](../A05Pkg/Drivers/A05Dxe/ReadTest.c) comprobó la geometría LP, cotejó la referencia PIO de 17 MiB con los CRC de fábrica y comparó 33 MiB por DMA antes de medir. [Cada fila cronometrada](../A05Pkg/Drivers/A05Dxe/Rounds.c) se cotejó byte por byte fuera del cronómetro. Solo se publican las tres filas si se completan las comprobaciones y se restaura el host. La secuencia se deduce del código que dibuja el panel. No se registró cada operación ni se conservan las nueve filas originales.
* `H01` y `C02200199` concuerdan con [DDR52](enlace-emmc.md#qué-se-observó). `T57` anuncia HS200 y HS400 a 1,8 V. `P0101 G0` identifica `syspll1_d2` y `msdcpll_ck` con las compuertas observadas en cero. Esos campos coincidieron en tres instantes. Ni el panel ni el [auditor](../tools/audit_emmc_read.py) miden la frecuencia efectiva de la tarjeta o la tensión. `F00C65D40` corresponde al temporizador.

### Repetir la comprobación en la PC

[Registro de la prueba](results/a05-observe-hardware.json) · [Muestras del panel](results/a05-observe-panel.json) · [Segunda rejilla](results/a05-observe-repeat-grid.json) · [Ensayos virtuales del mismo FD](results/qemu-storage-observe.json)

La calibración partió del texto visible. El lector muestreó 2695 celdas en la preparación y 7105 en cada vista del resultado. Los 203 caracteres finales coinciden en las dos vistas, sin corregir glifos. Los intervalos de umbral RGB que conservan todas las celdas son 240–243, 222–231 y 228–237 respectivamente. Se conserva un solo juego de máscaras para las dos últimas vistas. Las fotografías y los registros USB son privados. Para comprobar las máscaras y los cálculos solo hace falta el repositorio.

```sh
panel=docs/results/a05-observe-panel.json
python3 tools/audit_emmc_read.py "$panel"
python3 tools/compare_emmc_read.py "$panel"
python3 -m unittest discover -s tests -p 'test_p14_hardware.py'
```

En el equipo con los originales y Pillow, estas órdenes vuelven a muestrear las tres tomas y comprueban que las dos vistas finales producen las mismas máscaras. El auditor verifica la coherencia aritmética y conserva `hardware_verified=false` porque el texto por sí solo no demuestra el origen físico.

```bash
python3 tools/read_emmc_photo.py "$PREPARACION" docs/results/a05-observe-pio.json | diff -u docs/results/a05-observe-pio.json -
python3 tools/read_emmc_photo.py "$FINAL_A" "$panel" | diff -u "$panel" -
python3 tools/read_emmc_photo.py "$FINAL_B" docs/results/a05-observe-repeat-grid.json |
  python3 -c 'import json,sys; a=json.load(open(sys.argv[1])); b=json.load(sys.stdin); sys.exit(a["cells"] != b["cells"] or a["lines"] != b["lines"])' "$panel"
```

### Restauración tras P14

Samloader 2.2.0 por VCOM terminó ambas transferencias con código cero. Cada TAR contenía únicamente `boot.img`. Se enviaron 110 592 bytes para el diagnóstico y 33 554 432 bytes para restaurar la imagen original. El diagnóstico de lectura no envió comandos para escribir datos en la tarjeta. Las dos transferencias sí escribieron `boot`. No se solicitó formateo ni reparticionado.

Tras el reinicio, ADB indicó `sys.boot_completed=1`, animación detenida, sistema y arranque `A055MUBUGDZB2`, dispositivo aprovisionado y configuración de usuario completada. Se verificaron las huellas de los paquetes y de ambas imágenes locales. No se releyó la partición instalada para cotejarla byte por byte.

## Capacidad y primera lectura

El **30 de diciembre de 2026** se ejecutó en el teléfono el [perfil `emmc-clock`](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/tree/bd08a3a34d9c16fd00f48e9eec549a860ba704a9). DXE mostró estos cuatro renglones.

```text
A05 EMMC 122142720 SECTORS 58.2 GIB HS PIO QD1
STOP  GPT LAYOUT
CFG 02200199  MODE 1 CKPDN 0 RST 0 CKSTB 1
CMD17 EVT 00001100 R1 00000900 SET 1 BACK 1
```

El campo `SEC_COUNT` de EXT_CSD dio **122 142 720 sectores de 512 bytes**, equivalentes a 62 537 072 640 bytes o 58,2421875 GiB de área de usuario. El indicador HS procede de `HS_TIMING & 15 == 1`. No mide la frecuencia de bus ni el caudal.

1. La [comprobación del reloj](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/blob/bd08a3a34d9c16fd00f48e9eec549a860ba704a9/A05Pkg/Drivers/A05Dxe/HostClock.c) encontró el controlador estable con la salida local deshabilitada. `SET 1` indica que se solicitó la salida. `BACK 1` confirma la lectura posterior de la configuración inicial y el número de bloques en el controlador. La reposición de Android es un paso independiente.
2. [MSDC0](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/blob/bd08a3a34d9c16fd00f48e9eec549a860ba704a9/A05Pkg/Drivers/A05Dxe/Msdc.c) completó CMD8 y un CMD17 por PIO. Los indicadores de respuesta y datos en `0x1100` y la respuesta `0x900` concuerdan con esa ruta. [CheckTable](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/blob/bd08a3a34d9c16fd00f48e9eec549a860ba704a9/A05Pkg/Drivers/A05Dxe/ReadTest.c#L120-L145) solo puede mostrar esa parada después de leer el LBA 1.
3. Al menos un campo de la cabecera incumplió una condición de la marca 8. Se detuvo antes de verificar el CRC, leer el arreglo de entradas, entrar en `super`, iniciar DMA o medir tiempos. El mensaje agrupa varias causas y por sí solo no indica daños en la GPT. No se intentó repararla.

Se cotejaron los [147 caracteres del panel](results/a05-clock-panel.json) mediante 5145 muestras. Para compensar la perspectiva se usaron dos tramos en las líneas largas. La calibración partió del texto visible. Los mismos caracteres se obtuvieron con umbrales de 234 a 239. La foto permanece privada. [Registro de la prueba y restauración](results/a05-clock-hardware.json) · [Simulación del mismo binario](results/qemu-storage-clock.json).

```sh
python3 tools/read_emmc_photo.py "$FOTO_RELOJ" docs/results/a05-clock-panel.json
```

Samloader 2.2.0 por VCOM confirmó el envío de 110 592 bytes al instalar el candidato y de 33 554 432 bytes al restituir el original. En ambos casos se envió únicamente `boot.img`. ADB confirmó arranque completo, sistema e imagen de arranque `A055MUBUGDZB2` y configuración de usuario completada. No se ordenó ningún borrado ni se leyó la partición de arranque instalada para verificarla byte a byte.

## Primer ensayo con la marca 7

El 30 de diciembre de 2026, el perfil `emmc-dma` arrancó hasta DXE en el Galaxy A05. Bajo las siete franjas apareció texto dibujado por el propio firmware sobre la pantalla de LK.

```text
A05 EMMC  READ ONLY  CHECKING HOST
STOP  HOST CLOCK OR MODE
```

**El controlador se detuvo antes de enviar un comando a la eMMC.** En ese ensayo quedaron pendientes la capacidad, el modo de la tarjeta, el caudal y la latencia. [Registro del ensayo](results/a05-emmc-hardware.json) · [Versión del código](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/tree/af809bf38c849029afedd90247a711c16e2fc14f) · [Matriz del mismo FD en QEMU](results/qemu-storage-dma.json).

## Qué se deduce de la pantalla

1. [El controlador de DXE](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/blob/af809bf38c849029afedd90247a711c16e2fc14f/A05Pkg/Drivers/A05Dxe/ReadTest.c#L300-L320) abrió la pantalla y asignó memoria. El texto se distingue con el paso de 736 píxeles que se había [inferido de las franjas](pantalla.md#paso-de-fila-observado).
2. [A05CardOpen](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/blob/af809bf38c849029afedd90247a711c16e2fc14f/A05Pkg/Drivers/A05Dxe/Msdc.c#L200-L233) aceptó la frecuencia del contador y obtuvo una lectura del registro `MSDC_CFG` de MSDC0 en `0x11230000`. La condición de parada equivale a `(valor & 0x87) != 0x83`. Uno o varios de los bits MODE, CKPDN, RST y CKSTB no tenían el estado esperado. Esta versión dejó el valor fuera de la pantalla. Tanto el caso virtual `off` como `gated` reproducen el mensaje con valores distintos.
3. Esa rama precede a la escritura de registros, la selección de PIO y CMD8 para leer EXT_CSD. [El cierre](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/blob/af809bf38c849029afedd90247a711c16e2fc14f/A05Pkg/Drivers/A05Dxe/Msdc.c#L297-L317) omite la restauración del host si no llegó a abrirlo. Se infieren cero órdenes de tarjeta y cero arranques de DMA por el flujo del código. No hubo traza eléctrica del bus. El mensaje por sí solo no diagnostica una avería del almacenamiento.

## Verificar el texto sin publicar la fotografía

Se calibró una rejilla por renglón sobre la fotografía orientada. Cada carácter ocupa 5 × 7 celdas, con una columna de separación. Se tomó un píxel del centro de cada celda y se marcó como blanco si sus tres canales alcanzaban 232. Las 2030 muestras binarias de los 58 caracteres, incluidos los espacios, coincidieron exactamente con los caracteres de [Screen.c](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/blob/af809bf38c849029afedd90247a711c16e2fc14f/A05Pkg/Drivers/A05Dxe/Screen.c). El lector rechaza cualquier carácter desconocido. Es una rejilla calibrada para esta toma, no una prueba de procedencia.

El [registro público](results/a05-emmc-panel.json) contiene la rejilla, máscaras de 35 bits y los dos renglones. Para volver a obtenerlo del original local se necesita Pillow. El segundo comando solo necesita los archivos del repositorio.

```sh
python3 tools/read_emmc_photo.py "$FOTO_LOCAL" docs/results/a05-emmc-panel.json
python3 -m unittest discover -s tests -p 'test_emmc_panel.py'
```

## Regreso a Android

Samloader 2.2.0 por VCOM comunicó éxito al instalar la imagen de prueba de 106 496 bytes y al reponer el `boot.img` de fábrica de 33 554 432 bytes. Ambos TAR contenían únicamente `boot.img`. Estas dos operaciones **sí escribieron** la partición de arranque. No se solicitó formateo, cambio de particiones ni escritura de `userdata`.

Después del reinicio ADB indicó arranque completo, compilación del sistema y de arranque `A055MUBUGDZB2`, dispositivo aprovisionado y configuración de usuario completada. Se verificaron los archivos enviados y las propiedades de Android. No se leyó la partición instalada para cotejarla byte por byte ni se inspeccionaron archivos personales. La restauración con éxito en esta ocasión no elimina el riesgo de pérdida de datos de otra prueba.
