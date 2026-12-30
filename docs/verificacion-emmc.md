# Verificación de lectura completa antes del cronómetro

El perfil experimental `emmc-verify` (marca 10) añade a [la marca 9](gpt.md) una comparación de todos los bytes que se solicitarán en una ronda. El código solo lee sectores. Conserva la salida de reloj heredada, con la misma activación temporal que las marcas 8 y 9, y no cambia el modo de la tarjeta. Solo se ha ejecutado con datos sintéticos en QEMU.

## Qué comprueba

[Verify.c](../A05Pkg/Drivers/A05Dxe/Verify.c) actúa tras las comprobaciones de GPT, particiones y geometría LP. El controlador descarta los tiempos si falla una de las operaciones.

1. Se lee una página de referencia de 4 KiB por PIO. Después se guardan en otra asignación de RAM los 16 MiB iniciales de la ventana en bloques de 128 KiB y las 256 páginas de la secuencia aleatoria. La página inicial debe coincidir. La captura ocupa 17 MiB.
2. Se coteja por DMA la primera página de 4 KiB. Se repiten sin cronometrar las 400 solicitudes de una ronda y se compara cada byte contra la captura por PIO. Las 16 lecturas de 1 MiB y las 128 lecturas de 128 KiB se comparan contra la misma zona de 16 MiB. El DMA solo usa el búfer protegido de 1 MiB. La captura por PIO no figura en sus descriptores.
3. Tras cotejar los 33 MiB aparece `C33 X3` y empiezan [las tres rondas](../A05Pkg/Drivers/A05Dxe/Rounds.c). Cada ronda conserva la lectura de referencia de 4 KiB por DMA y las 400 solicitudes cronometradas. La pantalla muestra las medianas tras la reposición del host. Una parada invalida el resultado aunque se vea `C33`.
4. Si el motor queda activo o se altera una guarda, se conservan las asignaciones hasta el reinicio. Al cerrar sin cuarentena se limpian y liberan las dos asignaciones.

Hay 385 solicitudes PIO a la ventana y 1668 inicios DMA en un recorrido completo. Cada lectura lógica de 1 MiB se divide en dos transferencias de 512 KiB. La verificación se realiza sobre la ventana aprobada dentro de `super`. No compara contra una copia externa del firmware de fábrica y no puede descartar un fallo idéntico en ambas rutas. Tampoco compara todo el contenido durante las rondas cronometradas. El recorrido de verificación puede calentar la caché interna de la eMMC, una diferencia frente a la [referencia Android](almacenamiento.md).

## Interpretar una parada

| Código | Comprobación |
| --- | --- |
| `DMA RESTORE` | Dirección, control o estado DMA distintos tras la restauración. Se retiene la memoria hasta el reinicio. |
| `CHECK MEMORY`, `CHECK STATE`, `CHECK LIMIT` | Reserva de referencia, secuencia de fases o límite de la fase de comprobación |
| `PIO MISMATCH` | Primera página distinta entre las dos lecturas por PIO |
| `DMA MISMATCH` | Diferencia en una página de referencia de 4 KiB |
| `DATA 1M`, `DATA 128K`, `DATA 4K` | Diferencia dentro de una solicitud completa durante la verificación previa |

Los ensayos inyectan un bit incorrecto en posiciones interiores de ambas mitades de 1 MiB, de los bloques de 128 KiB y de las páginas de 4 KiB. Se ensayan también los últimos bloques de las tres filas y alteraciones en las referencias. El modelo comprueba independientemente las direcciones, la secuencia y el número de transferencias. El monitor exige la parada correspondiente sin entregar un resultado de rendimiento.

## Trabajo del procesador en QEMU

El [controlador](../A05Pkg/Drivers/A05Dxe/MsdcDma.c) prepara cuatro listas de descriptores al abrir la sesión. Cada petición copia la plantilla de 4 KiB, 128 KiB o la de la mitad correspondiente del bloque de 1 MiB. Se conservan las comprobaciones de rango, propiedad de la lista, guardas y finalización. Tras detener el motor se invalidan juntas cuatro líneas contiguas de 64 bytes por vuelta y se ejecuta una barrera al final. Solo se aplica al búfer reservado, con dirección alineada y tamaño múltiplo de 256. Las demás geometrías usan la [rutina de EDK II](https://github.com/tianocore/edk2/blob/2970e5699ba6267f3384ffab20f96647578aebc8/ArmPkg/Library/ArmCacheMaintenanceLib/ArmCacheMaintenanceLib.c).

[Instrucciones invitadas estimadas por solicitud](results/qemu-dma-work.json), con la misma carga de 400 solicitudes por ronda y tres rondas. Se comparó [el código inicial de la marca 10](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/commit/a499f5a05e0c261cbae13a3189fbb69b956ba19f) con el que lleva las optimizaciones. El mismo resultado se repitió con entrada EL1 y EL2 y dos árboles de dispositivos. La imagen RELEASE extraída del TAR dio los mismos valores que su FD.

| Lectura | p50 inicial | p50 optimizada | Reducción p50 | p95 inicial | p95 optimizada |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 MiB | 139 504 | 45 440 | 67,4 % | 139 504 | 45 440 |
| 128 KiB | 19 248 | 7 392 | 61,6 % | 19 248 | 7 408 |
| 4 KiB | 3 024 | 2 432 | 19,6 % | 3 024 | 2 448 |

La [matriz funcional](results/qemu-storage-verify.json) se ejecutó por separado con 178 casos, dos niveles de excepción, dos árboles y tres entradas (FD RELEASE, FD DEBUG y RELEASE extraído del TAR). De 2136 ejecuciones, 180 completaron la lectura, 1608 pararon en el fallo previsto y 348 rechazaron el árbol antes de acceder al controlador. Incluye fallos al reponer la dirección, el control y la configuración DMA. Las [huellas del código](results/emmc-verify-code.json) permiten comparar las secciones ejecutables de una recompilación.

## Repetir en la PC

Usar las [fuentes fijadas y el emulador de la misma revisión](emmc.md#repetir-en-la-pc). El modelo no conecta ningún disco al invitado.

```bash
python3 tools/build_sec_qemu.py --phone --emmc-verify --release \
  --edk2 "$EDK2" --workspace "$HOME/a05-verify" --jobs 6
fd="$HOME/a05-verify/Build/GalaxyA05-EmmcVerify/RELEASE_GCC/FV/GALAXY_A05_EMMC_VERIFY.fd"
python3 tests/check_phone_storage.py "$fd" "$STOCK/board.dtb" \
  --a05-emulator "$emu" --profile emmc-verify --report local/verify.json
python3 tests/check_phone_storage.py "$fd" "$STOCK/board.dtb" \
  --a05-emulator "$emu" --profile emmc-verify --case ok --icount --report local/icount.json
```

La última orden usa [el contador de instrucciones de QEMU](https://www.qemu.org/docs/master/devel/tcg-icount.html) con `shift=0`. Cada unidad de tiempo virtual de un nanosegundo representa una instrucción invitada, con el redondeo del contador ARM. El dispositivo entrega datos sintéticos sin simular la duración de la E/S real. Las estimaciones solo sirven para comparar el trabajo de CPU de dos versiones bajo la misma emulación. No miden ciclos físicos, latencia del teléfono ni MB/s de la tarjeta.

## Ver qué líneas de caché recorre el binario

El [complemento de QEMU](../tests/fixtures/a05-ivac.c) usa la [API de TCG](https://www.qemu.org/docs/master/devel/tcg-plugins.html) para leer el operando de cada `DC CIVAC` y `DC IVAC` ejecutado. Agrupa direcciones contiguas de 64 en 64 y distingue un salto de dirección de una barrera `DSB SY`. El [verificador de la PC](../tests/dma_cache.py) obtiene del dispositivo simulado la dirección de los descriptores. A partir del primer acceso de mantenimiento que toca esa reserva, exige la secuencia completa de listas, centinelas, datos y guardas. El complemento no modifica el firmware.

Las [16 ejecuciones](results/qemu-dma-cache.json) dieron la misma secuencia de 11 679 intervalos terminados en barrera. En cada una hubo 1668 transferencias, con 2 162 944 líneas invalidadas para los datos. Incluyen cuatro referencias de 4 KiB y cuatro recorridos de 33 MiB. Una prueba de control omitió de la traza una única instrucción `DC IVAC` ejecutada y el verificador rechazó la secuencia. Esto permite detectar saltos, duplicados y barreras ausentes en el código ejecutado. La coherencia física de la memoria y el dispositivo sigue pendiente de comprobar en el A05.

Para repetir el ensayo se necesita una compilación de QEMU con complementos, `cc`, `pkg-config` y los encabezados de GLib. Usar una carpeta nueva para esta compilación y el `fd` de la marca 10. La opción de traza se ejecuta por separado del contador de instrucciones.

```bash
sim="$HOME/a05-qemu-ivac"
python3 tools/build_virt_gic.py local/qemu-10.0.13.tar.xz \
  --workspace "$sim" --msdc-model --plugins --jobs 6
plugin="$sim/build/a05-ivac.so"
cc -std=c11 -O2 -fPIC -shared -Wall -Wextra -Werror \
  -I"$sim/qemu-10.0.13/include/qemu" $(pkg-config --cflags glib-2.0) \
  tests/fixtures/a05-ivac.c -o "$plugin" $(pkg-config --libs glib-2.0)
python3 tests/check_phone_storage.py "$fd" "$STOCK/board.dtb" \
  --a05-emulator "$sim/build/qemu-system-aarch64" --profile emmc-verify \
  --case ok --cache-plugin "$plugin" --report local/cache.json
python3 -m unittest discover -s tests -p 'test_dma_cache.py'
```
