# QX1 compara el mismo respaldo GPT por DMA y PIO

La [lectura física de P17](respaldo-gpt.md) devolvió una cabecera secundaria verificable y una tabla de entradas cuyo CRC falló. [P18](relectura-gpt.md) compara tres imágenes por PIO. Un error sistemático en PIO podría producir tres imágenes idénticas. QX1 ensaya en QEMU cómo detectar ese caso con el motor de descriptores que EDK II ya usa para leer `super`.

**Solo QEMU.** SEC requiere la propiedad vacía `a05,qemu-crosscheck-test` antes de mapear el controlador. El perfil tiene un módulo DXE y un identificador de firmware (0x41) propios. El empaquetador para el teléfono lo excluye. El conjunto de pruebas no instala Windows ni modifica imágenes del teléfono.

## Qué se compara

1. Tras validar la primaria, la geometría y las lecturas de referencia, [Reopen.c](../A05Pkg/Drivers/A05Dxe/Reopen.c) exige los límites conocidos de la eMMC de 122 142 720 sectores. Si falla una condición previa, no se inicia el ensayo adicional.
2. [Msdc.c](../A05Pkg/Drivers/A05Dxe/Msdc.c) recibe un número de página del 0 al 3 en una función exclusiva de QX1. Lee ocho sectores por CMD18 dentro de LBA 122 142 687–122 142 718. Quedan fuera tanto el área utilizable como la cabecera final. El protocolo de lectura de bloques conserva sus límites habituales. Ninguna entrada del respaldo decide una dirección.
3. [Crosscheck.c](../A05Pkg/Drivers/A05Dxe/Crosscheck.c) guarda la primera imagen de 16 KiB fuera del búfer de DMA. La primera pasada lee las páginas 0, 1, 2, 3. La segunda lee 3, 1, 2, 0. Cada página se rellena con el complemento de los bytes esperados y se limpia e invalida la caché antes de pedir la segunda transferencia. Se comparan los sectores en cuanto se recupera la propiedad de la página. Un error de transporte termina el intento sin reintento.
4. Después de cerrar el motor y comprobar sus registros se ejecuta la secuencia de 43 comandos de P18. Los 32 sectores se leen dos veces por CMD18 y de nuevo en orden inverso por CMD17. Se coteja cada imagen con la primera obtenida por DMA. Dos implementaciones de CRC-32 verifican los resultados. La comparación final sigue exigiendo que las cabeceras y tablas concuerden.
5. El [modelo de tarjeta](../tests/fixtures/a05-msdc.inc) impone por separado la secuencia de ocho LBA, la longitud, los descriptores y el orden de liberación. Las direcciones de los sectores altos se trasladan al fragmento sintético antes de convertirlas a bytes. La prueba nunca trunca un desplazamiento físico de 64 bits a 32 bits.

## Cómo leer la evidencia

Las cuatro líneas empiezan por `A05QX1`. Los campos de [P18](relectura-gpt.md#cómo-interpretar-las-cuatro-líneas) se mantienen. En la primera línea N cuenta páginas DMA completas, W cuenta sectores distintos entre las dos pasadas, L indica el primero en orden de LBA (1–32) y V indica si la primera imagen DMA cumple el CRC declarado. En la segunda línea A, B y T cuentan los sectores distintos frente a esa imagen en las tres pasadas PIO. Las comprobaciones de CRC y las comparaciones con PIO solo se interpretan si K vale 1.

| Inyección en la tarjeta virtual | Resultado observado | Interpretación |
| --- | --- | --- |
| Línea de 64 bytes omitida en la segunda pasada DMA | `W1 L27 V1`, `DMA VARIES` | Los centinelas de los extremos llegaron, faltó una línea interior |
| Mismo bit cambiado en las dos pasadas DMA | `W0 V0`, `C7 A1 B1 T1`, `DMA PIO DIFF` | Las tres lecturas PIO cumplen el CRC |
| Mismo bit cambiado en las tres lecturas PIO | `W0 V1`, `C0 A1 B1 T1`, `DMA PIO DIFF` | Las tres lecturas PIO concuerdan entre ellas y difieren de DMA |
| Mismo bit cambiado en ambas rutas | `W0 V0`, `C0 A0 B0 T0`, `STABLE CRC` | Las cinco imágenes coinciden y fallan el CRC. Se mantiene el rechazo |
| Error de transferencia, propiedad, parada o evento tardío de DMA | Cero comandos de la segunda etapa | Nunca se entrega al lector PIO un área cuyo estado sea incierto |

Las dos rutas todavía comparten la tarjeta, el controlador y el enlace. Incluso cinco imágenes idénticas con CRC erróneo pueden deberse a un fallo común. El resultado no justifica reconstruir la GPT, elegir una partición para escritura ni atribuir un daño a la memoria física.

## Resultados

El [informe de QEMU](results/qemu-crosscheck.json) reúne 1078 ejecuciones. En la matriz de 1032 pruebas se observaron 40 lecturas aceptadas, 728 paradas y 264 rechazos antes de acceder a MSDC, todos según lo previsto. Se sumaron 38 ensayos con posiciones del PIT e identificadores sintéticos y ocho trazas de caché a 13 MHz. El caso nominal registró 425 inicios y paradas de DMA, 802 solicitudes sobre la ventana de `super`, 43 comandos posteriores y 52 704 768 bytes totales transferidos. Cada traza de caché validó 2986 intervalos con barrera. Los recuentos de comandos y de bytes no son medidas de rendimiento.

El [ensayo de C](../tests/ReplayCrosscheck.c) verificó por separado 3075 comparaciones y ocho fallos de transporte tanto con ASan y UBSan como en AArch64 emulado. Incluye la omisión de cada una de las 256 líneas de la tabla, cambios al inicio y al final de cada línea, dos sectores cambiados en orden inverso, protección frente a llamadas anidadas y rechazo de tamaños incorrectos.

## Reproducción

Con Python 3 y un compilador C17 se puede ejecutar el ensayo sin imágenes de fábrica. El segundo comando requiere el compilador cruzado y QEMU en modo usuario.

```sh
A05_CC='clang -fsanitize=address,undefined -fno-sanitize-recover=all' python3 tests/test_crosscheck.py
A05_CC='aarch64-linux-gnu-gcc -static' A05_RUNNER=qemu-aarch64 python3 tests/test_crosscheck.py
```

Para la prueba completa se usan el [entorno de EDK II](../README.md), el [modelo MSDC](emmc.md#repetir-en-la-pc), el [complemento de caché](verificacion-emmc.md#ver-qué-líneas-de-caché-recorre-el-binario) y los mismos archivos locales de [P18](relectura-gpt.md#comprobación-en-qemu). `EDK2`, `emu`, `plugin`, `STOCK`, `PIT` y `SUPER_IMAGE` apuntan a esos recursos. Hay que recompilar el emulador con el modelo de esta revisión. El [informe de secciones](results/qemu-crosscheck-code.json) permite comparar el código ejecutable de RELEASE entre compilaciones.

```bash
set -eu
ws=$(mktemp -d)
log=$(mktemp -d)
python3 tools/build_sec_qemu.py --phone --qemu-crosscheck --edk2 "$EDK2" --workspace "$ws/rel" --release --jobs 6
python3 tools/build_sec_qemu.py --phone --qemu-crosscheck --edk2 "$EDK2" --workspace "$ws/dbg" --jobs 6
rel="$ws/rel/Build/GalaxyA05-EmmcCrosscheck/RELEASE_GCC/FV/GALAXY_A05_EMMC_CROSSCHECK.fd"
dbg="$ws/dbg/Build/GalaxyA05-EmmcCrosscheck/DEBUG_GCC/FV/GALAXY_A05_EMMC_CROSSCHECK.fd"
python3 tools/check_dxe_code.py "$rel" --profile qemu-crosscheck --reference docs/results/qemu-crosscheck-code.json
for input in rel dbg; do
  for tree in synthetic factory; do
    args=("${!input}")
    if [[ $tree == factory ]]; then args+=("$STOCK/board.dtb"); fi
    args+=(--a05-emulator "$emu" --profile qemu-crosscheck --super-image "$SUPER_IMAGE")
    python3 tests/check_phone_storage.py "${args[@]}" --report "$log/matrix-$input-$tree.json"
    python3 tests/check_phone_storage.py "${args[@]}" --case ok --guest-counter-hz 13000000 \
      --cache-plugin "$plugin" --report "$log/cache-$input-$tree.json"
  done
done
python3 tests/check_phone_storage.py "$rel" "$STOCK/board.dtb" \
  --a05-emulator "$emu" --profile qemu-crosscheck --super-image "$SUPER_IMAGE" \
  --tail-pit "$PIT" --report "$log/dense.json"
python3 tests/summarize_crosscheck.py --release "$rel" --debug "$dbg" --dense "$log/dense.json" \
  --matrix "$log"/matrix-*.json --cache "$log"/cache-*.json
```
