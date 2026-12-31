# Medir el almacenamiento del Galaxy A05

## Referencia de lectura de One UI

El 30 de diciembre de 2026 se ejecutó [este programa AArch64](../tools/a05_read_bench.c) por ADB en el SM-A055M TCE con Android 15, One UI 7 y `A055MUBUGDZB2`. La tabla muestra la mediana de cada métrica en tres rondas con una sola solicitud pendiente (QD1). [Nueve muestras y cálculos](results/android-storage.json).

| Lectura | Operaciones por ronda | MB/s | MiB/s | IOPS | Mediana | p95 | p99 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Secuencial de 1 MiB | 256 | 285,534 | 272,306 | 272 | 3,631 ms | 4,017 ms | 4,207 ms |
| Secuencial de 128 KiB | 2048 | 211,446 | 201,650 | 1613 | 0,609 ms | 0,646 ms | 0,722 ms |
| Aleatoria de 4 KiB | 4096 | 24,694 | 23,550 | 6029 | 0,167 ms | 0,190 ms | 0,226 ms |

La medida procede de llamadas síncronas a `pread` desde el espacio de usuario de Android en F2FS. El p95 es el tiempo en el que terminó al menos el 95 % de las solicitudes de una ronda. Se calcularon los percentiles por rango más cercano y después la mediana entre rondas. El caudal divide los bytes transferidos por el tiempo total de cada recorrido. Cada latencia incluye solo la llamada a `pread`, medida con `CLOCK_MONOTONIC_RAW`. Se comprueban la primera y la última palabra de cada lectura fuera de ese intervalo.

El programa crea un único archivo temporal con datos de prueba, lo desvincula antes de llenarlo y escribe 256 MiB una vez. Sincroniza el archivo y solicita descartar sus páginas. Lee con [`O_DIRECT`](https://man7.org/linux/man-pages/man2/open.2.html) y comprueba con [`mincore`](https://man7.org/linux/man-pages/man2/mincore.2.html) que no haya páginas residentes antes y después de cada recorrido. La secuencia de 4 KiB selecciona 4096 páginas distintas del área de 256 MiB en cada ronda. La caché interna de la eMMC y la planificación de Android pueden influir. El tiempo de transferencia USB queda fuera de la medición. Los valores de escritura de `dumpsys diskstats` se excluyen.

## Referencia para la prueba corta de EDK II

El [candidato experimental de eMMC](emmc.md) muestra las mismas tres filas de lectura, si logra identificar el dispositivo y validar la zona de medida.

Una segunda ejecución por ADB en la misma sesión de One UI usó el recorrido corto del perfil experimental de lectura. [Nueve muestras y cálculos](results/android-emmc-read.json).

| Lectura | Solicitudes por ronda | MB/s | IOPS | Mediana en µs | p95 en µs |
| --- | ---: | ---: | ---: | ---: | ---: |
| Secuencial de 1 MiB | 16 | 289,478 | 276 | 3595,769 | 3851,077 |
| Secuencial de 128 KiB | 128 | 215,914 | 1647 | 598,770 | 654,538 |
| Aleatoria de 4 KiB | 256 | 21,344 | 5211 | 175,154 | 232,000 |

Cada ronda hace una lectura de referencia de 4 KiB fuera de la medición. Luego lee los primeros 16 MiB dos veces con tamaños distintos y, por último, 256 páginas de un área de 256 MiB. El generador de posiciones arranca con la semilla 8191 en cada ronda. Cada ronda suma 400 solicitudes cronometradas y 33 MiB. Con solo 16 solicitudes de 1 MiB, el p95 de esa fila es el máximo de cada ronda, resumido por la mediana de tres rondas.

Las tablas son referencias de Android. La prueba corta mantiene tamaños, posiciones relativas, orden y profundidad de cola. F2FS, el cifrado, la zona física y el controlador dedicado de Android pueden cambiar el resultado respecto a una lectura de bloques desde UEFI. Para comparar el rendimiento interesa tanto el caudal sostenido como la distribución de los tiempos, en particular el p95 de 4 KiB.

El [control adicional en EROFS](control-sistema.md) conserva tamaños, semilla y rondas. Verifica los bytes contra el firmware de fábrica y registra el tráfico de `super`. El [perfil de EDK II para esa misma ventana](control-sistema.md#comparación-desde-edk-ii) añade la comprobación de cada byte de las tres rondas. La meta de rendimiento sigue usando la tabla F2FS de esta sección. La [primera medición física de P14](hardware-emmc.md#p14-en-el-teléfono) cumplió la meta de 4 KiB y dejó pendientes las dos filas secuenciales.

## Escritura corta desde One UI

El 30 de diciembre de 2026, tras restaurar `A055MUBUGDZB2`, el mismo teléfono ejecutó por ADB la variante de escritura. El objetivo para EDK II es alcanzar al menos los MB/s de la prueba corta de cada operación y como máximo su p50 y p95, con las tres métricas calculadas como medianas de tres rondas a QD1. [Nueve muestras y cálculos de escritura](results/android-emmc-write.json).

| Escritura | Solicitudes por ronda | MB/s | Mediana en µs | p95 en µs | MB/s con sincronización |
| --- | ---: | ---: | ---: | ---: | ---: |
| Secuencial de 1 MiB | 16 | 217,273 | 4662,154 | 6015,077 | 217,227 |
| Secuencial de 128 KiB | 128 | 180,378 | 617,307 | 689,923 | 180,350 |
| Aleatoria de 4 KiB | 256 | 34,568 | 114,154 | 140,231 | 34,552 |

El ejecutable creó y desvinculó un archivo regular de 256 MiB, lo llenó y sincronizó antes de la medición. Preparó en RAM los patrones de datos de cada fila antes de iniciar el reloj. Midió las llamadas a `pwrite` con [`O_DIRECT`](https://man7.org/linux/man-pages/man2/open.2.html) en las mismas posiciones relativas que las lecturas cortas. Al terminar cada fila cronometró una llamada a [`fdatasync`](https://man7.org/linux/man-pages/man2/fsync.2.html) por separado. Luego leyó y comparó cada byte escrito, en total 99 MiB en las tres rondas. El archivo desapareció al cerrar el último descriptor y se verificó la eliminación del ejecutable y su directorio.

La última columna incluye el coste de sincronizar cada fila. Los percentiles reflejan la terminación de cada llamada de escritura y no demuestran persistencia ante un corte de energía. La caché del dispositivo y el estado de F2FS influyen especialmente en las ráfagas cortas. El p95 aleatorio varió de 130,538 a 717,923 µs entre rondas. Estas cifras no permiten estimar escritura sostenida.

En una consulta independiente, `dumpsys diskstats` indicó **13 ms** para la operación de 512 bytes y **14 434 kB/s** de velocidad reciente de escritura. [Android distingue la apertura, escritura y cierre del archivo del indicador de velocidad reciente](https://android.googlesource.com/platform/frameworks/proto_logging/+/4bda532bf15d1d2ac32dddd6becc438823a12e81/stats/atoms.proto). No se usa ninguno de esos dos campos para comparar las 400 solicitudes.

Los ensayos físicos de EDK II mantienen la tarjeta en solo lectura. Medir escritura allí requiere reservar y comprobar primero un destino temporal aislado y contar con autorización explícita. La prueba de One UI opera sobre un archivo propio a través del sistema de archivos. La [prueba de escritura en RAM](consola.md#verificar-las-escrituras-cortas-en-ram) comprueba las nueve filas desde la Shell de EDK II en QEMU. El [temporizador de escritura en RAM](consola.md#contador-de-escrituras-y-vaciado-en-ram) separa las 1200 operaciones de los nueve vaciados y reproduce los intervalos de One UI sin acceder a la eMMC.

El [rastreo adicional de E/S de One UI](tiempos-bloque.md) emparejó las 3600 llamadas de tres pruebas con los envíos y finalizaciones del dispositivo. En las 144 llamadas de 1 MiB, Linux envió la segunda mitad de 512 KiB antes de recibir la primera finalización. Se conservaron los intervalos relativos para contrastar el tiempo del bloque y el tiempo de la llamada.

## Presupuesto de tiempo por fila

El [contador del A05](results/android-counter.json) indicó **13 000 000 Hz** desde One UI en `A055MUBUGDZB2`. El [programa de comprobación](../tools/a05_counter.c) leyó `CNTFRQ_EL0` y encerró cada lectura de `CNTVCT_EL0` entre dos llamadas al mismo `CLOCK_MONOTONIC_RAW` de la prueba de Android. Las tres diferencias del contador quedaron dentro de sus intervalos. Es una comprobación de coherencia entre dos interfaces que pueden usar la misma fuente de tiempo. El reloj del bus MSDC0 se analiza [por separado](enlace-emmc.md).

El [perfil de EDK II](../A05Pkg/GalaxyA05.dsc) usa `ArmArchTimerLib` y `ArmGenericTimerVirtCounterLib`. [Rounds.c](../A05Pkg/Drivers/A05Dxe/Rounds.c) usa la frecuencia obtenida durante el arranque. En P14, `F00C65D40` coincide con los 13 MHz de Android. Un pulso equivale a unos 76,923 ns. Los máximos siguientes se expresan en pulsos. Se comparan las medianas de tres rondas por separado para cada columna.

| Operación | Solicitudes | Fila completa | p50 | p95 |
| --- | ---: | ---: | ---: | ---: |
| Lectura 1 MiB | 16 | 753438 | 46744 | 50064 |
| Lectura 128 KiB | 128 | 1010142 | 7784 | 8508 |
| Lectura 4 KiB | 256 | 638656 | 2277 | 3016 |
| Escritura 1 MiB | 16 | 1003823 | 60608 | 78196 |
| Escritura 128 KiB | 128 | 1209148 | 8024 | 8968 |
| Escritura 4 KiB | 256 | 394338 | 1484 | 1823 |

La columna de fila completa incluye el trabajo entre solicitudes. El límite es la parte entera de los bytes de la fila multiplicados por los Hz y divididos por los bytes por segundo objetivo. Para una latencia es la parte entera de los ns objetivo multiplicados por los Hz y divididos por mil millones. El firmware redondea el tiempo hacia arriba a ns. Por ejemplo, 46 745 pulsos darían 3 595 770 ns, uno por encima del p50 objetivo de lectura de 1 MiB. Las filas de escritura son requisitos para un futuro ensayo aislado. Los perfiles del teléfono siguen siendo de solo lectura.

```sh
python3 tools/qd1_limits.py
python3 tools/qd1_limits.py --hz 62500000
python3 -m unittest discover -s tests -p 'test_qd1_limits.py'
python3 tests/check_rounds.py "$fd" --edk2 "$EDK2"
```

La primera orden recalcula los 18 límites desde los informes de One UI. La segunda ilustra otra frecuencia. La [prueba de límites](../tests/test_qd1_limits.py) verifica con fracciones exactas la igualdad admisible y el primer pulso que la excede. La última orden requiere el árbol de compilación RELEASE de [emmc-gpt](gpt.md), [emmc-verify](verificacion-emmc.md), [emmc-crc](muestra-emmc.md), [emmc-system](control-sistema.md#comparación-desde-edk-ii) o [emmc-observe](observacion-emmc.md#comprobación-de-los-tiempos), el compilador cruzado de la compilación y `qemu-aarch64` en Linux. Usar la ruta del FD dentro de `RELEASE_GCC/FV`. El [ensayo de tiempos](../tests/check_rounds.py) comprueba la sección ejecutable del controlador dentro del FD y vuelve a enlazar `Rounds.obj`, `AutoGen.obj` y las bibliotecas de EDK II con [un reloj y un protocolo de lectura simulados](../tests/ReplayRounds.c).

Pasaron 24 casos por perfil. Cinco usan distintas frecuencias, nueve exceden un solo límite de lectura en un pulso a 13 MHz y diez comprueban errores de datos, tiempo o E/S. En las ejecuciones completas se comprueban el orden de las 1200 lecturas, los desplazamientos, la semilla y el texto del panel. Para la marca 9 se usó una recompilación `e7e4b748` con las mismas [secciones ejecutables](results/emmc-gpt-code.json) que `6f578009`. Para las marcas 10 y 11 se usaron las compilaciones `57fcdba3` y `50a68691`. Los tiempos de estas pruebas son entradas sintéticas. Ningún caso mide el caudal de la eMMC.

## Repetir la medición en Android

Este paso escribe temporalmente el ejecutable y los datos de prueba en `/data/local/tmp`. Requiere ADB autorizado como usuario shell, un sistema de archivos que admita lecturas directas, páginas de 4096 bytes y al menos 1 GiB libre. El lector no acepta rutas de dispositivo. El comando usa un directorio propio y no modifica el estado del cargador.

```bash
set -eu
mkdir -p local
aarch64-linux-gnu-gcc -static -O2 -std=c11 -Wall -Wextra -Werror -fstack-protector-strong \
  -o local/a05-bench tools/a05_read_bench.c
phone() { adb -s "${ANDROID_SERIAL:?}" "$@"; }
test "$(phone shell getprop ro.product.model | tr -d '\r')" = SM-A055M
test "$(phone shell getprop ro.build.PDA | tr -d '\r')" = A055MUBUGDZB2
test "$(phone shell id -u | tr -d '\r')" = 2000
slot=$(phone shell mktemp -d /data/local/tmp/a05-bench-XXXXXXXX | tr -d '\r')
[[ "$slot" =~ ^/data/local/tmp/a05-bench-[A-Za-z0-9]{8}$ ]] || exit 1
trap 'phone shell "rm -f $slot/bench && rmdir $slot"' EXIT
phone push local/a05-bench "$slot/bench"
phone shell "cd $slot && chmod 700 bench && ./bench --temporary-read-test" > local/oneui.jsonl
python3 tools/android_read_report.py local/oneui.jsonl
```

Para repetir la prueba corta, cambia el argumento del ejecutable a `--candidate-read-test` y agrega `--candidate` al comando de Python. Para medir escritura corta, usa `--candidate-write-test` y `--candidate-write`, respectivamente. Esta última opción escribe otros 99 MiB dentro del mismo archivo temporal. El analizador exige tres rondas completas, rangos de percentiles coherentes y, para la escritura, la cantidad exacta de bytes verificados por fila.

Para volver a comprobar solo el contador, en otra sesión de Bash con `ANDROID_SERIAL` del A05, se puede transferir el ejecutable temporal de la siguiente forma. Este programa no crea archivos de prueba.

```bash
set -eu
mkdir -p local
aarch64-linux-gnu-gcc -static -O2 -std=c11 -Wall -Wextra -Werror -fstack-protector-strong \
  -o local/a05-counter tools/a05_counter.c
phone() { adb -s "${ANDROID_SERIAL:?}" "$@"; }
test "$(phone shell getprop ro.product.model | tr -d '\r')" = SM-A055M
test "$(phone shell getprop ro.build.PDA | tr -d '\r')" = A055MUBUGDZB2
test "$(phone shell id -u | tr -d '\r')" = 2000
slot=$(phone shell mktemp -d /data/local/tmp/a05-counter-XXXXXXXX | tr -d '\r')
[[ "$slot" =~ ^/data/local/tmp/a05-counter-[A-Za-z0-9]{8}$ ]] || exit 1
trap 'phone shell "rm -f $slot/counter && rmdir $slot"' EXIT
phone push local/a05-counter "$slot/counter"
phone shell "cd $slot && chmod 700 counter && ./counter" > local/counter.jsonl
python3 tools/qd1_limits.py --samples local/counter.jsonl
```

## Qué se sabe del almacenamiento

El árbol de fábrica reconstruido con el overlay 0 distingue dos controladores de MediaTek. `/mmc@11230000` usa ocho líneas, lleva `non-removable` y prohíbe SD y SDIO. Android incluye `11230000.mmc` en `ro.boot.boot_devices`. El segundo nodo `/mmc@11240000` usa cuatro líneas y lleva `no-mmc`. Las capacidades HS200 y HS400 del árbol indican modos que admite la placa. En el [segundo ensayo de almacenamiento](hardware-emmc.md#capacidad-y-primera-lectura), la tarjeta informó HS al leer EXT_CSD.

La [tabla PIT](paquetes.md#contrastar-el-destino-de-boot) y los enlaces de Android sitúan `boot` en `mmcblk0p35`, `super` en `mmcblk0p44` y `userdata` en `mmcblk0p50`. Android comunicó **50 075 632 KiB** de espacio total de sistema de archivos para datos (47,76 GiB). El acceso al tamaño del dispositivo completo por sysfs estaba restringido. La entrada PIT de `userdata` tiene longitud cero. La lectura física posterior de EXT_CSD en EDK II indicó 58,24 GiB de área de usuario.

El [diagnóstico inicial](hardware.md) se ejecutó en RAM. El [primer intento físico de leer la eMMC](hardware-emmc.md) se detuvo durante la comprobación del host. Para evaluar un controlador UEFI hay que separar el descubrimiento de capacidad, las lecturas verificadas y la medición de rendimiento en hardware. Las pruebas virtuales solo sirven para verificar la lógica. La comparación con Android debe informar el tamaño de solicitud, la profundidad de cola, el área leída y la presencia o ausencia del sistema de archivos.
