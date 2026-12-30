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
| `CHECK MEMORY`, `CHECK STATE`, `CHECK LIMIT` | Reserva de referencia, secuencia de fases o límite de la fase de comprobación |
| `PIO MISMATCH` | Primera página distinta entre las dos lecturas por PIO |
| `DMA MISMATCH` | Diferencia en una página de referencia de 4 KiB |
| `DATA 1M`, `DATA 128K`, `DATA 4K` | Diferencia dentro de una solicitud completa durante la verificación previa |

Los ensayos inyectan un bit incorrecto en posiciones interiores de ambas mitades de 1 MiB, de los bloques de 128 KiB y de las páginas de 4 KiB. Se ensayan también los últimos bloques de las tres filas y alteraciones en las referencias. El modelo comprueba independientemente las direcciones, la secuencia y el número de transferencias. El monitor exige la parada correspondiente sin entregar un resultado de rendimiento.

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
