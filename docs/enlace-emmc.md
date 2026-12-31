# Qué modo de eMMC necesita el A05

Las cuatro metas secuenciales de [One UI](almacenamiento.md#referencia-para-la-prueba-corta-de-edk-ii) requieren **HS400** entre los modos de 1,8 V declarados por la placa, si cada llamada de EDK II transfiere todos sus datos por el bus y termina antes de iniciar la siguiente. Los objetivos aleatorios de 4 KiB caben en el ancho de banda de DDR52. El tiempo interno de la tarjeta y el controlador también cuentan. [Cálculos reproducibles](results/a05-emmc-link.json).

## Qué se observó

En [la captura de la marca 8](hardware-emmc.md#capacidad-y-primera-lectura) se ven `HS` y `CFG 02200199`. La salida de reloj estaba detenida al tomar la primera muestra. El campo `MODE 1` es el bit 0, que selecciona SD/MMC. Para interpretar los demás campos, [el verificador](../tools/check_emmc_link.py) resuelve la entrada `mediatek,mt6768-mmc` de la tabla de dispositivos de `mtk-mmc-mod.ko` de Samsung hasta `mt6768_compat`. El primer byte vale 12, coherente con el ancho del divisor en la [estructura del controlador de Linux](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L391-L404).

Con la [distribución de 12 bits](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L104-L114), `CKDIV` vale 1 y `CKMOD` vale 2. El [modo 2 del controlador](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L824-L878) junto con `HS_TIMING=1` de la tarjeta concuerda con DDR52. Esta inferencia deja sin determinar los Hz efectivos. El árbol de la placa, interpretado según [las propiedades MMC de Linux](https://github.com/torvalds/linux/blob/v6.6/Documentation/devicetree/bindings/mmc/mmc-controller.yaml#L176-L212), declara 8 líneas, un máximo de 200 MHz y compatibilidad con DDR, HS200 y HS400 a 1,8 V. Estos datos describen al host. La [medición física de P14](hardware-emmc.md#p14-en-el-teléfono) confirmó `H01` y la misma configuración MSDC. El byte [`DEVICE_TYPE=0x57`](https://github.com/torvalds/linux/blob/v6.6/include/linux/mmc/mmc.h#L329-L350) anuncia DDR52, HS200 y HS400 a 1,8 V. La revisión de EXT_CSD vale 8. `L0A` indica un tiempo genérico para CMD6 de 100 ms. P14 conserva el enlace y nunca emite CMD6.

Con el límite ideal de 104 MB/s de DDR52, los 84,108 y 83,265 MB/s secuenciales representan el 80,87 % y el 80,06 % de ese techo. Ni siquiera eliminar todos los demás costes permitiría cumplir ambas metas secuenciales en este modo. El informe de límites al inicio de esta página conserva los datos disponibles en la marca 8. El [registro de P14](results/a05-observe-hardware.json) documenta las observaciones adicionales.

La [cota calculada con las latencias de P14](reloj-emmc.md#qué-se-puede-calcular-con-p14) exige unos 42,17 MHz como mínimo durante al menos una lectura si se conserva DDR de ocho líneas. P15 recoge datos para contrastar las dos ubicaciones posibles del divisor de MSDCPLL.

## Tiempo mínimo de los datos

Con ocho líneas viaja un byte por flanco. Los techos ideales son 104 MB/s para DDR52, 200 MB/s para HS200 y 400 MB/s para HS400. El mínimo de la segunda columna es el mayor entre el caudal de referencia y los bytes por solicitud divididos por la latencia p50, redondeado hacia arriba a la milésima. Una llamada tampoco puede durar menos que la transferencia de sus datos en el p95. El margen es el tiempo que queda en cada percentil tras restar la transferencia ideal a 400 MB/s. Incluye todos los costes restantes, desde el comando y el CRC hasta las esperas del medio y el trabajo de la CPU.

| Operación | Mínimo en MB/s | Datos a 400 MB/s en µs | Margen p50 en µs | Margen p95 en µs |
| --- | ---: | ---: | ---: | ---: |
| Lectura 1 MiB | 291,614 | 2621,440 | 974,329 | 1229,637 |
| Lectura 128 KiB | 218,903 | 327,680 | 271,090 | 326,858 |
| Lectura 4 KiB | 23,386 | 10,240 | 164,914 | 221,760 |
| Escritura 1 MiB | 224,913 | 2621,440 | 2040,714 | 3393,637 |
| Escritura 128 KiB | 212,329 | 327,680 | 289,627 | 362,243 |
| Escritura 4 KiB | 35,882 | 10,240 | 103,914 | 129,991 |

El caso de escritura de 128 KiB ilustra por qué se comprueban los tres indicadores. Los 180,378 MB/s caben en HS200. Los 655,360 µs que tomarían solo los datos en ese modo exceden la mediana objetivo de 617,307 µs. El coste de `fdatasync` se mide aparte en One UI. Este cálculo no acredita persistencia, mediciones de EDK II ni autorización para escribir en la tarjeta.

## Reproducción sin teléfono

Con Python 3.10 o posterior, la primera orden recalcula las seis filas a partir de las mediciones publicadas y de la ficha guardada de la placa. La segunda también verifica la placa con `fdtget`, `pyelftools` y los archivos de fábrica locales. La huella del módulo se comprueba contra [las fuentes fijadas](../sources.lock.json).

```bash
python3 tools/check_emmc_link.py
python3 tools/check_emmc_link.py --dtb "$STOCK/board.dtb" --modules "$RAMDISK/lib/modules"
```

La [marca 9](gpt.md) conserva el modo de LK para aislar la validación de GPT y la lectura por DMA. Antes de evaluar una transición hay que cotejar los bits de [HS200 y HS400 a 1,8 V](https://github.com/torvalds/linux/blob/v6.6/include/linux/mmc/mmc.h#L353-L371) de esa tarjeta y el estado eléctrico del host. La [secuencia de Linux](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/core/mmc.c#L1162-L1252) coordina temporización, ancho, estado y reloj de ambos extremos. Ninguna herramienta de esta página cambia la configuración del teléfono.

## Qué aporta el controlador de Samsung para HS400

La [ficha de A055MUBUGDZB2](results/a05-hs400-board.json) procede del árbol de la placa y de la tabla de símbolos y reubicaciones de tres módulos del ramdisk. El [lector](../tools/check_hs400_board.py) contrasta las huellas de los archivos locales, los enlaces de reloj y reguladores y los grupos de pines. No ejecuta los módulos ni accede al teléfono.

* **Reloj.** El mínimo ideal para los seis objetivos es 145,807 MHz de reloj de tarjeta en DDR de ocho líneas. El requisito más exigente sale de la mediana de lectura de 1 MiB. Para los caminos [de división por dos o por cuatro del host](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L895-L922), se necesitaría una fuente de al menos 291,614 o 583,228 MHz, respectivamente. Son límites inferiores que omiten protocolo y esperas. El selector tiene ocho entradas. Una llega directamente de `msdcpll`. Las demás proceden de `clk26m` o de divisores de `mainpll` y `univ2pll`. El [campo `P0101 G0` de P14](observacion-emmc.md#qué-significa-la-pantalla) selecciona `syspll1_d2` para `msdc5hclk` y `msdcpll_ck` para `msdc50_0_sel`. Quedan por medir la frecuencia de esa fuente y la de la tarjeta.
* **Señal.** Las propiedades verificadas de los grupos de comando y datos, reloj, estrobo y reinicio coinciden en `default` y `state_uhs`. El DTB declara una segunda región de registros en `0x11cd0000`. Al interpretar `hs400-ds-delay=0x12814` con [los campos TOP de Linux](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L306-L309), se obtienen `SEL=1`, `DLY1=10` y `DLY3=20`. Es la configuración inicial. El [barrido de retardo de Linux](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L2307-L2379) usa las respuestas de EXT_CSD para seleccionar una fase. En el módulo del A05, `msdc_execute_hs400_tuning` también llama a `mmc_get_ext_csd`. La fase estable de este teléfono sigue pendiente de medir.
* **Alimentación.** `req-vcore` vale 700000 en el árbol y el regulador del núcleo declara un intervalo de 650000 a 800000 µV. El regulador `vemc` declara de 2,9 a 3,3 V para la alimentación de la tarjeta. La tensión de señalización de 1,8 V es un parámetro distinto. El módulo de Samsung llama a `regulator_set_voltage` al detectar el controlador y al suspenderlo y reanudarlo. Las propiedades guardadas no indican las tensiones activas.

La [secuencia de cambio de modo](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/core/mmc.c#L1162-L1252) coordina tarjeta y controlador. Las marcas 9 a 12 y 14 conservan el modo heredado y mantienen sin mapear la página TOP de ajustes del estrobo. No hay todavía una prueba de HS400 en el A05. Para verificar la ficha en la PC, usar el árbol con el overlay 0 y una carpeta local con `mtk-mmc-mod.ko`, `clk-mt6768.ko` y `clkchk-mt6768.ko` de la misma compilación.

```bash
python3 tools/check_hs400_board.py --dtb "$STOCK/board.dtb" --modules "$RAMDISK/lib/modules"
python3 -m unittest discover -s tests -p 'test_emmc_link.py'
```

El [ensayo de cambio de modo y regreso](cambio-enlace.md) combina ambas calibraciones en la Shell de QEMU. Verifica las acciones del host y de la tarjeta, la conservación de una página privada y las paradas ante un cambio incierto.

## Calibración simulada de HS200

El [módulo de fábrica](results/a05-hs200-board.json) contiene dos bucles que aplican el mismo índice a los retardos de comando y datos antes de pedir el patrón de ajuste. En ambos, el índice toma valores de 0 a 63. El [verificador de la PC](../tools/check_hs200_board.py) coteja la huella del módulo, los saltos, las llamadas, la reubicación hacia `mmc_send_tuning` y las constantes de los campos en la ruta TOP. Que exista esa ruta no demuestra qué rama usó One UI durante las mediciones.

| Palabra de TOP | Habilitación primaria | Retardo primario | Habilitación secundaria | Retardo secundario |
| --- | ---: | ---: | ---: | ---: |
| CMD, desplazamiento 4 | 11 | 9–5 | 10 | 4–0 |
| CONTROL, desplazamiento 0 | 13 | 11–7 | 12 | 6–2 |

La [rutina de EDK II](../A05Pkg/Library/A05StrobeLib/Hs200.c) construye dos palabras en memoria y mantiene intactos los demás bits. En 0–31 deja la segunda etapa desactivada. En 32–63 satura la primera a 31 y habilita la segunda con el índice menos 32. Rechaza la selección de ajuste alternativo en CONTROL. El flanco sigue siendo una entrada lógica de la simulación. Los [campos TOP de MediaTek](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L289-L304) sirven de referencia para la primera etapa. Los campos de la segunda se verificaron con el módulo de Samsung de esta compilación.

Con una referencia HS200 y los requisitos de la placa ya verificados en el modelo, la prueba genera el [patrón CMD21 de ocho líneas](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/core/mmc_ops.c#L38-L55) y exige 128 bytes exactos, argumento cero y R1 igual a `0x900`. Inicializa el destino con el complemento del patrón antes de cada muestra. Una transferencia incompleta, un estado incorrecto, una advertencia o un solo byte alterado anulan el resultado. Solo un fallo de CRC ya recuperado puede excluir una posición durante la exploración.

Se intersectan tres barridos de 64 posiciones para cada flanco. Se elige una franja de al menos cinco posiciones dentro de un solo banco. Hasta comprobar su continuidad en la placa no se unen 31 y 32. Se prefiere la mayor longitud, después el flanco de partida y luego el primer banco. Dentro de un banco se desempata por proximidad al índice local 15 y después por el índice menor. Ocho comprobaciones vuelven a probar el centro y los vecinos hasta dos posiciones a cada lado. Cualquier fallo deja la salida en cero.

Estas 384 observaciones y ocho comprobaciones son llamadas de software sin controlador. No se propone mandar esa cantidad de comandos al teléfono. La [rutina genérica de EDK II para SDHCI](https://github.com/tianocore/edk2/blob/2970e5699ba6267f3384ffab20f96647578aebc8/MdeModulePkg/Bus/Sd/EmmcBlockIoPei/EmmcHci.c#L2295-L2353) usa otro mecanismo de ajuste. La programación real de flancos, los tiempos máximos y la recuperación de errores de MSDC0 siguen pendientes.

El [ensayo AArch64](../tests/ReplayHs200.c) enlaza los objetos del firmware y comprueba el orden de las muestras y las dos palabras en cada llamada. El [cálculo independiente](../tests/hs200_vectors.py) verifica la huella del patrón, el flanco, los límites de la franja elegida y los ocho índices finales. En [DEBUG y RELEASE](results/qemu-hs200.json), cada binario aceptó 4874 entradas y rechazó 5414 de 10 288 casos. También pasó los 5301 casos de estrobo. Hubo 24 arranques de la Shell de laboratorio sin discos.

Para repetir la comprobación del módulo hacen falta el DTB local, `pyelftools`, `fdtget` y GNU objdump para AArch64. La orden de la sección siguiente prueba ambas calibraciones en cada sesión de QEMU.

```bash
python3 tools/check_hs200_board.py --dtb "$STOCK/board.dtb" --modules "$RAMDISK/lib/modules"
```

## Calibración simulada del estrobo de lectura

La [biblioteca A05StrobeLib](../A05Pkg/Library/A05StrobeLib/A05StrobeLib.c) se enlaza únicamente con la aplicación de laboratorio en QEMU. Recibe datos de la placa y respuestas simuladas de EXT_CSD. No establece voltajes, no envía comandos y no accede a registros. La salida de este ensayo no fija la fase ni el reloj del teléfono.

1. El plan exige la capacidad observada en el A05, área de usuario, sectores de 512 bytes, cola desactivada, referencia HS200 y capacidades de HS, DDR, HS200 y HS400 a 1,8 V. Para este experimento se limitan las entradas a ocho líneas, señalización de 1,8 V, núcleo de 700 a 800 mV y configuración de estrobo con selección activa y DLY3 de 20. La rutina solo considera la fuente dividida por dos o por cuatro, entre 145,807 y 200 MHz. Para fuentes en Hz enteros exige división exacta. El [modelo de PLL de la Shell](cambio-enlace.md#regreso-a-la-frecuencia-de-entrada) compara la fracción exacta antes de redondear. Una fuente de 400 MHz permite considerar 200 MHz. Una de 416 MHz queda descartada por ese cálculo. La fuente física sigue sin determinarse.
2. La aplicación [simula](../A05Pkg/Applications/Handoff/StrobeTest.c) una transición ya completada. Cada observación inicializa los 512 bytes al complemento de la respuesta esperada y verifica todos los campos leíbles. Espera el nuevo modo en el nibble bajo de HS_TIMING y omite BUS_WIDTH por ser de solo escritura en el [formato de EDK II](https://github.com/tianocore/edk2/blob/2970e5699ba6267f3384ffab20f96647578aebc8/MdePkg/Include/IndustryStandard/Emmc.h#L188-L196). El control conservador puede rechazar cambios legítimos en otros campos. Un error de transporte o datos inesperados detienen el ensayo. Solo se admite perder una posición por un error de CRC de datos recuperado con el host en reposo.
3. Tres barridos de DLY1 prueban las 32 posiciones en orden creciente, decreciente y con paso 13. Para este prototipo se exige una franja común de cinco posiciones consecutivas o más, sin unir 31 con 0. Se prioriza la mayor longitud, después el centro más cercano al ajuste inicial y, en empate, el menor retardo. Ocho lecturas adicionales confirman el centro y los vecinos hasta dos posiciones a cada lado. Ante cualquier fallo en esta última comprobación se descarta el resultado completo.
4. Para un controlador físico aún hacen falta mediciones del enlace, la negociación y calibración previa de HS200, la transición coordinada de tarjeta y host, una ruta de recuperación y la comprobación de los datos con el modo ya activo. Una fase simulada satisfactoria no demuestra estabilidad eléctrica ni rendimiento.

El [resultado reproducible](results/qemu-strobe.json) contiene 5301 casos por compilación. El [arnés AArch64](../tests/ReplayStrobe.c) enlaza el objeto compilado de la biblioteca y [Python](../tests/check_strobe.py) contrasta el resultado con una selección independiente. Incluye todas las franjas contiguas con tres ajustes iniciales, cambios de un bit en cada byte, truncamientos y errores en cada paso. En cada binario se aceptaron 1692 entradas y se rechazaron 3609, exactamente las previstas. Las 24 sesiones sin discos abarcan DEBUG y RELEASE, dos árboles, tres distribuciones de memoria y entrada por EL1 y EL2.

Con los [FD de la Shell](consola.md#repetir-la-prueba) en su ubicación de compilación, `qemu-aarch64`, GCC cruzado y el emulador del A05, se puede repetir el ensayo. Omitir el DTB para el árbol sintético.

```bash
python3 tests/check_strobe.py "$FD" "$STOCK/board.dtb" --edk2 "$EDK2" --a05-emulator "$EMU"
```
