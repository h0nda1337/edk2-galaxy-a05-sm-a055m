# Lectura de control en el sistema de fábrica

El A05 SM-A055M con One UI `A055MUBUGDZB2` leyó 99 MiB en la prueba corta a QD1 del 30 de diciembre de 2026. Se usaron archivos de solo lectura del sistema instalado. Esta medición permite separar el efecto de la zona de prueba y de la ruta de Android de la [referencia F2FS que define la meta](almacenamiento.md#referencia-para-la-prueba-corta-de-edk-ii). Por sí sola no identifica una causa ni acredita el rendimiento del firmware.

| Solicitudes por ronda | MB/s | p50 en µs | p95 en µs | Operaciones de `system` / `super` por ronda |
| --- | ---: | ---: | ---: | ---: |
| 16 × 1 MiB secuenciales | 112,598 | 6725,538 | 13600,692 | 16 / 32 |
| 128 × 128 KiB secuenciales | 74,413 | 2060,077 | 2321,539 | 128 / 128 |
| 256 × 4 KiB aleatorios | 22,048 | 183,307 | 255,077 | 256 / 256 |

Las cifras son medianas de tres rondas. En la primera fila, cada ronda empezó con entre 8 y 10 lecturas por debajo de 8 ms. El resto superó 12 ms. En la tercera fila el caudal supera los 21,344 MB/s de F2FS, pero ambas latencias son mayores. Los [1200 tiempos en orden](results/android-system-read.jsonl) permiten reproducir los [percentiles y el caudal](results/android-system-read.json) independientemente.

## Qué se leyó

El [lector](../tools/a05_system_read.c) abre solo los cinco APK de fábrica predefinidos, con `O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_DIRECT`. Comprueba propietario, tamaño, tipo, dispositivo y montaje EROFS de solo lectura. No abre nodos de bloque ni directorios de datos de aplicaciones. El único archivo transferido al teléfono fue el ejecutable temporal.

En la imagen de fábrica, `system` empieza 2048 sectores después del inicio de `super`. La ventana de 256 MiB empieza en la página 758784 de `system` (2964 MiB de desplazamiento, LBA de fábrica 7 563 264). Se eligió por cubrir todo el recorrido con páginas completas de archivos legibles desde ADB. El [control de la marca 11](muestra-emmc.md) usa otro desplazamiento. Los cinco nombres y tamaños pertenecen al firmware de fábrica. No se publican los APK ni fragmentos de sus datos.

* El primer recorrido, de 17 MiB, obtiene una copia de los primeros 16 MiB y de las 256 páginas aleatorias en orden. El CRC32 de cada parte debe coincidir con `CDF9AB85` y `D9C49855`, respectivamente. El [verificador de la PC](../tools/system_read_report.py) recalcula ambos valores y el SHA-256 de la ventana y de la muestra usando la imagen sparse local. También contrasta las extensiones con `dump.erofs` sobre la imagen extraída.
* Las tres rondas reinician la semilla 8191, consultan la primera página fuera del cronómetro y leen 33 MiB por ronda. Cada llamada síncrona a `pread` usa una parte distinta de un búfer prefijado. Tras parar el reloj se contrasta cada byte con la copia inicial y se vuelve a calcular el CRC. Un error invalida la corrida.
* Se usa `CLOCK_MONOTONIC_RAW`. Los percentiles de rango más próximo abarcan únicamente la llamada. El caudal usa los bytes divididos por el tiempo de la fila entera. La preparación y verificación de datos y la lectura de contadores quedan fuera.
* El lector toma los [contadores de Linux](https://docs.kernel.org/6.6/admin-guide/iostats.html) antes y después de cada fila, tanto en el dispositivo lógico que identifica `st_dev` como en `mmcblk0p44` (`super`). En ambas capas el informe exige exactamente 32768, 32768 y 2048 [sectores de 512 bytes](https://docs.kernel.org/6.6/block/stat.html) y ninguna operación en vuelo en los extremos. Se aborta ante escrituras o descartes en esas capas. En archivos del sistema el [núcleo puede ocultar la residencia de las páginas](https://github.com/torvalds/linux/blob/v6.6/mm/mincore.c#L147-L190), de modo que aquí se comprueba el tráfico de bloques. Los contadores son agregados. No identifican los LBA de cada petición ni descartan la caché interna de la tarjeta.

## Reproducir el cálculo sin teléfono

```bash
python3 tools/system_read_report.py | diff -u docs/results/android-system-read.json -
python3 -m unittest discover -s tests -p 'test_system_read.py'
# Opcional con las dos imágenes locales y erofs-utils 1.8.6
python3 tools/system_read_report.py --super "$SUPER_IMG" --system "$SYSTEM_IMG"
```

## Volver a medir desde Android

Usar Bash con `ANDROID_SERIAL` del SM-A055M ya autorizado. El directorio temporal se elimina al salir. El archivo JSONL de salida se guarda en la PC. Si hay tráfico ajeno o se interrumpe la medición, el informe se rechaza completo.

```bash
set -euo pipefail
mkdir -p local
aarch64-linux-gnu-gcc -static -O2 -std=c11 -Wall -Wextra -Werror \
  -o local/a05-system-read tools/a05_system_read.c
phone() { adb -s "${ANDROID_SERIAL:?}" "$@"; }
test "$(phone shell getprop ro.product.model | tr -d '\r')" = SM-A055M
test "$(phone shell getprop ro.build.PDA | tr -d '\r')" = A055MUBUGDZB2
test "$(phone shell id -u | tr -d '\r')" = 2000
slot=$(phone shell mktemp -d /data/local/tmp/a05-sysread-XXXXXXXX | tr -d '\r')
[[ "$slot" =~ ^/data/local/tmp/a05-sysread-[A-Za-z0-9]{8}$ ]] || exit 1
trap 'phone shell "rm -f $slot/bench && rmdir $slot"' EXIT
phone push local/a05-system-read "$slot/bench"
test "$(sha256sum local/a05-system-read | cut -d' ' -f1)" = \
  "$(phone shell sha256sum "$slot/bench" | cut -d' ' -f1)"
phone shell "cd $slot && chmod 700 bench && ./bench" >local/system-read.jsonl
python3 tools/system_read_report.py local/system-read.jsonl
```
