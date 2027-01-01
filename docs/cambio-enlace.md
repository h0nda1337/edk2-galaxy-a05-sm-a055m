# Ensayo de HS a HS400 y regreso

La aplicación `A05Handoff.efi -linksim` de la [Shell de QEMU](consola.md) comprueba si los resultados de [ajuste de HS200 y HS400](enlace-emmc.md) se pueden combinar en una secuencia que mantenga coordinados el host y la tarjeta. El programa ensaya el regreso al modo inicial y comprueba los datos en las tres etapas. Todos los valores eléctricos y las respuestas son simulados.

Este código está limitado a la aplicación de laboratorio. [La interfaz](../A05Pkg/Include/Library/A05LinkSim.h) carece de direcciones físicas, LBA y transporte eMMC. Los seis símbolos externos del [coordinador](../A05Pkg/Library/A05StrobeLib/LinkSim.c) corresponden a funciones de memoria y calibración. Las respuestas provienen del [modelo de la Shell](../A05Pkg/Applications/Handoff/StrobeTest.c) o de un [programa AArch64](../tests/ReplayLink.c) que enlaza los mismos objetos del firmware. El perfil `qemu-shell` queda fuera de los perfiles admitidos por el empaquetador de Android.

Una variante en la misma Shell, [el ensayo de registros](registros-enlace.md), traduce cada paso de P15 a las palabras simuladas del controlador y la tarjeta. El coordinador lógico se mantiene sin acceso a registros físicos.

## Secuencia

Se modelan dos entradas posibles en HS con ocho líneas, SDR y DDR. La [medición física de P14](hardware-emmc.md#p14-en-el-teléfono) muestra `H01` y `C02200199`, compatibles con DDR52. La pantalla identifica la fuente del reloj sin medir sus Hz ni la tensión. El modelo presupone señal de 1,8 V, fuerza de salida predeterminada y un reloj lento a un cuarto del rápido. Por ejemplo, con una fuente simulada de 400 MHz usa 50 y 200 MHz. Se comprueban la divisibilidad exacta, los [límites del bus](enlace-emmc.md#tiempo-mínimo-de-los-datos) y los datos de la tarjeta antes del primer intercambio.

La secuencia se basa en la [entrada en HS200](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/core/mmc.c#L1459-L1528), en la [ida y vuelta de HS400](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/core/mmc.c#L1162-L1334) y en los [divisores de MediaTek](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L895-L938). Los eventos del ensayo representan estados lógicos. El modelo separa el ajuste del host de la confirmación de la tarjeta y añade verificaciones de datos.

| Etapa | Comprobaciones |
| --- | --- |
| HS recibido | Respuesta de transferencia lista, EXT_CSD y una página de referencia de 4096 bytes en RAM. Si parte de DDR, pasa a SDR de ocho líneas a baja frecuencia. |
| HS200 | Confirma HS_TIMING y el host a frecuencia baja, sube el reloj simulado, ejecuta 392 pruebas del patrón de CMD21 y vuelve a contrastar EXT_CSD. |
| HS400 | Vuelve a HS, selecciona ocho líneas DDR y coordina el cambio de modo. Comprueba 104 respuestas simuladas para ajustar el estrobo, verifica el estado, EXT_CSD y la página. |
| Regreso | Baja el reloj en HS400, vuelve a HS con ocho líneas DDR y, si procede, a SDR. Comprueba EXT_CSD, la página y el estado final. |

El recorrido con reloj de entrada igual al de transición tiene 31 intercambios más 392 pruebas de HS200 y 104 de estrobo. Cada cambio del campo de tarjeta tiene un plazo simulado de [10 ms por unidad de GENERIC_CMD6_TIME](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/core/mmc.c#L589-L595). Para el laboratorio se exige un valor distinto de cero. El bit de reposo, el modo y la frecuencia del host se verifican en cada intercambio. El modelo exige una respuesta estricta de tarjeta lista en transferencia. La lectura de EXT_CSD excluye únicamente el byte BUS_WIDTH de solo escritura. El modelo controla el ancho por separado.

Una respuesta perdida, un plazo vencido, un estado inesperado o una longitud incorrecta detienen la secuencia. El modelo nunca intenta invertir a ciegas un cambio incierto. Cuando la única diferencia está en la página de HS400 y el intercambio terminó con el host en reposo, se conserva el error y se comprueba el regreso. Solo se marca restaurado si terminan todas las verificaciones. En cualquier fallo se descartan los resultados de ajuste, incluso si el regreso fue correcto. Este indicador corresponde al modelo de enlace. La restauración de `boot.img` después de una prueba física es un procedimiento independiente.

## Regreso a la frecuencia de entrada

Las [hipótesis del reloj de P14](reloj-emmc.md#cómo-contrastar-los-dos-divisores-con-una-foto) permiten que la frecuencia de entrada difiera de la que se usa al cambiar de modo. Para cubrirlo, el laboratorio admite dos tipos de entrada excluyentes.

* El caso original recibe una fuente en Hz enteros. Mantiene los criterios de divisibilidad y usa un cuarto de la frecuencia rápida para las transiciones y para el estado inicial.
* El nuevo caso recibe una PCW, un código de divisor y el cociente DDR supuesto, /8 o /12. El [cálculo](../A05Pkg/Library/A05StrobeLib/Pll.h) comprueba los límites con productos enteros antes de redondear. Los Hz que intercambian el modelo y la aplicación se redondean hacia arriba. No se elige entre los campos de P15 ni se presupone que la frecuencia sea real.

El ejemplo de la Shell usa `PCW=0x1713B1` y código 2, ambos **sintéticos**. Un oscilador de referencia de 26 MHz da unos 600 MHz de fuente. En DDR con /12 da 49 999 993 Hz nominales. La ruta rápida con /4 da 149 999 978 Hz y su cuarto da 37 499 995 Hz. Volver únicamente al modo DDR dejaría la frecuencia de transición en lugar de la inicial.

Cuando difieren, se añaden cuatro intercambios. Antes de cambiar de ancho se reduce el reloj del host y se verifica el estado. Al regresar a DDR se recupera la frecuencia de entrada, se confirma el estado y se comprueban EXT_CSD, la página y el estado final. La Shell exige 35 pasos y rechaza una frecuencia incorrecta en el paso 32. También se rechaza cualquier plan que requiera acelerar el reloj de entrada antes de cambiar de ancho. No hay cambios de voltaje ni de frecuencia en el teléfono.

## Cuánto falta para la lectura de 1 MiB

[La captura de P14](hardware-emmc.md#p14-en-el-teléfono) exige mejorar el caudal de 1 MiB por un factor de 3,442 y reducir el tiempo mediano por un factor de 3,457. Si se conserva la fuente y cada intervalo completo se acorta en proporción al reloj, dividir el tiempo por tres aún dejaría **548,052 µs** por encima de la mediana objetivo. Dividirlo por cuatro dejaría margen. Es una comparación aritmética para decidir qué investigar después de P15. Las esperas de la tarjeta, la gestión de DMA y el coste de software pueden variar de otra forma.

| Escenario para bloques de 1 MiB | MB/s | p50 en µs | p95 en µs |
| --- | ---: | ---: | ---: |
| P14 medido | 84,108 | 12 431,462 | 12 718,462 |
| Hipótesis /12 a /4, factor 3 | 252,324 | 4143,821 | 4239,487 |
| Hipótesis /8 a /2, factor 4 | 336,432 | 3107,866 | 3179,616 |
| Objetivo de One UI | 289,478 | 3595,769 | 3851,077 |

El modelo de enlace comprueba protocolos y respuestas sintéticas. Las dos filas hipotéticas no son resultados del emulador ni del teléfono.

## Resultados en la PC

El [informe](results/qemu-link-sim.json) contiene **35 665 casos por compilación**. Se ejecutaron los objetos de DEBUG y RELEASE bajo `qemu-aarch64` y se compararon con una [secuencia independiente de Python](../tests/check_link_sequence.py). En los 33 113 casos originales, los 48 recorridos nominales cubren dos modos de entrada, ocho frecuencias de origen y tres plazos. Otros 16 casos permiten variar u omitir el byte BUS_WIDTH al leer EXT_CSD. Los 33 049 rechazos previstos incluyen los siguientes controles.

* Se inyectó un tiempo agotado y una advertencia en cada una de las 527 posiciones de ambas secuencias. Se comprobó la última operación ejecutada en cada fallo.
* Se alteró cada byte de las tres páginas y de las cuatro lecturas completas de EXT_CSD. También se dejaron bytes sin actualizar a ambos lados de los límites de 64 bytes.
* En 8450 recorridos la página de HS400 falló y el regreso se pudo comprobar. En 19 pruebas adicionales se perdió una respuesta durante ese regreso. Ninguna de las 19 marcó el enlace como restaurado.

Otros 2552 casos prueban los divisores y la recuperación del reloj de entrada. Hay 14 recorridos nominales y 633 configuraciones rechazadas antes de llamar al modelo. En tres recorridos se corrompió la página intermedia y se comprobó el regreso. Los 1585 fallos por espera agotada y las 291 respuestas de estado incorrectas cubren las tres hipótesis de reloj. En los 26 casos con página incorrecta y pérdida de respuesta en el regreso se descartó la restauración.

Los 72 arranques independientes no tuvieron discos. Se usaron EL1 y EL2, dos árboles de placa, tres distribuciones de RAM y ambas compilaciones. En 24 arranques se repitieron dos veces las tres pruebas de ajuste y enlace. Otros 24 intercalaron `-linksim` con la [prueba de escritura de 99 MiB en RAM](consola.md#verificar-las-escrituras-cortas-en-ram) y su fallo deliberado en la petición 1200. Los 24 controles de argumentos inválidos sirvieron para cotejar los mapas de memoria. El CRC de la ventana privada siguió siendo `7DC8F87F`.

## Repetición

Usar [el emulador de la placa](emmc.md#repetir-en-la-pc) en `EMU` y el árbol de fábrica en `STOCK/board.dtb`. Conservar las imágenes en sus directorios de compilación, junto a los objetos y bibliotecas de EDK II. El [resumen](../tests/summarize_link.py) coteja las huellas de los FD y los símbolos externos del coordinador. Los nombres de los registros identifican el árbol que se pasó en cada ejecución.

```bash
set -eu
ws=$(mktemp -d)
logs=$(mktemp -d)
base="$ws/Build/GalaxyA05-LabShell"
for mode in RELEASE DEBUG; do
  options=()
  if [[ $mode == RELEASE ]]; then options+=(--release); fi
  python3 tools/build_sec_qemu.py --phone --services qemu-shell --workspace "$ws" \
    --edk2 "$EDK2" --jobs 6 "${options[@]}"
  fd="$base/${mode}_GCC/FV/A05_LAB_SHELL.fd"
  python3 tests/check_link_sequence.py "$fd" --edk2 "$EDK2" > "$logs/vectors-$mode.json"
  for tree in stock synthetic; do
    args=()
    if [[ $tree == stock ]]; then args+=("$STOCK/board.dtb"); fi
    python3 tests/check_strobe.py "$fd" "${args[@]}" --edk2 "$EDK2" --a05-emulator "$EMU" \
      > "$logs/strobe-$mode-$tree.json"
    for shape in mblocks ranks contiguous; do
      python3 tests/check_ram_write.py "$fd" "${args[@]}" --a05-emulator "$EMU" \
        --ram-shape "$shape" --with-link > "$logs/ram-$mode-$tree-$shape.json"
    done
  done
done
python3 tests/summarize_link.py --logs "$logs" --release "$base/RELEASE_GCC/FV/A05_LAB_SHELL.fd" \
  --debug "$base/DEBUG_GCC/FV/A05_LAB_SHELL.fd"
python3 -m unittest discover -s tests -p 'test_link_sequence.py'
```

P14 validó la GPT primaria y midió las lecturas con el enlace heredado. Antes de un cambio de velocidad en hardware quedan por comprobar la frecuencia efectiva, la señalización, la recuperación del controlador y el ajuste de las fases. El ensayo de la Shell no activa HS400 en el teléfono.
