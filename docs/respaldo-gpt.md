# P17 y las dos copias de la GPT del A05

El perfil de diagnóstico `emmc-tail` de EDK II para el SM-A055M separa las comprobaciones que [P16](reapertura-emmc.md) agrupaba en `TAIL GEOMETRY`. Su objetivo es saber si la diferencia afecta a las posiciones, el contenido de las entradas o la identidad de las tablas. Un error de transporte y un desacuerdo entre lecturas válidas requieren diagnósticos distintos.

## Resultado físico del 1 de enero de 2027 UTC

En el [SM-A055M con A055MUBUGDZB2](results/a05-tail-hardware.json), P17 se detuvo en R6 al calcular el CRC de las entradas del respaldo. La [transcripción](results/a05-tail-panel.json) se contrastó con 5390 puntos de la foto a tres umbrales de brillo. Los 154 caracteres coincidieron en los tres controles.

```text
A05P17 STOP R6 F0 BACK1 DATA1 H0B0 E00
P Z512 N55 S128 A2 F34 L122142686 U50
B Z92 N128 S128 A122142687 F34 L122142686 U0
C0 X0 I0 D0 G0 A0 Q0 TAIL ARRAY CRC
```

| Campo | Primaria | Respaldo |
| --- | ---: | ---: |
| Longitud de cabecera con CRC válido | 512 B | 92 B |
| Sectores utilizables | 34 a 122 142 686 | 34 a 122 142 686 |
| Primer LBA de entradas | 2 | 122 142 687 |
| Posiciones declaradas | 55 | 128 |
| Longitud cubierta por el CRC de entradas | 7040 B | 16 384 B |
| Resultado del CRC de entradas | Coincide | Difiere |
| Posiciones en uso verificadas | 50 | Sin determinar |

`H0B0` agrupa diferencias en el identificador del disco, la cantidad de posiciones y el CRC de entradas declarado. Cada copia puede tener un CRC distinto por cubrir longitudes distintas. El fallo de R6 es más específico. El CRC calculado sobre los 32 sectores del respaldo difiere del valor que declara **su propia cabecera**. Esta observación procede de una sola lectura.

El lector PIO volvió a verificar la primaria y los 64 KiB de referencia de `super`. `F0` indica que no notificó un fallo de transporte y `BACK1` que se recuperaron los campos del host. En `C0`, los ceros de `U` del respaldo, `E`, `I`, `D`, `G`, `A` y `Q` son iniciales. No se compararon las entradas ni se llegó a R7 o R8. Sigue pendiente distinguir una discrepancia estable de lecturas variables. Se mantiene el rechazo de la tabla secundaria como origen de particiones.

Samloader 2.2.0 VCOM confirmó las dos transferencias a `boot`, 114 688 bytes para P17 y 33 554 432 para restaurar el original. ADB confirmó la misma identidad, el arranque completo y la compilación `A055MUBUGDZB2`. No se releyó la partición tras restaurarla. El diagnóstico no escribió en la eMMC y no midió velocidad.

```sh
python3 tools/check_emmc_tail.py docs/results/a05-tail-panel.json
# La comprobación óptica requiere la foto original en una ruta local.
python3 tools/check_emmc_tail.py docs/results/a05-tail-panel.json --photo "$PHOTO"
```

## Qué comprueba el firmware

[Reopen.c](../A05Pkg/Drivers/A05Dxe/Reopen.c) mantiene el modo y reloj heredados. Primero se comprueban la GPT primaria, las dos geometrías de `super`, el bloque inicial, la referencia de fábrica de 17 MiB por PIO y la muestra de 33 MiB por DMA. Después de 417 transferencias DMA se recupera el búfer y se entrega a otro lector en DXE. Usa el [bucle de lectura PIO](../A05Pkg/Include/Library/A05PioRead.h) que también compila el miniport virtual de Windows.

| Paso | Lectura | Condición para continuar |
| --- | --- | --- |
| R1 | EXT_CSD por CMD8 | Identidad parcial, capacidad y estado previstos |
| R2 | LBA 1 | Los 512 bytes de la cabecera primaria coinciden con la copia guardada |
| R3 | 32 sectores desde LBA 2 | Coinciden todos los bytes de las posiciones declaradas por la primaria |
| R4 | 64 KiB desde LBA 7 563 264 | Coinciden con los datos de referencia tras invertir cada byte del búfer de destino |
| R5 | LBA 122 142 719 | Cabecera secundaria con CRC correcto, campos soportados y tabla completamente dentro de la reserva |
| R6 | Tabla secundaria, entre 13 y 32 sectores | CRC correcto sobre el número de bytes declarado por la secundaria |
| R7 | La misma tabla otra vez | Comparación binaria de los sectores completos, incluido el relleno final |
| R8 | De nuevo el último sector | Coinciden los 512 bytes de la cabecera de respaldo |

[Tail.c](../A05Pkg/Drivers/A05Dxe/Tail.c) valida las direcciones como enteros de 64 bits antes de reducirlas. La tabla debe caber en los LBA 122 142 687 a 122 142 718 inclusive, sin tocar el espacio utilizable de ninguna copia. Se aceptan para este análisis entre 50 y 128 posiciones de 128 bytes. La primaria usa una cabecera de 512 bytes y el respaldo puede usar 92 o 512. Cada CRC se calcula con la longitud de su propia estructura. El diagnóstico se apoya en el [formato GPT de UEFI](https://uefi.org/specs/UEFI/2.11/05_GUID_Partition_Table_Format.html).

La comprobación de cada rango y de los solapamientos se ejecuta también sobre la secundaria. Se compara cada entrada binaria con la del mismo índice. Una posición ausente se coteja contra ceros solo para clasificar la diferencia. Ningún resultado repara, normaliza ni elige una GPT para arrancar. El código evita imprimir nombres, GUID, CRC o sectores. Limpia las copias en RAM. El alcance de acceso corresponde a un diagnóstico de lectura en DXE. La sustitución temporal de la partición `boot` y su posterior restauración son operaciones independientes.

## Cómo leer la pantalla

El lector conserva el valor de `R` del último intento. `F0` indica ausencia de fallo señalado por el transporte PIO. `BACK1` confirma la restauración de los campos del host. `DATA1` confirma que se volvieron a leer y comparar los 64 KiB de R4. Las filas `P` y `B` corresponden a primaria y respaldo. `Z` mide bytes de cabecera, `N` cuenta posiciones, `S` mide bytes por entrada, `A` es el LBA de la matriz, `F` y `L` delimitan la zona utilizable y `U` cuenta posiciones de tipo distinto de cero. Antes de verificar la matriz del respaldo su `U0` se interpreta como desconocido. Los valores no representables se limitan a 999 posiciones, 9999 bytes o 999 999 999 sectores solo para mostrarlos.

| Resultado | Interpretación |
| --- | --- |
| OK | Ocho transferencias, campos comparables y entradas coincidentes, control final y restauración completos |
| PAD | Cambia el número de posiciones. Las adicionales valen cero. Se conserva como discrepancia |
| DIFF | Diferencia estable de otro tipo o defecto en el mapa secundario |
| STOP | Lectura o comprobación incompleta. La cuarta línea dice dónde se detuvo |

Las máscaras `H` y `E` están en hexadecimal y pueden combinar varios bits.

| H | Campo de la cabecera | E | Campo de la entrada |
| --- | --- | --- | --- |
| 001 | LBA propio | 01 | Presencia |
| 002 | LBA alterno | 02 | Tipo |
| 004 | Primer sector utilizable | 04 | Identificador de la partición |
| 008 | Último sector utilizable | 08 | Sector inicial |
| 010 | Identificador del disco | 10 | Sector final |
| 020 | Número de posiciones | 20 | Atributos |
| 040 | Tamaño de la entrada | 40 | Nombre |
| 080 | CRC declarado de la matriz | 80 | Posición sin pareja con datos distintos de cero |
| 100 | Cantidad fuera del perfil | | |
| 200 | Límites utilizables fuera del perfil | | |
| 400 | Posición de la matriz fuera de la reserva | | |

La combinación `H & 0x743` distinta de cero impide R6. Una diferencia en el CRC declarado entre copias es compatible con dos matrices verificadas de longitudes distintas. `C1` confirma el CRC de la secundaria y `X1` indica que la segunda lectura de tabla y cabecera fue idéntica. `I` es la primera posición distinta, `D` el número de posiciones distintas y `G` la primera diferencia de presencia o límites. Los índices empiezan en 1 y cero indica ausencia de diferencias registradas. `A` en la última línea acumula 1 para `boot`, 2 para `super` y 4 para `userdata`. `Q` acumula 1 por un rango inválido y 2 por solapamiento. Se interpretan los resultados de las entradas únicamente con `C1`.

## Pruebas reproducibles en QEMU

El [registro](results/qemu-storage-tail.json) resume 114 casos por nivel de excepción. Se usan EL1 y EL2, dos árboles de dispositivo y tres entradas de firmware. De 1368 ejecuciones, 96 completaron la comparación, 900 se detuvieron en el punto previsto y 372 rechazaron el árbol antes del acceso al host. Los resultados de cada caso deben coincidir en los seis pares de imagen y árbol. Otras 12 ejecuciones comprueban las operaciones de caché y sus barreras.

El control adicional con la disposición del PIT de fábrica reconstruye las 50 posiciones numeradas con identificadores sintéticos y un final supuesto para `userdata`. Repite ocho casos en ambos niveles usando el paquete de diagnóstico y el árbol de fábrica. Se distingue del conjunto principal de tres particiones de referencia. Ninguna de estas simulaciones mide el caudal del dispositivo.

```sh
python3 tests/test_tail.py
python3 tools/check_emmc_tail.py panel.json
```

El archivo de entrada del decodificador contiene un objeto JSON con la clave `lines` y las cuatro líneas completas. Para repetir las ejecuciones se necesita el [entorno EDK II](../README.md), el [modelo MSDC](emmc.md#repetir-en-la-pc) y el [complemento de caché](verificacion-emmc.md#ver-qué-líneas-de-caché-recorre-el-binario) actualizados. Las imágenes de fábrica se proporcionan localmente.

```bash
set -eu
ws=$(mktemp -d)
python3 tools/build_sec_qemu.py --phone --emmc-tail --edk2 "$EDK2" --workspace "$ws" --release --jobs 6
python3 tools/build_sec_qemu.py --phone --emmc-tail --edk2 "$EDK2" --workspace "$ws" --jobs 6
base="$ws/Build/GalaxyA05-EmmcTail"
rel="$base/RELEASE_GCC/FV/GALAXY_A05_EMMC_TAIL.fd"
dbg="$base/DEBUG_GCC/FV/GALAXY_A05_EMMC_TAIL.fd"
python3 tools/check_dxe_code.py "$rel" --profile emmc-tail --reference docs/results/emmc-tail-code.json
TAR="$ws/p17.tar"
ROLLBACK="$ws/stock.tar"
python3 tools/package_boot_v4.py --stock-boot "$BOOT" --firmware "$rel" --profile emmc-tail --output "$ws/boot.img"
python3 tools/package_boot_tar.py --boot "$ws/boot.img" --profile emmc-tail --output "$TAR"
python3 tools/package_boot_tar.py --boot "$BOOT" --output "$ROLLBACK"
python3 tools/check_boot_pair.py --stock-boot "$BOOT" --firmware "$rel" --profile emmc-tail \
  --diagnostic "$TAR" --restore "$ROLLBACK" --pit "$PIT"
```

La segunda fase verifica la matriz, las trazas y las identidades de los paquetes de arranque.

```bash
log=$(mktemp -d)
for input in rel dbg TAR; do
  for tree in synthetic factory; do
    args=("${!input}")
    if [[ $tree == factory ]]; then args+=("$STOCK/board.dtb"); fi
    if [[ $input == TAR ]]; then args+=(--from-boot-tar); fi
    args+=(--a05-emulator "$emu" --profile emmc-tail --super-image "$SUPER_IMAGE")
    python3 tests/check_phone_storage.py "${args[@]}" --report "$log/matrix-$input-$tree.json"
    python3 tests/check_phone_storage.py "${args[@]}" --case ok --guest-counter-hz 13000000 \
      --cache-plugin "$plugin" --report "$log/cache-$input-$tree.json"
  done
done
python3 tests/check_phone_storage.py "$TAR" "$STOCK/board.dtb" --from-boot-tar \
  --a05-emulator "$emu" --profile emmc-tail --super-image "$SUPER_IMAGE" \
  --tail-pit "$PIT" --report "$log/dense.json"
python3 tests/summarize_tail.py --release "$rel" --debug "$dbg" --stock-boot "$BOOT" \
  --diagnostic "$TAR" --restore "$ROLLBACK" --dense "$log/dense.json" --matrix "$log"/matrix-*.json --cache "$log"/cache-*.json
```
