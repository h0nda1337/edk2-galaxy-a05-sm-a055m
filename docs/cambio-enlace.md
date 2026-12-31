# Ensayo de HS a HS400 y regreso

La aplicación `A05Handoff.efi -linksim` de la [Shell de QEMU](consola.md) comprueba si los resultados de [ajuste de HS200 y HS400](enlace-emmc.md) se pueden combinar en una secuencia que mantenga coordinados el host y la tarjeta. El programa ensaya el regreso al modo inicial y comprueba los datos en las tres etapas. Todos los valores eléctricos y las respuestas son simulados.

Este código está limitado a la aplicación de laboratorio. [La interfaz](../A05Pkg/Include/Library/A05LinkSim.h) carece de direcciones físicas, LBA y transporte eMMC. Los seis símbolos externos del [coordinador](../A05Pkg/Library/A05StrobeLib/LinkSim.c) corresponden a funciones de memoria y calibración. Las respuestas provienen del [modelo de la Shell](../A05Pkg/Applications/Handoff/StrobeTest.c) o de un [programa AArch64](../tests/ReplayLink.c) que enlaza los mismos objetos del firmware. El perfil `qemu-shell` queda fuera de los perfiles admitidos por el empaquetador de Android.

## Secuencia

Se modelan dos entradas posibles en HS con ocho líneas, SDR y DDR. La [medición física de P14](hardware-emmc.md#p14-en-el-teléfono) muestra `H01` y `C02200199`, compatibles con DDR52. La pantalla identifica la fuente del reloj sin medir sus Hz ni la tensión. El modelo presupone señal de 1,8 V, fuerza de salida predeterminada y un reloj lento a un cuarto del rápido. Por ejemplo, con una fuente simulada de 400 MHz usa 50 y 200 MHz. Se comprueban la divisibilidad exacta, los [límites del bus](enlace-emmc.md#tiempo-mínimo-de-los-datos) y los datos de la tarjeta antes del primer intercambio.

La secuencia se basa en la [entrada en HS200](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/core/mmc.c#L1459-L1528), en la [ida y vuelta de HS400](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/core/mmc.c#L1162-L1334) y en los [divisores de MediaTek](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L895-L938). Los eventos del ensayo representan estados lógicos. El modelo separa el ajuste del host de la confirmación de la tarjeta y añade verificaciones de datos.

| Etapa | Comprobaciones |
| --- | --- |
| HS recibido | Respuesta de transferencia lista, EXT_CSD y una página de referencia de 4096 bytes en RAM. Si parte de DDR, pasa a SDR de ocho líneas a baja frecuencia. |
| HS200 | Confirma HS_TIMING y el host a frecuencia baja, sube el reloj simulado, ejecuta 392 pruebas del patrón de CMD21 y vuelve a contrastar EXT_CSD. |
| HS400 | Vuelve a HS, selecciona ocho líneas DDR y coordina el cambio de modo. Comprueba 104 respuestas simuladas para ajustar el estrobo, verifica el estado, EXT_CSD y la página. |
| Regreso | Baja el reloj en HS400, vuelve a HS con ocho líneas DDR y, si procede, a SDR. Comprueba EXT_CSD, la página y el estado final. |

Cada recorrido nominal tiene 31 intercambios más 392 pruebas de HS200 y 104 de estrobo. Cada cambio del campo de tarjeta tiene un plazo simulado de [10 ms por unidad de GENERIC_CMD6_TIME](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/core/mmc.c#L589-L595). Para el laboratorio se exige un valor distinto de cero. El bit de reposo, el modo y la frecuencia del host se verifican en cada intercambio. El modelo exige una respuesta estricta de tarjeta lista en transferencia. La lectura de EXT_CSD excluye únicamente el byte BUS_WIDTH de solo escritura. El modelo controla el ancho por separado.

Una respuesta perdida, un plazo vencido, un estado inesperado o una longitud incorrecta detienen la secuencia. El modelo nunca intenta invertir a ciegas un cambio incierto. Cuando la única diferencia está en la página de HS400 y el intercambio terminó con el host en reposo, se conserva el error y se comprueba el regreso. Solo se marca restaurado si terminan todas las verificaciones. En cualquier fallo se descartan los resultados de ajuste, incluso si el regreso fue correcto. Este indicador corresponde al modelo de enlace. La restauración de `boot.img` después de una prueba física es un procedimiento independiente.

## Resultados en la PC

El [informe](results/qemu-link-sim.json) contiene **33 113 casos por compilación**. Se ejecutaron los objetos de DEBUG y RELEASE bajo `qemu-aarch64` y se compararon con una [secuencia independiente de Python](../tests/check_link_sequence.py). Los 48 recorridos nominales cubren dos modos de entrada, ocho frecuencias de origen y tres plazos. Otros 16 casos permiten variar u omitir el byte BUS_WIDTH al leer EXT_CSD. Los 33 049 rechazos previstos incluyen los siguientes controles.

* Se inyectó un tiempo agotado y una advertencia en cada una de las 527 posiciones de ambas secuencias. Se comprobó la última operación ejecutada en cada fallo.
* Se alteró cada byte de las tres páginas y de las cuatro lecturas completas de EXT_CSD. También se dejaron bytes sin actualizar a ambos lados de los límites de 64 bytes.
* En 8450 recorridos la página de HS400 falló y el regreso se pudo comprobar. En 19 pruebas adicionales se perdió una respuesta durante ese regreso. Ninguna de las 19 marcó el enlace como restaurado.

Los 72 arranques independientes no tuvieron discos. Se usaron EL1 y EL2, dos árboles de placa, tres distribuciones de RAM y ambas compilaciones. En 24 arranques se repitieron dos veces las tres pruebas de ajuste y enlace. Otros 24 intercalaron `-linksim` con la [prueba de escritura de 99 MiB en RAM](consola.md#verificar-las-escrituras-cortas-en-ram) y su fallo deliberado en la petición 1200. Los 24 controles de argumentos inválidos sirvieron para cotejar los mapas de memoria. El CRC de la ventana privada siguió siendo `7DC8F87F`.

## Repetición

Usar el FD en su directorio de compilación, con sus archivos objeto y bibliotecas. Repetir con DEBUG y RELEASE. Para usar el árbol sintético, omitir `"$STOCK/board.dtb"`.

```sh
python3 tests/check_link_sequence.py "$FD" --edk2 "$EDK2"
python3 tests/check_strobe.py "$FD" "$STOCK/board.dtb" --edk2 "$EDK2" --a05-emulator "$EMU"
for forma in mblocks ranks contiguous; do
  python3 tests/check_ram_write.py "$FD" "$STOCK/board.dtb" --a05-emulator "$EMU" \
    --ram-shape "$forma" --with-link
done
python3 -m unittest discover -s tests -p 'test_link_sequence.py'
```

P14 validó la GPT primaria y midió las lecturas con el enlace heredado. Antes de un cambio de velocidad en hardware quedan por comprobar la frecuencia efectiva, la señalización, la recuperación del controlador y el ajuste de las fases. El ensayo de la Shell no activa HS400 en el teléfono.
