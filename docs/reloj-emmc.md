# P15 y el reloj de la eMMC del Galaxy A05

**P14 completó la [lectura física](hardware-emmc.md#p14-en-el-teléfono) con una mediana de 84,108 MB/s en bloques de 1 MiB.** El registro del host y EXT_CSD concuerdan con DDR52. Los 13 MHz del campo `F` son del contador que mide los intervalos. Para averiguar qué frecuencia puede recibir el controlador, P15 recoge dos campos adicionales del circuito de reloj.

En el [teléfono](hardware-emmc.md#p15-en-el-teléfono) P15 repitió los 84,108 MB/s en bloques de 1 MiB. El perfil `emmc-pll` conserva el enlace heredado y la misma prueba de lectura que [P14](observacion-emmc.md). El diagnóstico lee los registros sin reprogramar el PLL, cambiar de modo ni medir escrituras. La configuración temporal de arranque se mantiene separada del acceso de solo lectura a la eMMC durante el diagnóstico.

## Resultado físico de P15

El [panel de P15](results/a05-pll-panel.json) mostró `K020EC4EC D2 Z512`. La palabra de control vale `0xEC4EC` (967 916). Ambos campos del divisor valen 2. Con 26 MHz de referencia, 14 bits fraccionarios y un divisor de 4, la frecuencia nominal calculada es 383 999 877,93 Hz. Ambos campos predicen el mismo resultado, por lo que la foto no permite distinguir cuál gobierna el hardware.

El [cálculo con las nueve métricas de P15](results/a05-pll-analysis.json) requiere al menos 42 174 546 Hz en la tarjeta bajo la hipótesis DDR de ocho líneas. De los dos cocientes estudiados, dividir por 8 da unos 48 MHz y dividir por 12 daría unos 32 MHz, por debajo de esa cota. La hipótesis HS400 con divisor 2 daría unos 192 MHz. **Solo se midió el rendimiento en el enlace heredado.** Quedan por comprobar la frecuencia efectiva, la tensión y el margen de calibración antes de probar un cambio de modo físico.

El [ensayo del simulador con la palabra observada](../tests/check_p15_link.py) enlaza los objetos AArch64 de la Shell y compara cada respuesta con un modelo independiente. Se verificaron [542 casos por compilación](results/qemu-p15-link.json) con DEBUG y RELEASE. Incluyen el recorrido nominal, el divisor descartado, tiempos de espera y cambios de datos. Estas pruebas usan dispositivos simulados. Para repetirlas se necesitan las dos compilaciones locales de [la Shell](consola.md) con sus directorios de objetos y el árbol de EDK II.

```sh
python3 tests/check_p15_link.py --edk2 "$EDK2" "$SHELL_DEBUG_FD" "$SHELL_RELEASE_FD"
```

## Qué se puede calcular con P14

El [análisis del panel](results/a05-msdc-pll.json) invierte el redondeo de las nueve métricas. El límite inferior más alto lo da una lectura de 1 MiB a la latencia p50. Sus 12 431 462 ns corresponden a 161 609 pulsos de 13 MHz. Se añade un pulso para cubrir la cuantización del intervalo.

Con ocho líneas en DDR caben dos bytes por ciclo. Al omitir el tiempo de comandos, CRC y esperas, el mínimo para al menos una lectura es

```text
1 048 576 × 13 000 000 / (2 × 161 610) ≈ 42,174024 MHz
```

El límite superior nominal del modo es 52 MHz. La cifra inferior presupone que se transfirió el bloque completo durante la llamada y que el contador avanzó a la frecuencia indicada. No demuestra una frecuencia sostenida.

En la [ruta DDR del controlador de Linux](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L824-L878), el software divide por cuatro, aplica un divisor y desplaza ese divisor un bit a la derecha para programar `CKDIV`. Tanto 2 como 3 producen el campo 1 observado. Para contrastar hipótesis se conservan por separado los dos cocientes del cálculo de software. La pantalla por sí sola no identifica el divisor eléctrico ni demuestra que el cargador haya usado ese algoritmo.

| Si la fuente permanece constante | Frecuencia de fuente compatible con el límite de carga útil y DDR52 |
| --- | --- |
| Fuente dividida por 8 | 337 392 192 a 416 000 000 Hz enteros |
| Fuente dividida por 12 | 506 088 287 a 624 000 000 Hz enteros |

## Por qué hacen falta dos campos

El árbol de la placa declara un oscilador de 26 MHz. En `A055MUBUGDZB2`, `P0101 G0` identifica la ruta `msdcpll_ck` sin compuertas cerradas en la muestra. El [verificador local](../tools/check_msdc_pll.py) coteja las tablas de `clk-mt6768.ko`, los nombres de `clkchk-mt6768.ko` y los accesos de `mtk_clk_register_plls` y `mtk_pll_recalc_rate` en `clk-common.ko`. Exige las [huellas de la versión](../sources.lock.json) antes del análisis y nunca carga un módulo en el sistema.

La tabla sitúa la palabra de frecuencia de MSDCPLL en `MSDCPLL_CON1` y el campo del divisor en `MMPLL_CON1`. Este último coincide con el que describe la fila de MMPLL. P15 permite contrastar ese dato con los bits correspondientes del propio registro de MSDCPLL. La tabla describe qué consulta el controlador de Samsung. Falta confirmar qué controla la señal física.

| Campo del panel | Origen | Interpretación |
| --- | --- | --- |
| `K` tras `SEQ 1M` | `0x1000c340` con máscara `0x073fffff` | Bits 0–21 de la palabra de frecuencia y bits 24–26 del posible divisor local |
| `D` tras `SEQ 128K` | `0x1000c320`, bits 24–26 | Código de divisor que indica la tabla del fabricante |
| `Z` tras `D` | GPT primaria validada | Tamaño decimal exacto de la cabecera, entre 92 y 512 bytes |
| `F` tras `RND 4K` | Contador arquitectónico | Frecuencia en Hz, escrita en hexadecimal |

El [cálculo de Linux](https://github.com/torvalds/linux/blob/v6.6/drivers/clk/mediatek/clk-pll.c#L37-L61) usa 14 bits fraccionarios para esta fila. Para cada código `d` se evalúa `26 000 000 × PCW / 2^(14+d)`. Se redondea hacia arriba solo al presentar los Hz nominales. Las comparaciones usan el cociente exacto. Se informan las dos opciones incluso si coinciden. El DTB asigna además la entrada 2 de FHCTL a MSDCPLL. Tres muestras puntuales tampoco descartan cambios entre muestras. `measured_hz` y `selected_hz` quedan vacíos.

Los valores de [HS400](enlace-emmc.md#qué-aporta-el-controlador-de-samsung-para-hs400) se comparan únicamente con el mínimo ideal de 145,807 MHz y el máximo de 200 MHz de la placa. Aún hacen falta el voltaje real de señal, el estado de alimentación y la calibración. Una coincidencia aritmética no autoriza un cambio de modo.

## Cómo contrastar los dos divisores con una foto

La siguiente tabla expresa las condiciones de P14 en los 22 bits inferiores de `K`, en hexadecimal. Se exige que el oscilador interno esté dentro de los límites de la tabla del fabricante, de 1500 a 3800 MHz, y se toman extremos inclusivos. La última columna añade el intervalo ideal de HS400 si se conserva la misma fuente. No presupone que ese modo funcione.

| Código de divisor | Cociente DDR supuesto | PCW compatible con P14 | PCW que además cubre HS400 ideal |
| --- | --- | --- | --- |
| 2 | /8 | `0E6C4F–100000` | `0E6C4F–0F6276` con /2 |
| 2 | /12 | `137706–180000` | `166E8E–180000` con /4 |
| 3 | /8 | `19F408–200000` | `19F408–1EC4EC` con /2 |

Para la misma PCW, dos códigos distintos producen frecuencias nominales separadas por un factor de al menos dos. En P14, 624 MHz es menos del doble de la frecuencia mínima de fuente compatible. Por tanto, **si los códigos difieren, como máximo uno encaja** con esos tiempos bajo las hipótesis indicadas. Se verificaron los 1 449 354 valores de PCW dentro del intervalo del oscilador. Los [ensayos de borde](../tests/test_emmc_pll.py) comprueban cada extremo y sus vecinos a un paso de PCW.

El programa vuelve a calcular los intervalos con los tiempos de cada foto de P15. En `conditional_pcw.compatible_fields` enumera los campos compatibles con el rango del oscilador y la transferencia DDR. Si aparecen los dos con el mismo código, esa muestra no distingue los registros. Si no aparece ninguno, hay que revisar los supuestos de reloj. Una captura más lenta también podría dejar dos códigos distintos en juego. El análisis no elige una frecuencia ni cambia el teléfono.

## Qué hace el firmware

1. [SEC](../A05Pkg/Sec/Storage.c) valida el nodo APMIXED y el reloj de referencia en el árbol de dispositivo. [La MMU](../A05Pkg/Sec/Memory.c) añade una página de dispositivo de 4 KiB de solo lectura y sin ejecución. El perfil de P14 deja esta página sin mapear.
2. [DXE](../A05Pkg/Drivers/A05Dxe/Observe.c) comprueba la ruta antes de leer los dos registros, justo después de EXT_CSD. Repite el muestreo tras verificar la muestra de fábrica por PIO y al terminar las tres rondas. Ninguna de las seis lecturas nuevas queda dentro del intervalo de medición.
3. `PLL SOURCE` indica selector o compuerta inesperados. En ese caso no se consulta APMIXED. `PLL INVALID` indica una palabra inicial nula o con todos sus bits a uno. `PLL CHANGED` indica que cambió uno de los campos entre muestras. `CLOCK PATH CHANGED` conserva la comprobación previa de los selectores y las compuertas.
4. [La rutina de salida](../A05Pkg/Drivers/A05Dxe/Rounds.c) exige restaurar el host y que quepan las tres filas completas. Si una excede las 58 columnas, muestra `STOP PANEL RANGE`. Una foto útil incluye desde `A05P15` hasta el final de la cuarta línea. `CHECK FACTORY SAMPLE` es una pantalla intermedia.

## Reproducir el análisis en la PC

Para la primera orden bastan Python y el repositorio. La segunda añade `fdtget`, `pyelftools`, `aarch64-linux-gnu-objdump` y los módulos locales de fábrica. Para el panel de P15 se puede usar una transcripción de cuatro líneas o el JSON que entrega el [lector de celdas de la foto](../tools/read_emmc_photo.py). El intérprete del reloj exige un panel coherente con DDR52, `CKDIV=1` y la ruta de MSDCPLL. Las paradas se leen con `tools/a05_gpt_report.py`.

```bash
python3 tools/check_msdc_pll.py --panel docs/results/a05-pll-panel.json
python3 tools/check_msdc_pll.py --dtb "$STOCK/board.dtb" --modules "$RAMDISK/lib/modules" \
  --panel docs/results/a05-pll-panel.json
python3 -m unittest discover -s tests -p 'test_emmc_pll.py'
```

## Pruebas de P15 sin teléfono

La [matriz de arranque](results/qemu-storage-pll.json) cubre 222 casos en EL1 y EL2 con dos árboles de dispositivo y tres entradas. Sus 2664 arranques se repartieron en 228 lecturas completas, 1932 paradas previstas y 504 rechazos anteriores al acceso al periférico. Una repetición independiente dio el mismo resumen. En los fallos de estabilización de reloj puede variar el número de consultas antes de vencer el plazo. El emulador comprueba el orden y la cantidad de lecturas de APMIXED. Rechaza las escrituras y los accesos durante transferencias. El recorrido de tablas de páginas comprueba los permisos y ambas páginas contiguas.

Las doce [trazas de caché](verificacion-emmc.md#ver-qué-líneas-de-caché-recorre-el-binario) a 13 MHz coinciden con P14. Otros [184 arranques](results/qemu-pit-layout-pll.json) simulan 46 variantes de GPT con las 50 entradas numeradas del PIT. El temporizador RELEASE superó 26 pruebas, incluidos los límites de 58 y 59 caracteres. Al [reproducir los intervalos de One UI](results/qemu-read-replay-pll.json) se conservaron los percentiles y márgenes de P14. En esos ensayos los campos de PLL, la cabecera y el enlace son sintéticos. Ningún tiempo de QEMU cuenta para las metas físicas.

Para compilar, usar [el emulador MSDC0](emmc.md#repetir-en-la-pc) de esta revisión. Las variables del ejemplo siguen la [prueba de P14](observacion-emmc.md#ensayos-reproducibles-sin-teléfono). `PIT` apunta al archivo de fábrica y `BOOT` a la imagen original. Las órdenes solo manejan archivos locales.

```bash
set -eu
ws=$(mktemp -d)
python3 tools/build_sec_qemu.py --phone --emmc-pll --edk2 "$EDK2" --workspace "$ws" --release --jobs 6
python3 tools/build_sec_qemu.py --phone --emmc-pll --edk2 "$EDK2" --workspace "$ws" --jobs 6
base="$ws/Build/GalaxyA05-EmmcPll"
rel="$base/RELEASE_GCC/FV/GALAXY_A05_EMMC_PLL.fd"
dbg="$base/DEBUG_GCC/FV/GALAXY_A05_EMMC_PLL.fd"
python3 tools/check_dxe_code.py "$rel" --profile emmc-pll --reference docs/results/emmc-pll-code.json
python3 tests/check_rounds.py "$rel" --edk2 "$EDK2"
python3 tests/check_read_replay.py "$rel" --edk2 "$EDK2"
python3 tests/check_pit_layout.py --pll "$rel" --dtb "$STOCK/board.dtb" --super-image "$SUPER_IMAGE" \
  --pit "$PIT" --a05-emulator "$emu"
TAR="$ws/p15.tar"
ROLLBACK="$ws/stock.tar"
python3 tools/package_boot_v4.py --stock-boot "$BOOT" --firmware "$rel" --profile emmc-pll --output "$ws/boot.img"
python3 tools/package_boot_tar.py --boot "$ws/boot.img" --profile emmc-pll --output "$TAR"
python3 tools/package_boot_tar.py --boot "$BOOT" --output "$ROLLBACK"
python3 tools/check_boot_pair.py --stock-boot "$BOOT" --firmware "$rel" --profile emmc-pll \
  --diagnostic "$TAR" --restore "$ROLLBACK" --pit "$PIT"
```

Para las seis combinaciones de entrada y árbol se ejecuta una matriz completa y una pasada con el complemento de caché. El resumen verifica que están presentes todas las combinaciones y que el TAR contiene el FD indicado.

```bash
log=$(mktemp -d)
for input in rel dbg TAR; do
  for tree in synthetic factory; do
    args=("${!input}")
    if [[ $tree == factory ]]; then args+=("$STOCK/board.dtb"); fi
    if [[ $input == TAR ]]; then args+=(--from-boot-tar); fi
    args+=(--a05-emulator "$emu" --profile emmc-pll --super-image "$SUPER_IMAGE")
    python3 tests/check_phone_storage.py "${args[@]}" --report "$log/matrix-$input-$tree.json"
    python3 tests/check_phone_storage.py "${args[@]}" --case ok --guest-counter-hz 13000000 \
      --cache-plugin "$plugin" --report "$log/cache-$input-$tree.json"
  done
done
python3 tests/summarize_observe.py --profile emmc-pll --release "$rel" --debug "$dbg" --stock-boot "$BOOT" \
  --diagnostic "$TAR" --restore "$ROLLBACK" --matrix "$log"/matrix-*.json --cache "$log"/cache-*.json
```
