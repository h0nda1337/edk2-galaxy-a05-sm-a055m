# Lectura física de la eMMC en el SM-A055M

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
