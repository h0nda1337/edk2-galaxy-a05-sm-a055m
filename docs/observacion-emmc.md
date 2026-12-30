# Diagnóstico de la cabecera GPT y del reloj de la eMMC

**La marca 14 solo se ha probado en QEMU.** La [última captura del teléfono](hardware-emmc.md#capacidad-y-primera-lectura) corresponde a la marca 8. La eMMC respondió y se leyó el sector 1, pero el firmware se detuvo en `GPT LAYOUT`. Se reproducen las mismas cuatro líneas en [31 escenarios distintos](gpt.md#comparación-de-las-marcas-8-y-9-con-las-50-entradas). Para distinguirlos hace falta observar más datos del arranque real.

El perfil `emmc-observe` conserva el recorrido de [lectura verificada sobre la ventana de sistema](control-sistema.md#comparación-desde-edk-ii) de la marca 12. El controlador solo lee la tarjeta. Instalar cualquier imagen de diagnóstico sí modifica `boot` y conlleva [riesgo de pérdida de datos](../README.md). La comparación local de archivos no demuestra que el teléfono pueda arrancarlos o recuperarse.

## Qué significa la pantalla

Este ejemplo simula el reloj que mostró la foto de la marca 8. Los campos adicionales son del modelo.

```text
A05P14 122142720 H01 T57 R8 L03 C02200199 P0602 G2 V0 PIO
```

| Campo | Interpretación |
| --- | --- |
| `122142720` | Sectores de 512 bytes. Son 58,24 GiB. |
| `H` | Byte 185 de EXT_CSD en hexadecimal. Los cuatro bits bajos indican 0 heredado, 1 HS, 2 HS200 o 3 HS400. Los altos conservan el código de fuerza de salida. |
| `T` | Byte 196 en hexadecimal, modos anunciados por la tarjeta. Los bits 4 y 6 corresponden a HS200 y HS400 a 1,8 V. |
| `R` | Revisión de EXT_CSD, 7 u 8. |
| `L` | Byte 248 en hexadecimal, tiempo genérico para CMD6 en múltiplos de 10 ms. El lector deja el valor desconocido si el campo es cero. Este perfil nunca emite CMD6. |
| `C` | Valor inicial de MSDC_CFG, antes de solicitar la salida de reloj. |
| `P` | Bits de los dos selectores y sus compuertas en TOPCKGEN. La máscara es `0x8783`. |
| `G` | Entero de dos bits. El bit 0 viene de INFRACFG_AO + `0x94`, bit 2. El bit 1 viene de `0xc8`, bit 9. |
| `V` | Variaciones de la [geometría GPT](gpt.md#cómo-interpretar-la-pantalla). Solo se actualiza en la fase X3. |
| `PIO` o `X3` | La primera cabecera sigue visible durante la preparación. X3 se dibuja al terminar la comparación DMA previa. Aún hacen falta las tres filas de resultados. |

Se contrastan las [definiciones de EXT_CSD](https://github.com/torvalds/linux/blob/v6.6/include/linux/mmc/mmc.h), el [tiempo genérico de cambio](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/core/mmc.c#L545-L551) y la [tabla de relojes del firmware de fábrica](results/msdc-clock-map.json). El nombre de la entrada seleccionada y los modos admitidos ayudan a estudiar [el enlace](enlace-emmc.md). Quedan sin medir la frecuencia de la fuente y la tensión real del bus.

## Cuándo se descartan los resultados

1. Tras obtener EXT_CSD, [Observe.c](../A05Pkg/Drivers/A05Dxe/Observe.c) lee tres registros de estado. Solo se usan páginas ya identificadas por el diagnóstico. Se conserva la configuración heredada del bus y la [gestión local de CKPDN](emmc.md).
2. [Gpt.c](../A05Pkg/Drivers/A05Dxe/Gpt.c) conserva la primera lectura del LBA 1. Para las dos siguientes, el controlador prepara el destino con el complemento byte a byte de la primera. Un sector distinto produce `GPT UNSTABLE 2` o `GPT UNSTABLE 3` y detiene la prueba. Tres copias idénticas llenas de ceros o de unos producen `GPT ALL ZERO` o `GPT ALL FF`. Una firma diferente produce `GPT SIGNATURE`. En esos casos no se interpreta el resto de la cabecera ni se lee el arreglo. La estabilidad por sí sola no asegura que el contenido sea correcto.
3. Siguen vigentes la [máscara F, el índice I y los límites de la GPT](gpt.md#cómo-interpretar-la-pantalla), las dos copias de la geometría LP y los CRC de la referencia de 17 MiB por PIO. Si se llega hasta aquí se comprueban de nuevo los tres registros, antes de preparar DMA.
4. Se comparan 33 MiB por DMA antes de medir. Ya en las tres rondas, cada fila se verifica al salir del cronómetro. Son 99 MiB en total. [ReadTest.c](../A05Pkg/Drivers/A05Dxe/ReadTest.c) vuelve a leer los selectores tras la última fila. Un cambio en los bits observados en cualquiera de las dos comprobaciones produce `CLOCK PATH CHANGED`. Las tres muestras no excluyen cambios transitorios entre ellas.
5. Solo se muestran cifras después de verificar la restauración del controlador. `BACK 1` se refiere a los registros del host de eMMC. El archivo `boot.img` original se restaura por separado.

Una foto legible de las cuatro líneas permite transcribirlas a texto. Para una parada de GPT o de los selectores se usa la primera orden. La segunda requiere las tres filas completas con p50 y p95 en ns. Ambas admiten también el JSON del [lector de glifos](../tools/read_emmc_photo.py). Una transcripción no acredita su procedencia.

```sh
python3 tools/a05_gpt_report.py local/parada.txt
python3 tools/compare_emmc_read.py local/lecturas.txt
```

## Ensayos reproducibles sin teléfono

La [matriz](results/qemu-storage-observe.json) incluye 198 casos en EL1 y EL2, dos árboles de dispositivo y tres entradas. Hubo 204 recorridos completos, 1824 paradas previstas y 348 rechazos previos al acceso al periférico. Los casos de inestabilidad cambian el primer byte de la segunda copia o el último de la tercera. También se alteró un selector o una compuerta antes y después del bloque de mediciones. Los cuatro casos ocultaron las cifras. Al modificar otros campos del mismo registro se completaron las lecturas.

Doce ejecuciones adicionales con el [complemento de caché](verificacion-emmc.md#ver-qué-líneas-de-caché-recorre-el-binario) conservaron los 11 688 rangos con barrera de la marca 12. La reproducción del temporizador aplicó 24 secuencias al objeto RELEASE. La [comparación de las 50 entradas](results/qemu-pit-layout.json) cubrió otros 184 arranques de la marca 14. La capacidad, el contenido de EXT_CSD, la GPT, los registros y los tiempos de QEMU son sintéticos. Las muestras EROFS proceden de la imagen de fábrica.

Se necesita el [emulador con el modelo MSDC0](emmc.md#repetir-en-la-pc) de esta revisión y su complemento. En Bash, fijar `EDK2`, `STOCK`, `SUPER_IMAGE`, `emu` y `plugin`. Usar directorios nuevos. Para preparar los archivos de prueba locales, seguir la [verificación de paquetes](paquetes.md) con `--profile emmc-observe`. `TAR` designa el diagnóstico RELEASE, `ROLLBACK` la copia de fábrica y `BOOT` el boot.img original.

```bash
set -eu
ws=$(mktemp -d)
python3 tools/build_sec_qemu.py --phone --emmc-observe --edk2 "$EDK2" --workspace "$ws" --jobs 6
python3 tools/build_sec_qemu.py --phone --emmc-observe --edk2 "$EDK2" --workspace "$ws" --jobs 6 --release
base="$ws/Build/GalaxyA05-EmmcObserve"
rel="$base/RELEASE_GCC/FV/GALAXY_A05_EMMC_OBSERVE.fd"
dbg="$base/DEBUG_GCC/FV/GALAXY_A05_EMMC_OBSERVE.fd"
python3 tools/check_dxe_code.py "$rel" --profile emmc-observe --reference docs/results/emmc-observe-code.json
python3 tests/check_rounds.py "$rel" --edk2 "$EDK2"
```

La matriz usa seis combinaciones. Los informes del TAR se vinculan a la huella del archivo y a los bytes del FD que contiene. El resumen exige ambos niveles de excepción para cada caso y verifica el par de paquetes.

```bash
log=$(mktemp -d)
for input in rel dbg TAR; do
  for tree in synthetic factory; do
    args=("${!input}")
    if [[ $tree == factory ]]; then args+=("$STOCK/board.dtb"); fi
    if [[ $input == TAR ]]; then args+=(--from-boot-tar); fi
    args+=(--a05-emulator "$emu" --profile emmc-observe --super-image "$SUPER_IMAGE")
    python3 tests/check_phone_storage.py "${args[@]}" --report "$log/matrix-$input-$tree.json"
    python3 tests/check_phone_storage.py "${args[@]}" --case ok --cache-plugin "$plugin" \
      --report "$log/cache-$input-$tree.json"
  done
done
python3 tests/summarize_observe.py --release "$rel" --debug "$dbg" --stock-boot "$BOOT" \
  --diagnostic "$TAR" --restore "$ROLLBACK" --matrix "$log"/matrix-*.json --cache "$log"/cache-*.json
```
