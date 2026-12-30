# Perfil de lectura con validación de la GPT

La [prueba física anterior](hardware-emmc.md#capacidad-y-primera-lectura) identificó la eMMC y completó la lectura del sector 1. Su código de parada agrupaba varias comprobaciones. `emmc-gpt` (marca 9) conserva el reloj y los comandos permitidos de la marca 8 y distingue los campos de la [cabecera primaria de la GPT](https://uefi.org/specs/UEFI/2.11/05_GUID_Partition_Table_Format.html). No intenta reparar la tabla ni accede a la copia secundaria.

## Qué valida

* [Gpt.c](../A05Pkg/Drivers/A05Dxe/Gpt.c) acepta la revisión 1.0 y calcula el CRC de la cabecera sobre la longitud indicada, entre 92 y 512 bytes. Las extensiones deben estar en cero. Una firma desconocida detiene la prueba sin mostrar bytes del sector.
* La [PIT de fábrica](paquetes.md#contrastar-el-destino-de-boot) reserva los LBA 0 a 33 para `pgpt`. La tabla PIT empieza en 34 y la primera partición numerada empieza en 8192. Solo se aceptan 50 a 128 entradas de 128 o 256 bytes si el arreglo entero cabe entre el sector 2 y el 33. Se limita la cantidad y el tamaño antes de multiplicarlos. El CRC cubre las entradas sin redondeo de sector. Las extensiones de las entradas de 256 bytes deben ser cero.
* La cabecera alternativa debe apuntar al último sector declarado por EXT_CSD. Se exige espacio para el arreglo de respaldo y se comprueba que cada partición esté dentro del intervalo utilizable. Se comprueban las posiciones y nombres de `boot`, `super` y `userdata`, la longitud de las dos primeras y los solapamientos entre todas las entradas activas.
* [La prueba de lectura](emmc.md#límites-de-acceso) exige después ambas copias de la geometría LP. Solo se admiten lecturas de la ventana prevista dentro de `super` tras esas comprobaciones. El controlador no expone escrituras de sectores.

## Cómo interpretar la pantalla

En la cabecera, `T` es el valor hexadecimal de DEVICE_TYPE, byte 196 de EXT_CSD. Los [bits de capacidad de Linux](https://github.com/torvalds/linux/blob/v6.6/include/linux/mmc/mmc.h#L353-L371) distinguen los modos que admite la tarjeta del modo activo, indicado por HS_TIMING. Con ocho líneas a 52 MHz, incluso el doble flanco daría un máximo teórico de 104 MB/s antes de la sobrecarga. Los 289,478 MB/s de lectura secuencial de One UI requieren superar ese modo. La marca 9 no cambia el voltaje, la frecuencia ni el modo de transferencia. [Análisis del registro físico, límites por fila y margen de latencia](enlace-emmc.md).

Si la cabecera pasa y se llega a DMA, `V` marca diferencias admitidas respecto a la marca 8. Se suman 1 si cambia la longitud de cabecera, 2 si cambia el inicio del arreglo y 4 si cambia el tamaño de cada entrada. En la cabecera inicial de PIO todavía no se ha analizado la tabla.

En una parada de cabecera, `F` es la suma hexadecimal de los indicadores siguientes. `I` es el número decimal de la entrada que falló, o cero si el fallo afecta a toda la tabla. `SET` y `BACK` conservan el [significado anterior](emmc.md#leer-una-parada-de-la-marca-8).

| Máscara | Condición de parada |
| --- | --- |
| 0001, 0002, 0004 | Revisión, longitud de cabecera o campo reservado incorrectos |
| 0008, 0010 | Posición primaria o alternativa inesperada |
| 0020, 0040 | Primer o último LBA utilizable fuera del intervalo |
| 0080, 0100, 0200 | Inicio del arreglo, número de entradas o tamaño de la entrada fuera de rango |
| 0400 | Arreglo que excede la reserva de la PIT |
| 0800, 1000 | CRC de cabecera incorrecto o extensión desconocida |
| 2000 | Algún LBA supera los 32 bits que admite este perfil |

Las dos filas inferiores muestran en hexadecimal la revisión, tamaño, LBA primario y alternativo, límites utilizables, inicio del arreglo, cantidad y tamaño de entradas. Si aparece `2000`, solo se ven las palabras bajas. Una parada de CRC del arreglo, extensión, partición de referencia, rango o solapamiento se identifica por su propio mensaje. La ausencia de una bandera CRC no significa que se haya calculado si la longitud de la cabecera está fuera de rango.

## Tres rondas a QD1

Se compara una página leída por DMA con la de PIO antes de cada ronda. [Rounds.c](../A05Pkg/Drivers/A05Dxe/Rounds.c) repite tres veces la [carga corta de One UI](almacenamiento.md#referencia-para-la-prueba-corta-de-edk-ii). Cada ronda suma 400 solicitudes cronometradas y 33 MiB. Las de 1 MiB incluyen ambas mitades de 512 KiB en la misma llamada. Se reinicia la semilla en cada recorrido. Un solo error invalida el resultado completo.

El panel muestra tres medianas por fila, correspondientes al caudal en MB/s decimales y las latencias p50 y p95 en nanosegundos. El caudal se redondea hacia abajo a milésimas de MB/s y la latencia hacia arriba a nanosegundos. La unidad de presentación no aumenta la precisión del contador. Solo aparecen las tres filas al terminar las rondas y confirmar la reposición de los registros. La indicación `X3` describe el protocolo seleccionado, no certifica su finalización.

## Leer una captura

Transcribir las cuatro líneas blancas en `local/pantalla.txt` o usar el JSON que contiene `lines` de [la lectura de la foto](../tools/read_emmc_photo.py). Omitir las franjas y el aviso de Samsung.

* Para una parada de GPT con `F` e `I`, ejecutar `python3 tools/a05_gpt_report.py local/pantalla.txt`. El [lector](../tools/a05_gpt_report.py) contrasta la máscara con la geometría visible. El CRC procede del resultado del firmware, ya que la pantalla omite los bytes de la tabla. Una parada no produce métricas de lectura.
* Para una medición con `X3` y las tres filas completas, ejecutar `python3 tools/compare_emmc_read.py local/pantalla.txt`. El [comparador](../tools/compare_emmc_read.py) convierte las latencias a µs y recalcula las medianas de One UI desde las nueve muestras. Los perfiles [`C33`](verificacion-emmc.md) y [`F33`](muestra-emmc.md) añaden la comprobación por PIO y la referencia de fábrica, respectivamente. Cada fila exige al menos el caudal de referencia y ambos percentiles iguales o menores. Una diferencia de latencia positiva indica mayor espera en EDK II.

Las herramientas solo procesan texto. La comparación numérica no certifica el origen de la captura. Los ensayos en QEMU validan la lectura de los caracteres y el tratamiento de los resultados, sin establecer marcas de rendimiento físico.

## Verificación en la PC

Seguir [las instrucciones de compilación](emmc.md#repetir-en-la-pc) con `--phone --emmc-gpt`. Para RELEASE se obtiene `Build/GalaxyA05-EmmcGpt/RELEASE_GCC/FV/GALAXY_A05_EMMC_GPT.fd`. El lector del TAR requiere `--from-boot-tar --profile emmc-gpt`. Se necesita recompilar el modelo de QEMU de esta revisión.

La [matriz](results/qemu-storage-gpt.json) contiene 165 casos en los dos niveles de excepción y con ambos árboles. En DEBUG, RELEASE y RELEASE extraído del TAR se comprobaron 1980 ejecuciones, con 180 recorridos completos, 1452 paradas previstas y 348 rechazos antes del acceso a registros. [Huellas de código](results/emmc-gpt-code.json).

Los casos `gated-observed` y `gated-observed-alt` usan el valor de MSDC_CFG y el modo HS observados en el A05. Ambos usan datos de prueba. El segundo cambia deliberadamente el LBA alternativo para ensayar una parada. Se desconoce qué campo desató el fallo físico de la marca 8. Las velocidades virtuales no se interpretan como mediciones del teléfono.
