# P18 y la estabilidad de las lecturas del respaldo GPT

[P17](respaldo-gpt.md) leyó correctamente la cabecera de respaldo del SM-A055M. El CRC de los 16 KiB de entradas a los que apunta esa cabecera falló en el primer intento. Una lectura aislada deja abierta la posibilidad de que el controlador entregue datos diferentes de una transferencia a otra.

El perfil `emmc-rescan` compara los 16 KiB completos tres veces. Conserva la comprobación estricta de las dos GPT. Las posiciones de lectura están fijadas en [Reopen.c](../A05Pkg/Drivers/A05Dxe/Reopen.c). [Rescan.c](../A05Pkg/Drivers/A05Dxe/Rescan.c) solo examina bytes en RAM. Ninguna entrada del respaldo se usa para decidir qué sector leer.

## Resultado en el A05 físico

El 1 de enero de 2027 a las 07:02 UTC, el SM-A055M ejecutó una vez el FD RELEASE de P18. La [transcripción de la pantalla](results/a05-rescan-panel.json) y el [registro físico](results/a05-rescan-hardware.json) se publican sin la foto ni los identificadores del dispositivo.

```text
A05P18 STOP R43 F0 BACK1 DATA1 H0B0
C0 M0 S0 X1 P1 D1 K1 I0 J0
Z18 V0 N51 B1 T56 U50 E50 R50 A7 O1 Y00
STABLE CRC
```

**Las tres lecturas de 16 KiB coinciden byte por byte, pero las tres fallan el CRC declarado por la cabecera de respaldo.** Las dos implementaciones de CRC coinciden entre sí. Ninguna de las ocho variantes de tamaño y relleno explica el valor declarado. Las lecturas de ambas cabeceras, de la matriz primaria y de la muestra de 64 KiB fueron estables. El lector alcanzó R43 sin fallos de transferencia y DXE restauró los campos del controlador que había modificado.

La copia de respaldo comienza con los 7040 bytes declarados por la primaria. Coinciden las 50 entradas usadas y sus rangos, incluidos `boot`, `super` y `userdata`. Hay 51 grupos de 128 bytes con algún byte distinto de cero, el último en la posición 56. Por tanto, el único grupo adicional está en los bytes 7040–7167 de la matriz de respaldo, al final del sector 14. Los últimos 18 sectores están a cero.

La comparación de R42 comprueba la primaria contra su lectura anterior. P18 no muestra si el grupo 56 coincide con esos bytes de la primaria cuando el CRC secundario falla. Una [prueba sintética](../tests/test_rescan.py) reproduce las cuatro líneas tanto con ese grupo presente en ambas matrices como con el grupo presente solo en el respaldo. Tampoco se conoce su contenido. No se puede deducir de esta observación que exista otra partición.

La discrepancia de las cabeceras sigue presente. La prueba mantuvo cerrada la entrega del disco y no reparó tablas, ejecutó Windows ni produjo nuevas cifras de rendimiento. Samloader 2.2.0 registró la transferencia completa de los 33554432 bytes del `boot` original, salida 0 y la orden de reinicio a las 07:05 UTC. No se releyó la partición. El regreso a One UI sigue pendiente de confirmación.

Para decodificar el resultado basta con el JSON. La segunda orden permite a quien conserve el original repetir la verificación óptica con Pillow. La cuadrícula se calibró con la foto y la transcripción manual. Se comparan los 40 signos de la fuente DXE en 187 posiciones por signo y 25 desplazamientos posibles, con cinco supuestos de desenfoque. Los 110 caracteres coinciden en los cinco casos. Esta es una comprobación de coherencia de una sola captura.

```sh
python3 tools/check_emmc_rescan.py docs/results/a05-rescan-panel.json
python3 tools/check_emmc_rescan.py docs/results/a05-rescan-panel.json --photo "$PHOTO"
```

## Secuencia de lectura

Tras validar la primaria, las referencias de fábrica y la retirada de DMA, DXE transfiere el control al lector PIO que comparte con el adaptador de laboratorio ARM64. El ensayo mantiene la frecuencia heredada y el área de usuario seleccionada. La prueba termina en DXE sin ejecutar Windows, publicar unidades, modificar la GPT ni medir el rendimiento. El perfil carece de comandos de escritura en la tarjeta. Instalar temporalmente la imagen de diagnóstico y restaurar el arranque original son dos operaciones independientes sobre `boot`.

| Paso | Operación | Condición para avanzar |
| --- | --- | --- |
| R1–R4 | EXT_CSD, cabecera primaria, sus 32 sectores reservados y 64 KiB de `super` | Mismos parámetros, cabecera y entradas declaradas, mismos datos de referencia |
| R5 | LBA 122142719 | CRC de cabecera, límites y perfil admitido |
| R6 y R7 | Dos CMD18 de 32 sectores desde 122142687 | Dos transferencias completas a regiones distintas |
| R8–R39 | 32 CMD17 de 122142718 a 122142687 | Un sector por orden en sentido inverso. Se recompone la tercera imagen en orden de LBA |
| R40 | Último sector | Los 512 bytes coinciden con R5 |
| R41 y R42 | Cabecera primaria y 32 sectores desde LBA 2 | Coinciden incluso los bytes fuera de las entradas declaradas con la lectura de R3 |
| R43 | 64 KiB de `super` en LBA 7563264 | Coincidencia exacta con la referencia, host y registros estables |

La geometría admitida en esta prueba es de 122142720 sectores de 512 bytes, área útil 34–122142686, entradas de 128 bytes, cabecera primaria de 512 bytes con 55 o 128 entradas y secundaria de 92 con 128. Una geometría diferente provoca la parada antes de R6. Nunca se reintenta una operación con error del controlador. Un desacuerdo del CRC de GPT tras una transferencia completa sí permite terminar la comparación diagnóstica. Se usan 3 × 16 KiB del área de trabajo ya asignada y 16 KiB temporales. Cada repetición empieza con los bytes esperados invertidos. Se comprueba el CRC de la primaria declarada y de las tres imágenes completas con BaseLib y con una segunda implementación bit a bit.

## Cómo interpretar las cuatro líneas

- R es el último paso iniciado. F indica un fallo del lector. BACK informa sobre la restauración del controlador de la eMMC por DXE. La restauración de la imagen `boot` se verifica por separado. DATA indica si coincidió la muestra de R4. H conserva la [máscara de P17](respaldo-gpt.md#cómo-leer-la-pantalla). H0B0 identifica diferencias de GUID de disco, cantidad de entradas y CRC declarado.
- C suma 1, 2 y 4 cuando los CRC de R6, R7 y la imagen de CMD17 respectivamente coinciden con el valor de la cabecera secundaria. K1 indica que ambos algoritmos coincidieron. M y S cuentan los sectores diferentes frente a R6 en R7 y CMD17. I y J son las primeras posiciones distintas, de 1 a 32 en orden de LBA. El cero indica ausencia de cambios solo con K1. X, P y D indican la repetición satisfactoria de cabecera secundaria, primaria completa y muestra final.
- Z y V cuentan sectores a cero y a FF en R6. N cuenta grupos de 128 bytes con algún byte distinto de cero. B y T indican el primero y el último. U cuenta entradas usadas de la primaria. E y R cuentan coincidencias de la entrada completa y del par inicio/fin en la misma posición. A suma 1, 2 y 4 si coinciden los rangos de `boot`, `super` y `userdata`. O localiza una copia exacta de los bytes declarados por la primaria dentro de R6, con 1 para el primer sector y 0 si no aparece. Con K0 los recuentos pendientes no aportan evidencia.
- Y compara el CRC declarado con ocho hipótesis. En hexadecimal, 01/02/04 prueban los primeros 50 grupos, 55 grupos o 14 sectores de R6. 08/10 prueban las primeras 55 entradas de la primaria completadas con 00 o FF hasta 16 KiB. 20 prueba los 32 sectores primarios completos. 40/80 prueban 16 KiB de 00 o FF. Estas coincidencias orientan el diagnóstico. Ninguna sustituye a la comprobación exacta del respaldo.
- `READ VARIES` indica que los bytes cambiaron. `STABLE CRC` indica tres imágenes idénticas cuyo CRC falla. Incluso entonces, un error sistemático del lector sigue siendo posible. `GPT DIFF` indica tres CRC correctos y desacuerdo con la primaria. Solo `OK` y `READ ONLY` confirman todas las verificaciones de este perfil. No autorizan escrituras ni un arranque de Windows en hardware.

[QX1](comparacion-dma-pio.md) añade dos pasadas por DMA en un perfil exclusivo del emulador para distinguir desacuerdos de transporte. La imagen P18 para el teléfono mantiene las tres lecturas PIO de este documento.

## Comprobación en QEMU

El [informe simulado](results/qemu-storage-rescan.json) contiene 1392 ejecuciones, 12 trazas adicionales de caché y 26 ensayos con las 50 posiciones numeradas del PIT de fábrica e identificadores sintéticos. La matriz usa 116 casos, EL1 y EL2, dos árboles y tres formatos de entrada. Incluye modificaciones de un único sector, fallos de transferencia al principio, en medio y al final del recorrido inverso, relleno, desplazamiento y errores en las últimas cuatro comprobaciones. El [informe de código](results/emmc-rescan-code.json) permite verificar las secciones ejecutables. Las imágenes y los datos de fábrica permanecen locales.

En una segunda compilación RELEASE desde una copia limpia del código, las siete secciones ejecutables coincidieron. La ruta de depuración y el valor inicial de protección de pila de los módulos DXE pueden cambiar entre compilaciones, por lo que el SHA-256 del FD identifica un artefacto concreto. El par diagnóstico y restauración se comprueba contra el FD exacto de cada ensayo.

```sh
python3 tests/test_rescan.py
python3 tools/check_emmc_rescan.py panel.json
```

El archivo de entrada del decodificador contiene un objeto JSON con la clave `lines` y las cuatro líneas completas. Para repetir las ejecuciones se necesita el [entorno EDK II](../README.md), el [modelo MSDC](emmc.md#repetir-en-la-pc) y el [complemento de caché](verificacion-emmc.md#ver-qué-líneas-de-caché-recorre-el-binario) actualizados. Las imágenes de fábrica se proporcionan localmente.

```bash
set -eu
ws=$(mktemp -d)
python3 tools/build_sec_qemu.py --phone --emmc-rescan --edk2 "$EDK2" --workspace "$ws" --release --jobs 6
python3 tools/build_sec_qemu.py --phone --emmc-rescan --edk2 "$EDK2" --workspace "$ws" --jobs 6
base="$ws/Build/GalaxyA05-EmmcRescan"
rel="$base/RELEASE_GCC/FV/GALAXY_A05_EMMC_RESCAN.fd"
dbg="$base/DEBUG_GCC/FV/GALAXY_A05_EMMC_RESCAN.fd"
python3 tools/check_dxe_code.py "$rel" --profile emmc-rescan --reference docs/results/emmc-rescan-code.json
TAR="$ws/p18.tar"
ROLLBACK="$ws/stock.tar"
python3 tools/package_boot_v4.py --stock-boot "$BOOT" --firmware "$rel" --profile emmc-rescan --output "$ws/boot.img"
python3 tools/package_boot_tar.py --boot "$ws/boot.img" --profile emmc-rescan --output "$TAR"
python3 tools/package_boot_tar.py --boot "$BOOT" --output "$ROLLBACK"
python3 tools/check_boot_pair.py --stock-boot "$BOOT" --firmware "$rel" --profile emmc-rescan \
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
    args+=(--a05-emulator "$emu" --profile emmc-rescan --super-image "$SUPER_IMAGE")
    python3 tests/check_phone_storage.py "${args[@]}" --report "$log/matrix-$input-$tree.json"
    python3 tests/check_phone_storage.py "${args[@]}" --case ok --guest-counter-hz 13000000 \
      --cache-plugin "$plugin" --report "$log/cache-$input-$tree.json"
  done
done
python3 tests/check_phone_storage.py "$TAR" "$STOCK/board.dtb" --from-boot-tar \
  --a05-emulator "$emu" --profile emmc-rescan --super-image "$SUPER_IMAGE" \
  --tail-pit "$PIT" --report "$log/dense.json"
python3 tests/summarize_rescan.py --release "$rel" --debug "$dbg" --stock-boot "$BOOT" \
  --diagnostic "$TAR" --restore "$ROLLBACK" --dense "$log/dense.json" --matrix "$log"/matrix-*.json --cache "$log"/cache-*.json
```
