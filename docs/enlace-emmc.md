# Qué modo de eMMC necesita el A05

Las cuatro metas secuenciales de [One UI](almacenamiento.md#referencia-para-la-prueba-corta-de-edk-ii) requieren **HS400** entre los modos de 1,8 V declarados por la placa, si cada llamada de EDK II transfiere todos sus datos por el bus y termina antes de iniciar la siguiente. Los objetivos aleatorios de 4 KiB caben en el ancho de banda de DDR52. El tiempo interno de la tarjeta y el controlador también cuentan. [Cálculos reproducibles](results/a05-emmc-link.json).

## Qué se observó

En [la captura de la marca 8](hardware-emmc.md#capacidad-y-primera-lectura) se ven `HS` y `CFG 02200199`. La salida de reloj estaba detenida al tomar la primera muestra. El campo `MODE 1` es el bit 0, que selecciona SD/MMC. Para interpretar los demás campos, [el verificador](../tools/check_emmc_link.py) resuelve la entrada `mediatek,mt6768-mmc` de la tabla de dispositivos de `mtk-mmc-mod.ko` de Samsung hasta `mt6768_compat`. El primer byte vale 12, coherente con el ancho del divisor en la [estructura del controlador de Linux](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L391-L404).

Con la [distribución de 12 bits](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L104-L114), `CKDIV` vale 1 y `CKMOD` vale 2. El [modo 2 del controlador](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L895-L947) junto con `HS_TIMING=1` de la tarjeta concuerda con DDR52. Esta inferencia deja sin determinar los Hz efectivos. El árbol de la placa, interpretado según [las propiedades MMC de Linux](https://github.com/torvalds/linux/blob/v6.6/Documentation/devicetree/bindings/mmc/mmc-controller.yaml#L176-L212), declara 8 líneas, un máximo de 200 MHz y compatibilidad con DDR, HS200 y HS400 a 1,8 V. Estos datos describen al host. El byte `DEVICE_TYPE` de la eMMC física sigue pendiente de lectura en pantalla.

## Tiempo mínimo de los datos

Con ocho líneas viaja un byte por flanco. Los techos ideales son 104 MB/s para DDR52, 200 MB/s para HS200 y 400 MB/s para HS400. El mínimo de la segunda columna es el mayor entre el caudal de referencia y los bytes por solicitud divididos por la latencia p50, redondeado hacia arriba a la milésima. Una llamada tampoco puede durar menos que la transferencia de sus datos en el p95. El margen es el tiempo que queda en cada percentil tras restar la transferencia ideal a 400 MB/s. Incluye todos los costes restantes, desde el comando y el CRC hasta las esperas del medio y el trabajo de la CPU.

| Operación | Mínimo en MB/s | Datos a 400 MB/s en µs | Margen p50 en µs | Margen p95 en µs |
| --- | ---: | ---: | ---: | ---: |
| Lectura 1 MiB | 291,614 | 2621,440 | 974,329 | 1229,637 |
| Lectura 128 KiB | 218,903 | 327,680 | 271,090 | 326,858 |
| Lectura 4 KiB | 23,386 | 10,240 | 164,914 | 221,760 |
| Escritura 1 MiB | 224,913 | 2621,440 | 2040,714 | 3393,637 |
| Escritura 128 KiB | 212,329 | 327,680 | 289,627 | 362,243 |
| Escritura 4 KiB | 35,882 | 10,240 | 103,914 | 129,991 |

El caso de escritura de 128 KiB ilustra por qué se comprueban los tres indicadores. Los 180,378 MB/s caben en HS200. Los 655,360 µs que tomarían solo los datos en ese modo exceden la mediana objetivo de 617,307 µs. El coste de `fdatasync` se mide aparte en One UI. Este cálculo no acredita persistencia, mediciones de EDK II ni autorización para escribir en la tarjeta.

## Reproducción sin teléfono

Con Python 3.10 o posterior, la primera orden recalcula las seis filas a partir de las mediciones publicadas y de la ficha guardada de la placa. La segunda también verifica la placa con `fdtget`, `pyelftools` y los archivos de fábrica locales. La huella del módulo se comprueba contra [las fuentes fijadas](../sources.lock.json).

```bash
python3 tools/check_emmc_link.py
python3 tools/check_emmc_link.py --dtb "$STOCK/board.dtb" --modules "$RAMDISK/lib/modules"
```

La [marca 9](gpt.md) conserva el modo de LK para aislar la validación de GPT y la lectura por DMA. Antes de evaluar una transición hay que cotejar los bits de [HS200 y HS400 a 1,8 V](https://github.com/torvalds/linux/blob/v6.6/include/linux/mmc/mmc.h#L335-L348) de esa tarjeta y el estado eléctrico del host. La [secuencia de Linux](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/core/mmc.c#L1088-L1179) coordina temporización, ancho, estado y reloj de ambos extremos. Ninguna herramienta de esta página cambia la configuración del teléfono.
