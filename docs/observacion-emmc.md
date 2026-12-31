# Diagnóstico de la cabecera GPT y del reloj de la eMMC

**[La marca 14 completó la prueba en el A05](hardware-emmc.md#p14-en-el-teléfono).** La [captura final](results/a05-observe-panel.json) muestra `H01 T57 R8 L0A C02200199 P0101 G0 V1 X3` y tres filas de lectura. `V1` distingue una cabecera GPT más larga que la que aceptaba la marca 8. Esa marca se detenía con las mismas cuatro líneas en [31 escenarios distintos](gpt.md#comparación-de-las-marcas-8-y-9-con-las-50-entradas).

El perfil `emmc-observe` conserva el recorrido de [lectura verificada sobre la ventana de sistema](control-sistema.md#comparación-desde-edk-ii) de la marca 12. El controlador solo lee la tarjeta. Instalar cualquier imagen de diagnóstico sí modifica `boot` y conlleva [riesgo de pérdida de datos](../README.md). La comparación local de archivos no demuestra que el teléfono pueda arrancarlos o recuperarse.

El [perfil P15](reloj-emmc.md) conserva la prueba de P14 y añade los campos `K`, `D` y `Z` para estudiar el reloj y la geometría de la GPT.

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

Una foto legible de las cuatro líneas permite transcribirlas a texto. Para una parada de GPT o de los selectores se usa la primera orden. La segunda requiere las tres filas completas con p50 y p95 en ns. La tercera orden comprueba si los tiempos son compatibles con el contador y el modo de bus. Las tres admiten el JSON del [lector de glifos](../tools/read_emmc_photo.py). Una transcripción no acredita su procedencia.

```sh
python3 tools/a05_gpt_report.py local/parada.txt
python3 tools/compare_emmc_read.py local/lecturas.txt
python3 tools/audit_emmc_read.py local/lecturas.txt
```

## Comprobación de los tiempos

La última fila de un resultado completo termina con `F` y ocho cifras hexadecimales. Es la frecuencia en Hz que usa [Rounds.c](../A05Pkg/Drivers/A05Dxe/Rounds.c) al pasar de pulsos a nanosegundos. Por ejemplo, `F00C65D40` significa 13 MHz. El reloj de la tarjeta es independiente. La máscara `F` de los errores de GPT solo aparece en una parada. Si alguna fila supera 58 caracteres, el firmware omite todas las cifras y muestra `STOP  PANEL RANGE`.

El [auditor](../tools/audit_emmc_read.py) aplica estas condiciones necesarias a una transcripción. Si hay una contradicción, imprime los motivos, devuelve el código 1 y deja el veredicto de rendimiento en `null`.

* Para cada latencia busca un número entero de pulsos compatible con el redondeo hacia arriba. Para el caudal calcula el intervalo compatible con el redondeo hacia abajo a tres decimales. A 13 MHz, 16 MiB a 289,478 MB/s admiten de 753 436 a 753 438 pulsos. Una latencia de 3 595 693 ns admite 46 744 pulsos, mientras que 3 595 694 ns no corresponde a ningún valor de ese contador.
* Contrasta el campo [CKMOD del host de 12 bits](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L820-L867) y los [modos anunciados por la eMMC](https://github.com/torvalds/linux/blob/v6.6/include/linux/mmc/mmc.h#L333-L361). Un enlace DDR52 de ocho líneas tiene un techo ideal de 104 MB/s. Una cifra de 289,478 MB/s sería incompatible con ese enlace. El límite de tiempo de transferencia usa la parte entera inferior para admitir la cuantización del contador. No se asume una frecuencia para los PLL.
* Al menos dos rondas tardaron como máximo la mediana de tiempo de fila. Al menos dos tuvieron un p50 igual o mayor que el publicado. Hay al menos una ronda en común y sus operaciones deben caber en ese tiempo. Se hace el mismo cálculo por separado para el p95. Se comprueba también el límite de doce segundos sumando dos veces el mínimo compatible con cada mediana y al menos una transferencia adicional de cada fila.
* Si el JSON incluye las celdas muestreadas de la foto, exige que reproduzcan cada carácter. Para una transcripción anterior a la incorporación de la frecuencia se puede indicar `--counter-hz` como hipótesis explícita. Si la frecuencia está impresa, el auditor rechaza cualquier valor distinto.

Las metas siguen siendo las de la [prueba corta de One UI](almacenamiento.md#referencia-para-la-prueba-corta-de-edk-ii). Una transcripción coherente que quede por debajo de ellas pasa la comprobación aritmética y conserva `meets_read_targets_if_confirmed=false`. El informe siempre indica `hardware_verified=false`.

## Ensayos reproducibles sin teléfono

La [matriz](results/qemu-storage-observe.json) incluye 198 casos en EL1 y EL2, dos árboles de dispositivo y tres entradas. Hubo 204 recorridos completos, 1824 paradas previstas y 348 rechazos previos al acceso al periférico. Los casos de inestabilidad cambian el primer byte de la segunda copia o el último de la tercera. También se alteró un selector o una compuerta antes y después del bloque de mediciones. Los cuatro casos ocultaron las cifras. Al modificar otros campos del mismo registro se completaron las lecturas.

El panel indicó 62,5 MHz en los casos completos con el contador virtual predeterminado. Doce ejecuciones adicionales con el [complemento de caché](verificacion-emmc.md#ver-qué-líneas-de-caché-recorre-el-binario) usaron el contador virtual a 13 MHz y conservaron los 11 688 rangos con barrera de la marca 12. El panel reprodujo los 13 MHz configurados. La reproducción del temporizador aplicó 24 secuencias al objeto RELEASE. Otra [prueba con 3600 llamadas guardadas de One UI](tiempos-bloque.md#reproducción-con-el-temporizador-de-p14) verificó el cálculo de latencias y caudal y el límite de un pulso en cuatro filas. La [comparación de las 50 entradas](results/qemu-pit-layout.json) cubrió otros 184 arranques de la marca 14. La capacidad, el contenido de EXT_CSD, la GPT, los registros y los tiempos de QEMU son sintéticos. Las muestras EROFS proceden de la imagen de fábrica.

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
    python3 tests/check_phone_storage.py "${args[@]}" --case ok --guest-counter-hz 13000000 --cache-plugin "$plugin" \
      --report "$log/cache-$input-$tree.json"
  done
done
python3 tests/summarize_observe.py --release "$rel" --debug "$dbg" --stock-boot "$BOOT" \
  --diagnostic "$TAR" --restore "$ROLLBACK" --matrix "$log"/matrix-*.json --cache "$log"/cache-*.json
```
