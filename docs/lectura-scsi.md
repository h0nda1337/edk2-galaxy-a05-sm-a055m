# QS1 conecta el decodificador SCSI y el lector PIO en QEMU

El miniport de [Windows ARM64 en la placa virtual](controlador-windows.md) usa un decodificador en C que traduce órdenes SCSI a llamadas al controlador. La prueba QS1 compila el mismo [Scsi.c](../Windows/A05Msdc/Scsi.c) dentro de un controlador DXE de laboratorio. Así se comprueba la traducción con la geometría de la eMMC del A05, el modelo de registros de MSDC0 y el recorrido de [P18](relectura-gpt.md).

El resultado [de las 978 ejecuciones](results/qemu-scsi-window.json) corresponde exclusivamente a QEMU. QS1 termina en DXE. El núcleo de Windows, Storport, el adaptador ACPI y las escrituras quedan fuera de esta prueba. La velocidad y la latencia en el teléfono requieren ensayos aparte.

## Dos lecturas de 64 KiB

Tras comprobar los datos de referencia y retirar DMA, [Reopen.c](../A05Pkg/Drivers/A05Dxe/Reopen.c) entrega al lector PIO la secuencia de 43 pasos. [ScsiWindow.c](../A05Pkg/Drivers/A05Dxe/ScsiWindow.c) sustituye solo dos llamadas de esa secuencia.

| Paso | Solicitud | Región | Condición |
| --- | --- | --- | --- |
| R4 | READ(10) | 128 sectores desde LBA 7563264 | Primera lectura de referencia desde SCSI |
| R43 | READ(16) | Los mismos 128 sectores | Después de releer las dos cabeceras y la matriz primaria |

En ambos pasos, READ CAPACITY(10) debe indicar 122142720 sectores de 512 bytes y MODE SENSE(6) debe indicar protección contra escritura. Los CDB son fijos. El adaptador verifica la posición, la longitud, el orden de las llamadas, la identidad de los dos lectores y la separación de los tres búferes.

Antes de cada transferencia, los dos búferes de destino reciben el complemento de la referencia. Una copia parcial deja bytes incorrectos aunque la lectura anterior hubiera sido perfecta. El adaptador compara cada byte antes de entregar la copia y de nuevo al regresar del decodificador. Un fallo impide volver a utilizar esa ventana.

El panel lleva el prefijo `A05QS1`. `CDB0`, `CDB1` y `CDB2` cuentan las lecturas que devolvieron todos los bytes correctos. Es posible ver `CDB2` junto con `STABLE CRC` si los dos bloques de referencia coinciden y el CRC del respaldo GPT falla de forma repetible. La decisión sobre las dos GPT sigue siendo independiente.

El perfil de laboratorio tiene identificador `0x40`. SEC exige una propiedad vacía `a05,qemu-scsi-test` en la raíz del árbol. El empaquetador de arranque lo excluye y la compilación de la ventana rechaza el backend de escritura virtual. El analizador de fotos de P18 rechaza el panel QS1.

## Resultados

| Ensayo | Ejecuciones | Resultado esperado verificado |
| --- | ---: | --- |
| Matriz completa | 944 | 40 finales correctos, 640 paradas controladas y 264 rechazos previos al acceso al controlador |
| Caché | 8 | Se conservaron las secuencias de mantenimiento de caché y el estado de MSDC0 |
| 50 particiones numeradas según el PIT, identificadores sintéticos | 26 | La disposición y las anomalías coinciden con el modelo de referencia |

La matriz incluye 118 casos en EL1 y EL2, dos árboles y dos compilaciones. Un byte alterado en R4 termina en `CDB0`. La misma alteración en R43 deja `CDB1`. El ensayo independiente en C reproduce 776 transferencias incompletas, alteradas o interrumpidas. También comprueba por separado 15 códigos de operación de modificación que deben devolver protección contra escritura. Estas pruebas de C se cuentan aparte.

## Reproducción

Con Python 3 y un compilador C17 se puede ejecutar el ensayo sin imágenes de fábrica. El segundo comando requiere el compilador cruzado y QEMU en modo usuario.

```sh
A05_CC=cc python3 tests/test_scsi_window.py
A05_CC='aarch64-linux-gnu-gcc -static' A05_RUNNER=qemu-aarch64 python3 tests/test_scsi_window.py
```

Para la prueba completa se usan el [entorno de EDK II](../README.md), el [modelo MSDC](emmc.md#repetir-en-la-pc), el [complemento de caché](verificacion-emmc.md#ver-qué-líneas-de-caché-recorre-el-binario) y los mismos archivos locales de [P18](relectura-gpt.md#comprobación-en-qemu). `EDK2`, `emu`, `plugin`, `STOCK`, `PIT` y `SUPER_IMAGE` apuntan a esos recursos. El [informe de secciones](results/qemu-scsi-code.json) permite comparar el código ejecutable de RELEASE entre compilaciones.

```bash
set -eu
ws=$(mktemp -d)
log=$(mktemp -d)
python3 tools/build_sec_qemu.py --phone --qemu-scsi --edk2 "$EDK2" --workspace "$ws/rel" --release --jobs 6
python3 tools/build_sec_qemu.py --phone --qemu-scsi --edk2 "$EDK2" --workspace "$ws/dbg" --jobs 6
rel="$ws/rel/Build/GalaxyA05-EmmcScsi/RELEASE_GCC/FV/GALAXY_A05_EMMC_SCSI.fd"
dbg="$ws/dbg/Build/GalaxyA05-EmmcScsi/DEBUG_GCC/FV/GALAXY_A05_EMMC_SCSI.fd"
python3 tools/check_dxe_code.py "$rel" --profile qemu-scsi --reference docs/results/qemu-scsi-code.json
for input in rel dbg; do
  for tree in synthetic factory; do
    args=("${!input}")
    if [[ $tree == factory ]]; then args+=("$STOCK/board.dtb"); fi
    args+=(--a05-emulator "$emu" --profile qemu-scsi --super-image "$SUPER_IMAGE")
    python3 tests/check_phone_storage.py "${args[@]}" --report "$log/matrix-$input-$tree.json"
    python3 tests/check_phone_storage.py "${args[@]}" --case ok --guest-counter-hz 13000000 \
      --cache-plugin "$plugin" --report "$log/cache-$input-$tree.json"
  done
done
python3 tests/check_phone_storage.py "$rel" "$STOCK/board.dtb" \
  --a05-emulator "$emu" --profile qemu-scsi --super-image "$SUPER_IMAGE" \
  --tail-pit "$PIT" --report "$log/dense.json"
python3 tests/summarize_scsi_window.py --release "$rel" --debug "$dbg" --dense "$log/dense.json" \
  --matrix "$log"/matrix-*.json --cache "$log"/cache-*.json
```
