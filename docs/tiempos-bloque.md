# Cuánto tarda cada parte de la E/S en One UI

En el SM-A055M con `A055MUBUGDZB2`, **las 144 llamadas de 1 MiB tuvieron dos solicitudes de 512 KiB pendientes a la vez**. La aplicación hizo una sola llamada síncrona a la vez (QD1). Linux emitió la segunda mitad antes de recibir la finalización de la primera en las 48 lecturas F2FS, las 48 escrituras F2FS y las 48 lecturas del sistema. La mediana de separación entre envíos fue 54,077, 56,308 y 123,462 µs, respectivamente. Cada llamada de 128 KiB o de 4 KiB se correspondió con una sola solicitud en `mmcblk0`.

El [controlador actual de EDK II](../A05Pkg/Drivers/A05Dxe/Msdc.c) espera la finalización de una mitad antes de preparar la siguiente. La traza permite estudiar ese intervalo. Dos solicitudes pendientes en Linux no prueban que la tarjeta transfiera ambas en paralelo ni que use CMDQ. El [controlador MediaTek de Linux 6.6](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L2792-L2801) limita cada solicitud a 512 KiB.

El [ensayo de caché en QEMU](dma-solapada.md) mide cuánto trabajo de la CPU puede coincidir con la espera de la segunda mitad manteniendo un solo comando de datos activo.

## Resultados con rastreo

Las latencias están en µs. La columna de llamada cubre `pread` o `pwrite`. La columna de bloque abarca desde el primer `block_rq_issue` hasta el último `block_rq_complete` de esa llamada, incluidos los períodos de espera. Cada par muestra p50 y p95. Se tomó la mediana de cada indicador de las tres rondas. El caudal usa la duración de la fila completa. El lector comprueba por separado los 99 MiB escritos y deja `fdatasync` fuera del tiempo de escritura.

| Prueba | Bloque lógico | MB/s | Llamada p50 / p95 | Bloque p50 / p95 | Margen hipotético por llamada |
| --- | --- | ---: | ---: | ---: | ---: |
| Lectura F2FS | 1 MiB | 285,080 | 3642,154 / 3851,385 | 3381,154 / 3476,923 | 212,342 |
| Lectura F2FS | 128 KiB | 211,283 | 616,000 / 673,462 | 516,846 / 573,770 | 80,768 |
| Lectura F2FS | 4 KiB | 22,008 | 171,923 / 232,231 | 103,385 / 161,462 | 70,538 |
| Escritura F2FS | 1 MiB | 224,767 | 4532,231 / 7629,154 | 4193,846 / 6928,923 | −913,846 |
| Escritura F2FS | 128 KiB | 215,715 | 610,384 / 630,462 | 506,846 / 513,539 | 110,461 |
| Escritura F2FS | 4 KiB | 33,663 | 118,385 / 137,462 | 46,770 / 64,923 | 67,384 |
| Lectura EROFS | 1 MiB | 123,352 | 9396,231 / 10170,693 | 3630,461 / 3945,231 | −94,154 |
| Lectura EROFS | 128 KiB | 93,138 | 1535,923 / 1881,770 | 667,307 / 776,077 | −121,539 |
| Lectura EROFS | 4 KiB | 19,922 | 198,538 / 278,769 | 107,923 / 164,000 | 66,334 |

El rastreo y la elección del archivo pueden afectar las cifras. Estas mediciones complementan las [metas originales sin rastreo](almacenamiento.md#referencia-para-la-prueba-corta-de-edk-ii). En EROFS, la mediana de tiempo entre la última finalización y el retorno de la lectura de 1 MiB fue de 5282,385 µs. En F2FS fue de 87,615 µs. La prueba no identifica la causa de esa diferencia. No se obtuvieron eventos de comandos MMC ni la velocidad eléctrica del bus.

### Cómo interpretar el margen

Se plantea un cálculo condicional. Si se conservaran los intervalos de bloque de Android, ¿cuánto tiempo adicional constante podría llevar cada llamada para cumplir los tres límites? Para el caudal se resta la mediana de las sumas de intervalos de bloque al tiempo máximo de la fila, se divide entre el número de llamadas y se redondea hacia abajo a nanosegundos enteros. Para cada percentil se resta al objetivo la mediana de ese percentil de los intervalos. Se toma el menor de los tres resultados.

En escritura de 1 MiB, el p95 del bloque ya excede el objetivo de 6015,077 µs. Con 16 muestras el p95 de cada ronda es su máximo. Las tres rondas muestran por qué acelerar únicamente la preparación de la llamada podría resultar insuficiente. La prueba describe un escenario de One UI. La espera eléctrica, la planificación del controlador y el tiempo de la tarjeta están mezclados en el intervalo. La medición del firmware en el teléfono sigue pendiente.

## Reproducción con el temporizador de P14

El [ensayo AArch64](../tests/check_read_replay.py) enlaza el objeto RELEASE de [Rounds.c](../A05Pkg/Drivers/A05Dxe/Rounds.c) y su biblioteca de impresión con un contador y una interfaz de bloques simulados. Se comprueba la sección de código del controlador frente al FD. Se usó una cabecera sintética de HS400 para poder auditar la aritmética a la velocidad de referencia. **Ninguna de estas cifras mide el rendimiento de EDK II en el teléfono.**

El [informe](results/qemu-read-replay.json) identifica las tres entradas por SHA-256 con saltos de línea LF. Las 3600 llamadas proceden del [control EROFS sin rastreo](results/android-system-read.jsonl) y las dos trazas de lectura de la tabla anterior. Se conservan la duración de cada llamada y el tiempo total de cada fila. El modelo acumula el tiempo restante al final de la fila. Otras dos secuencias reutilizan solo los 2400 intervalos de bloque, sin tiempo adicional. En cada lectura de 1 MiB con dos solicitudes, ese intervalo empieza en el primer envío y termina en la última finalización. Se cuenta una sola vez la parte común.

El contador supuesto es el de [13 MHz medido desde Android](results/android-counter.json). Para cada duración en nanosegundos se busca el número entero de pulsos más cercano. Se exige una diferencia estrictamente inferior a 1 ns, compatible con el redondeo de los dos extremos. El temporizador convierte luego los pulsos a latencias redondeando hacia arriba y el caudal hacia abajo, igual que en el panel. Por eso el margen por llamada puede diferir ligeramente del cálculo anterior en ns.

| Intervalos de bloque | 1 MiB | 128 KiB | 4 KiB |
| --- | ---: | ---: | ---: |
| F2FS, pulsos por llamada | +2760 | +1049 | +917 |
| Indicador que limita F2FS | Caudal | p95 | p95 |
| EROFS, pulsos por llamada | −1224 | −1581 | +862 |
| Indicador que limita EROFS | p95 | p95 | Caudal |

En EROFS los dos tamaños secuenciales ya exceden el p95 de referencia en unos 94 y 122 µs antes de añadir trabajo de software. Si se repiten esos intervalos, reducir solo el tiempo que rodea la E/S será insuficiente. El controlador de EDK II puede tener otros intervalos de servicio. La comparación física debe conservar los tres límites y las verificaciones de datos.

En las cuatro filas con margen positivo se repitió el ensayo añadiendo ese coste constante a cada operación y después un pulso más, unos 77 ns. El [comparador](../tools/compare_emmc_read.py) aceptó el primer caso y rechazó el segundo en las cuatro filas. El campo `boundary_meets_target` registra ambos resultados en ese orden. Las filas que ya excedían la meta conservaron sus tiempos. Los ensayos usan las mismas trazas en nueve secuencias y no envían comandos a una tarjeta.

Para repetir la prueba con el [árbol de compilación de P14](observacion-emmc.md#ensayos-reproducibles-sin-teléfono), se requiere `aarch64-linux-gnu-gcc` con bibliotecas estáticas y `qemu-aarch64`. Las pruebas unitarias de la última línea solo necesitan Python 3.10 o posterior. La huella del FD puede variar en otro directorio de compilación. Para comparar los tiempos entre compilaciones se pueden cotejar los campos `sources` tras verificar el código del controlador.

```sh
mkdir -p local
python3 tests/check_read_replay.py "$rel" --edk2 "$EDK2" > local/replay.json
diff -u docs/results/qemu-read-replay.json local/replay.json
python3 -m unittest discover -s tests -p 'test_read_replay.py'
```

## Comprobación local

Se pueden recalcular las tablas sin teléfono, archivos del firmware ni bibliotecas externas con Python 3.10 o posterior. Los registros solo contienen medidas de las llamadas elegidas. Cada elemento de `calls` empieza con la duración de la llamada y sigue con una o más ternas de bytes, instante de envío y finalización. Ambos instantes son nanosegundos desde el inicio de esa misma llamada. Se unen los intervalos en orden, evitando contar dos veces el tiempo común. Los percentiles de componentes distintos se calculan por separado y en general no se pueden sumar.

| Prueba | Intervalos | Resumen |
| --- | --- | --- |
| Lectura F2FS | [1200 llamadas](results/oneui-trace-read.jsonl) | [JSON](results/oneui-trace-read.json) |
| Escritura F2FS | [1200 llamadas](results/oneui-trace-write.jsonl) | [JSON](results/oneui-trace-write.json) |
| Lectura EROFS | [1200 llamadas](results/oneui-trace-system.jsonl) | [JSON](results/oneui-trace-system.json) |

```sh
for mode in read write system; do
  python3 tools/qd1_trace.py "docs/results/oneui-trace-$mode.jsonl" | diff -u "docs/results/oneui-trace-$mode.json" -
done
python3 -m unittest discover -s tests -p 'test_qd1_trace.py'
```

## Captura opcional en Android

El [programa de la PC](../tools/capture_qd1_trace.py) pide al servicio local [Perfetto](https://perfetto.dev/docs/getting-started/ftrace) solo los dos [eventos de bloque de Linux](https://github.com/torvalds/linux/blob/v6.6/include/trace/events/block.h#L105-L211) por 7,5 segundos. Comprueba que no haya otra sesión en curso. La traza va a la memoria de la PC. El [analizador](../tools/qd1_trace.py) exige el [reloj de arranque](https://github.com/google/perfetto/blob/v46.0/protos/perfetto/trace/ftrace/ftrace_event_bundle.proto#L71-L89), el hilo de la prueba en cada envío y el emparejamiento de dispositivo, dirección y longitud para la finalización dentro de la llamada. Los errores de transferencia, pérdidas de eventos o lecturas incompletas invalidan el informe.

En [el control EROFS](control-sistema.md) se comprueba además el LBA de cada lectura contra la ventana del AP de fábrica. En F2FS el sistema asigna el espacio del archivo, sin direcciones predefinidas. Las direcciones, identificadores y tiempos absolutos se descartan antes de guardar el informe. La reproducción sin teléfono verifica los intervalos conservados. El emparejamiento con los datos del kernel solo se puede repetir durante una captura nueva.

Compilar las dos herramientas de confianza en Linux con GCC AArch64. Usar `ANDROID_SERIAL` para seleccionar el SM-A055M con la compilación indicada y ADB autorizado como usuario shell. En un entorno virtual con `perfetto==0.60.0`, el primer comando de captura lee exclusivamente archivos del sistema. Los otros dos crean cada uno un archivo temporal anónimo de 256 MiB en F2FS. La última prueba escribe otros 99 MiB en ese archivo. Cada ejecución transfiere y elimina su propio ejecutable temporal. No se accede a dispositivos de bloque desde la aplicación.

```sh
mkdir -p local
for tool in a05_read_bench a05_system_read; do
  aarch64-linux-gnu-gcc -static -O2 -std=c11 -Wall -Wextra -Werror -DA05_TRACE_CLOCK \
    "tools/$tool.c" -o "local/$tool-trace"
done
python3 tools/capture_qd1_trace.py system --helper local/a05_system_read-trace --output local/system.jsonl
python3 tools/capture_qd1_trace.py read --helper local/a05_read_bench-trace --output local/read.jsonl
python3 tools/capture_qd1_trace.py write --helper local/a05_read_bench-trace --output local/write.jsonl
```
