# P16 y la segunda lectura de la eMMC en el A05

El 1 de enero de 2027 UTC, P16 reanudó la lectura de la eMMC del **SM-A055M** con un segundo lector después de retirar DMA. La comparación de cabeceras GPT detuvo el ensayo. El perfil `emmc-reopen` comprueba la transición dentro de DXE. El miniport de Windows para QEMU compila el [mismo bucle PIO](../A05Pkg/Include/Library/A05PioRead.h), con un adaptador distinto.

## Resultado físico

La [transcripción](results/a05-reopen-panel.json) conserva las cuatro líneas del panel. El [registro de la prueba](results/a05-reopen-hardware.json) separa las observaciones directas de lo deducido del flujo del programa.

```text
A05P16 STOP R4 F0 BACK1 EL1 N55 Z92
S09020000 E00000000 I00000010 T00000000
P403C0007 FFFA4340 3489180D B1 M4096 W448 A4E000000
TAIL GEOMETRY
```

| Paso del segundo lector | Evidencia |
| --- | --- |
| R1 | CMD8 confirmó la capacidad de 122 142 720 sectores y los campos seleccionados de EXT_CSD. |
| R2 | CMD17 releyó el LBA 1. Coincidieron los 512 bytes de la cabecera primaria. |
| R3 | CMD18 leyó 32 sectores desde el LBA 2. Coincidieron los 7040 bytes declarados, 55 posiciones de 128 bytes. |
| R4 | CMD17 leyó el último sector, LBA 122 142 719. La cabecera secundaria de 92 bytes superó la verificación CRC32. Falló una comprobación de geometría o identidad. |
| R5 y R6 | Quedaron pendientes la matriz secundaria de entradas y el cotejo final de 64 KiB del sistema. |

`F0` significa que el lector PIO terminó la transferencia sin señalar error. `BACK1` indica que el registro de configuración y el contador de bloques volvieron a sus valores de entrada. La restauración del arranque de Android se hizo por separado.

El tamaño distinto de las dos cabeceras es admisible en esta prueba. El [control de geometría](../A05Pkg/Drivers/A05Dxe/Reopen.c) comprueba los LBA propios y alternos, los límites utilizables, la coincidencia del GUID de disco, el número y tamaño de las entradas y el CRC declarado de la matriz. P16 reúne esas comprobaciones en un solo mensaje. El resultado por sí solo no identifica el campo diferente ni demuestra corrupción. El diseño se apoya en la [descripción de ambas GPT en UEFI 2.11](https://uefi.org/specs/UEFI/2.11/05_GUID_Partition_Table_Format.html).

El lector original ya había validado la GPT primaria, las particiones de referencia y la geometría de `super`. Comparó la muestra PIO de 17 MiB contra la referencia de fábrica y cotejó 33 MiB por DMA. El segundo lector exige un host inactivo, la cola desactivada y un FIFO vacío. Solo permite CMD8, CMD17 y CMD18 con AutoCMD23. La dirección del respaldo se limita a los 33 sectores finales. El diagnóstico omite las rondas de velocidad. [P15](hardware-emmc.md#p15-en-el-teléfono) sigue siendo la referencia física de rendimiento.

### Registros y RAM

El panel muestra `SDC_CFG=09020000`, `MSDC_INTEN=00000000`, `MSDC_IOCON=00000010` y el último evento leído, cero. Los tres campos PATCH son `403C0007`, `FFFA4340` y `3489180D`. El diagnóstico solo lee esos registros de ajuste en la página de MSDC0. Los desplazamientos se pueden contrastar con el [controlador MediaTek de Linux](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L47-L71).

El procesador entró en EL1. El árbol entregado por el cargador declaró un banco de 4096 MiB. SEC descontó las exclusiones conocidas y el área de DXE. Halló **448 MiB consecutivos** en `[0x4e000000, 0x6a000000)` y conservó 64 MiB para DXE. La comprobación consiste en aritmética sobre intervalos. No asigna, prueba ni publica esas páginas como RAM libre para Windows. Que el WIM de WinPE quepa por tamaño deja pendientes la descompresión, las reservas del sistema y las tablas ACPI.

### Cierre de la prueba

Con autorización del propietario, Samloader 2.2.0 por VCOM envió solo `boot.img` en cada operación. El paquete experimental contenía 110 592 bytes de imagen y el original, 33 554 432. Las dos operaciones escribieron `boot`. El diagnóstico de la eMMC no emitió comandos de escritura de datos. No se solicitó ninguna operación sobre `userdata`, cambio de particiones ni reparación de la GPT.

Se cotejaron el modelo y la identidad de la conexión antes de los envíos. Tras restaurar la imagen original, ADB confirmó el arranque completo de One UI, `A055MUBUGDZB2` en sistema e imagen de arranque y la configuración de usuario completada. La partición instalada no se releyó byte a byte. El teléfono no ejecutó Windows.

## Repetir la verificación sin teléfono

```sh
python3 tests/test_reopen.py
python3 tools/check_emmc_reopen.py docs/results/a05-reopen-panel.json
```

La transcripción se cotejó localmente con la fotografía mediante `--photo` y Pillow. El [comprobador](../tools/confirm_panel_samples.py) usa la cuadrícula calibrada para esa toma, compara el brillo de cada celda con los 40 caracteres de la fuente y exige el mismo ganador a tres umbrales. Acepta pequeños desvíos de intensidad por el brillo del panel. En el umbral central, 20 de 4830 celdas difirieron de la máscara ideal. Los 138 caracteres conservaron su clasificación. La cuadrícula se ajustó a la transcripción, por lo que se trata de una comprobación de consistencia. La foto original permanece privada.

### Laboratorio QEMU

Las [996 ejecuciones](results/qemu-storage-reopen.json) corresponden a seis combinaciones de imagen y árbol, 83 casos y dos niveles de excepción. Hubo 84 lecturas completas, 540 detenciones previstas y 372 rechazos antes de acceder al host. La tarjeta es sintética. En la ruta nominal hubo 417 transferencias DMA y seis órdenes del segundo lector. La matriz incluye una cabecera secundaria de 92 bytes, una GPT de 50 posiciones y cambios simulados de contenido, registros y reservas. Seis archivos adicionales comprueban doce trazas de caché con 2922 intervalos y barreras por ejecución.

Se requieren Bash, el entorno [EDK II](../README.md), el [modelo MSDC](emmc.md#repetir-en-la-pc) y el [complemento de caché](verificacion-emmc.md#ver-qué-líneas-de-caché-recorre-el-binario). Las variables coinciden con [P15](reloj-emmc.md). Los archivos de fábrica se aportan localmente.

```bash
set -eu
ws=$(mktemp -d)
python3 tools/build_sec_qemu.py --phone --emmc-reopen --edk2 "$EDK2" --workspace "$ws" --release --jobs 6
python3 tools/build_sec_qemu.py --phone --emmc-reopen --edk2 "$EDK2" --workspace "$ws" --jobs 6
base="$ws/Build/GalaxyA05-EmmcReopen"
rel="$base/RELEASE_GCC/FV/GALAXY_A05_EMMC_REOPEN.fd"
dbg="$base/DEBUG_GCC/FV/GALAXY_A05_EMMC_REOPEN.fd"
python3 tools/check_dxe_code.py "$rel" --profile emmc-reopen --reference docs/results/emmc-reopen-code.json
TAR="$ws/p16.tar"
ROLLBACK="$ws/stock.tar"
python3 tools/package_boot_v4.py --stock-boot "$BOOT" --firmware "$rel" --profile emmc-reopen --output "$ws/boot.img"
python3 tools/package_boot_tar.py --boot "$ws/boot.img" --profile emmc-reopen --output "$TAR"
python3 tools/package_boot_tar.py --boot "$BOOT" --output "$ROLLBACK"
python3 tools/check_boot_pair.py --stock-boot "$BOOT" --firmware "$rel" --profile emmc-reopen \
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
    args+=(--a05-emulator "$emu" --profile emmc-reopen --super-image "$SUPER_IMAGE")
    python3 tests/check_phone_storage.py "${args[@]}" --report "$log/matrix-$input-$tree.json"
    python3 tests/check_phone_storage.py "${args[@]}" --case ok --guest-counter-hz 13000000 \
      --cache-plugin "$plugin" --report "$log/cache-$input-$tree.json"
  done
done
python3 tests/summarize_reopen.py --release "$rel" --debug "$dbg" --stock-boot "$BOOT" \
  --diagnostic "$TAR" --restore "$ROLLBACK" --matrix "$log"/matrix-*.json --cache "$log"/cache-*.json
```
