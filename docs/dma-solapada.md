# Trabajo de la CPU entre dos transferencias DMA

**Ensayo exclusivo de QEMU.** En [las trazas del A05](tiempos-bloque.md), One UI envió las dos mitades de 512 KiB de cada operación de 1 MiB antes de recibir la primera finalización. El perfil `qemu-overlap` mantiene un único comando de datos en vuelo. Aprovecha la espera de la segunda transferencia para terminar la invalidación de caché de la primera, ya detenida. Conserva QD1, las posiciones de la [muestra de sistema](control-sistema.md), los límites de acceso y la verificación de los 99 MiB cronometrados.

## Qué cambió

El [controlador](../A05Pkg/Drivers/A05Dxe/MsdcDma.c) compara las protecciones en grupos alineados de ocho bytes, manteniendo los 128 bytes a cada lado por transferencia y las dos páginas completas al final. Agrupa dieciséis instrucciones de invalidación por vuelta cuando el bloque lo permite. Conserva el tratamiento de colas, la barrera de sincronización y la ruta original de la biblioteca para geometrías incompatibles.

Para las 48 llamadas cronometradas de 1 MiB de las tres rondas, solo usa el camino solapado con líneas de 64 bytes y destinos consecutivos en la zona preparada.

1. Detiene la primera transferencia y comprueba errores, reposo y devolución del descriptor. Invalida los 128 bytes de cada extremo de esa mitad y revisa marcas y protecciones.
2. Prepara la segunda mitad en una región distinta y comprueba que siga a la primera. Solo tras validar ambas respuestas de tarjeta y arrancar el segundo DMA, si todavía espera su finalización, invalida las 8188 líneas interiores del primer destino.
3. Ante finalización inmediata o salida temprana, [el llamador](../A05Pkg/Drivers/A05Dxe/Msdc.c) termina el trabajo pendiente antes de devolver el control. Si el motor no se detiene, la memoria queda en cuarentena. Se retienen todas las métricas ante cualquier error.
4. Los datos se comparan fuera del cronómetro de cada fila con la muestra ya verificada por PIO y dos CRC de fábrica. El tiempo de la operación incluye ambos DMA y el mantenimiento de caché de las dos mitades.

## Resultados reproducibles

El contador [TCG icount de QEMU](https://www.qemu.org/docs/master/devel/tcg-icount.html) estima instrucciones invitadas. Con `shift=0`, un paso del reloj virtual de un nanosegundo equivale a una instrucción. La resolución del contador del invitado limita la estimación. Estas cifras carecen de equivalencia directa en ciclos, MB/s o µs del A05.

| Tamaño | p50 / p95 de `emmc-system` | p50 / p95 del ensayo | Reducción de p50 |
| --- | ---: | ---: | ---: |
| 1 MiB | 45 472 / 45 472 | 39 616 / 39 616 | 12,88 % |
| 128 KiB | 7424 / 7424 | 5936 / 5936 | 20,04 % |
| 4 KiB | 2448 / 2464 | 1472 / 1472 | 39,87 % |

La tabla usa finalización inmediata. Para separar la espera del trabajo fijo, [el emulador](../tests/fixtures/a05-msdc.inc) copia los datos en RAM y retrasa únicamente la señal de fin de la segunda mitad. La duración elegida es un parámetro de laboratorio. El [barrido](results/qemu-dma-intervals.json) abarca siete intervalos, dos compilaciones RELEASE, dos árboles de dispositivo y dos niveles de ejecución. Las estimaciones se reprodujeron en las cuatro combinaciones de árbol y nivel de cada perfil.

| Intervalo virtual | p50 de 1 MiB anterior | p50 de 1 MiB experimental | Consultas al estado de las 48 segundas mitades, anterior / experimental |
| ---: | ---: | ---: | ---: |
| 0 | 45 472 | 39 616 | Sin retardo |
| 256 | 45 712 | 39 648 | 720 / 96 |
| 1024 | 46 496 | 39 648 | 2784 / 96 |
| 4096 | 49 568 | 39 648 | 10 992 / 96 |
| 16 384 | 61 840 | 39 648 | 43 728 / 96 |
| 32 768 | 78 240 | 53 904 | 87 456 / 34 320 |
| 131 072 | 176 544 | 152 208 | 349 584 / 270 240 |

A 32 768 unidades, las consultas al estado bajaron un 60,76 %. La mediana de trabajo adicional frente a respuesta inmediata fue de 32 768 instrucciones en el control y 14 288 en el ensayo. La diferencia de 18 480 refleja el trabajo que coincidió con la espera en este modelo. En el controlador real falta medir el coste de las barreras, la invalidación, el acceso a los registros y la contención del bus.

El [informe de pruebas](results/qemu-overlap.json) resume 1608 arranques del perfil 13 en DEBUG y RELEASE. Hubo 120 lecturas completas, 1256 paradas esperadas y 232 rechazos antes de acceder al controlador. Incluye trece casos nuevos entre las dos mitades, entre ellos un error de comando, una página ausente y tres daños a las protecciones. En 32 arranques adicionales con trazas, ambos perfiles invalidaron las mismas 2 162 944 líneas de carga por ejecución. El ensayo añadió 96 barreras por las divisiones de los intervalos. También se comprobaron los [ejecutables del perfil](results/qemu-overlap-code.json) y 24 secuencias de temporización sintéticas.

## Repetición en la PC

Se necesitan el [emulador con el modelo MSDC0 y el complemento de caché](verificacion-emmc.md#ver-qué-líneas-de-caché-recorre-el-binario), el árbol de fábrica local y la imagen dispersa de `super` del control de sistema. El perfil 13 tiene su propio identificador de controlador y queda fuera de la lista de imágenes que se pueden empaquetar para Android.

```bash
python3 tools/build_sec_qemu.py --phone --qemu-overlap --edk2 "$EDK2" --workspace "$WORK" --release
fd="$WORK/Build/GalaxyA05-EmmcOverlap/RELEASE_GCC/FV/GALAXY_A05_EMMC_OVERLAP.fd"
python3 tools/check_dxe_code.py "$fd" --profile qemu-overlap --reference docs/results/qemu-overlap-code.json
python3 tests/check_rounds.py "$fd" --edk2 "$EDK2"
python3 tests/check_phone_storage.py "$fd" "$DTB" --profile qemu-overlap --a05-emulator "$EMU" \
  --super-image "$SUPER" --report local/overlap-release.json
python3 tests/check_phone_storage.py "$fd" "$DTB" --profile qemu-overlap --a05-emulator "$EMU" \
  --super-image "$SUPER" --case ok --icount --pair-delay 32768 --cache-plugin "$PLUGIN" \
  --report local/overlap-delayed.json
python3 tests/compare_dma_schedule.py "$SYSTEM_FD" "$fd" --dtb "$DTB" \
  --super-image "$SUPER" --a05-emulator "$EMU" > local/intervals.json
```

Para la matriz, repetir con DEBUG sin `--release` y con el árbol sintético omitiendo `"$DTB"`. Usar un nombre nuevo para cada informe. Para las trazas, repetir también con el perfil `emmc-system` y con respuesta inmediata omitiendo `--icount --pair-delay 32768`. El comparador usa los dos FD RELEASE.

Al recompilar `emmc-system` en otra carpeta coincidieron las siete secciones ejecutables con las [huellas archivadas](results/emmc-system-code.json). El hash global del FD cambió. Dentro de los módulos se observaron diferencias en las rutas de depuración y en los datos de protección de la pila de DXE. Para un paquete de teléfono se sigue exigiendo la comprobación completa de la pareja de imágenes correspondiente.
