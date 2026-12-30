# Medir el almacenamiento del Galaxy A05

## Referencia de lectura de One UI

El 30 de diciembre de 2026 se ejecutó [este programa AArch64](../tools/a05_read_bench.c) por ADB en el SM-A055M TCE con Android 15, One UI 7 y `A055MUBUGDZB2`. La tabla muestra la mediana de cada métrica en tres rondas con una sola solicitud pendiente (QD1). [Nueve muestras y cálculos](results/android-storage.json).

| Lectura | Operaciones por ronda | MB/s | MiB/s | IOPS | Mediana | p95 | p99 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Secuencial de 1 MiB | 256 | 285,534 | 272,306 | 272 | 3,631 ms | 4,017 ms | 4,207 ms |
| Secuencial de 128 KiB | 2048 | 211,446 | 201,650 | 1613 | 0,609 ms | 0,646 ms | 0,722 ms |
| Aleatoria de 4 KiB | 4096 | 24,694 | 23,550 | 6029 | 0,167 ms | 0,190 ms | 0,226 ms |

La medida procede de llamadas síncronas a `pread` desde el espacio de usuario de Android en F2FS. El p95 es el tiempo en el que terminó el 95 % de las solicitudes de una ronda. Se calcularon los percentiles por rango más cercano y después la mediana entre rondas. El caudal divide los bytes transferidos por el tiempo total de cada recorrido. Cada latencia incluye solo la llamada a `pread`, medida con `CLOCK_MONOTONIC_RAW`. Se comprueban la primera y la última palabra de cada lectura fuera de ese intervalo.

El programa crea un único archivo temporal con datos de prueba, lo desvincula antes de llenarlo y escribe 256 MiB una vez. Sincroniza el archivo y solicita descartar sus páginas. Lee con [`O_DIRECT`](https://man7.org/linux/man-pages/man2/open.2.html) y comprueba con [`mincore`](https://man7.org/linux/man-pages/man2/mincore.2.html) que no haya páginas residentes antes y después de cada recorrido. La secuencia de 4 KiB selecciona 4096 páginas distintas del área de 256 MiB en cada ronda. La caché interna de la eMMC y la planificación de Android pueden influir. El tiempo de transferencia USB queda fuera de la medición. Los valores de escritura de `dumpsys diskstats` se excluyen.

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

## Qué se sabe del almacenamiento

El árbol de fábrica reconstruido con el overlay 0 distingue dos controladores de MediaTek. `/mmc@11230000` usa ocho líneas, lleva `non-removable` y prohíbe SD y SDIO. Android incluye `11230000.mmc` en `ro.boot.boot_devices`. El segundo nodo `/mmc@11240000` usa cuatro líneas y lleva `no-mmc`. Las capacidades HS200 y HS400 del árbol indican modos que admite la placa. El modo de transferencia heredado de LK queda por medir.

La [tabla PIT](paquetes.md#contrastar-el-destino-de-boot) y los enlaces de Android sitúan `boot` en `mmcblk0p35`, `super` en `mmcblk0p44` y `userdata` en `mmcblk0p50`. Android comunicó **50 075 632 KiB** de espacio total de sistema de archivos para datos (47,76 GiB). El acceso al tamaño del dispositivo completo por sysfs estaba restringido. La entrada PIT de `userdata` tiene longitud cero. Estos datos no bastan para deducir la capacidad de la eMMC.

El [firmware probado en el teléfono](hardware.md) se ejecutó en RAM sin controlador de almacenamiento. Para evaluar un controlador UEFI hay que separar el descubrimiento de capacidad, las lecturas verificadas y la medición de rendimiento en hardware. Las pruebas virtuales solo sirven para verificar la lógica. La comparación con Android debe informar el tamaño de solicitud, la profundidad de cola, el área leída y la presencia o ausencia del sistema de archivos.
