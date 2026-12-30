# Lectura contrastada con la imagen de fábrica del SM-A055M

La comparación entre PIO y DMA detecta errores que afectan a una de las dos rutas. Ambas podrían leer los mismos datos equivocados. El perfil `emmc-crc` (marca 11) añade dos comprobaciones contra una [referencia obtenida del AP de Samsung](results/a05-super-reference.json) antes de activar DMA. Solo se ha ensayado en la PC.

## Muestra de A055MUBUGDZB2

El [lector de la PC](../tools/check_emmc_sample.py) procesa el formato [Android sparse](https://android.googlesource.com/platform/system/core/+/refs/heads/main/libsparse/sparse_format.h) de `super.img`. Comprueba los tamaños y la ubicación de los primeros siete fragmentos de esta versión. La ventana empieza 2048 sectores después del principio de `super`, en el LBA 1 492 992 del dispositivo. Sus 256 MiB corresponden a cuatro fragmentos RAW consecutivos de 64 MiB. Se rechazan huecos o rellenos dentro de la ventana.

Antes de pasar los 17 MiB al emulador, la PC verifica el SHA-256 de la ventana completa y el de la muestra ordenada como la lee [Verify.c](../A05Pkg/Drivers/A05Dxe/Verify.c). Solo se publican las huellas y la geometría.

| Referencia PIO | Selección relativa a la ventana | CRC32 esperado en el firmware |
| --- | --- | --- |
| 16 MiB secuenciales | 128 lecturas de 128 KiB desde el primer sector | `C2C13FE2` |
| 1 MiB aleatorio | 256 páginas de 4 KiB, semilla 8191, en orden de lectura | `5EB6AE1F` |

Las 256 páginas aleatorias son distintas y diez ya pertenecen al tramo secuencial. En total se contrastan 4342 páginas diferentes. La verificación por DMA posterior cubre 33 MiB porque recorre dos veces el tramo secuencial, con tamaños de solicitud distintos.

En la preparación local se comparó byte a byte la descompresión del AP con la copia sparse de 8 057 398 956 bytes y la imagen original de `boot`. El SHA-256 del archivo sparse fue `e2998a2dddc58c85e12413bebf3dfb3258cfff1ff348d66b8fdf94026de1a3e4`. El lector normal solo necesita el comienzo de `super.img` hasta el final de la ventana. No autentica el paquete completo.

## Qué significa la pantalla

* `FACTORY SEQ CRC` o `FACTORY RND CRC` indica una diferencia entre lo leído y la referencia. La prueba se detiene con cero arranques DMA y sin cronómetro de rendimiento. Una distribución diferente tras una actualización también puede explicarlo. No es motivo para reparar particiones ni borrar datos.
* `F33 X3` indica que los CRC de las dos zonas de la muestra PIO coincidieron y que la repetición de 33 MiB por DMA superó la comparación byte por byte. El CRC32 de [BaseLib de EDK II](https://github.com/tianocore/edk2/blob/2970e5699ba6267f3384ffab20f96647578aebc8/MdePkg/Library/BaseLib/CheckSum.c) sirve aquí para detectar errores accidentales. La comprobación se limita a los datos de prueba.
* Solo hay un resultado completo si también aparecen las tres filas de [tiempos y caudal](gpt.md#tres-rondas-a-qd1) después de reponer el host. `tools/compare_emmc_read.py` distingue `F33` de `C33` y de la marca 9. La transcripción de una pantalla carece de prueba de procedencia.

El perfil hereda la [validación de GPT](gpt.md), la [comprobación del recorrido completo](verificacion-emmc.md) y los límites de la ventana. No cambia el modo de la tarjeta, escribe sectores ni instala un disco de sistema.

## Resultados de QEMU

La [matriz de 2172 ejecuciones](results/qemu-storage-crc.json) cubre 181 casos, dos árboles, EL1 y EL2, y tres entradas (RELEASE, DEBUG y RELEASE extraído del TAR). Hubo 180 recorridos completos, 1644 paradas esperadas y 348 rechazos antes de acceder al controlador. El [complemento de caché](verificacion-emmc.md#ver-qué-líneas-de-caché-recorre-el-binario) comprobó también 2 162 944 líneas de datos en cada entrada EL1 y EL2 de la imagen RELEASE con el árbol de fábrica. Las [huellas del código](results/emmc-crc-code.json) corresponden a la misma imagen.

## Reproducción sin USB

Se necesita una copia local de la imagen sparse original o el ZIP del firmware con el módulo de Python `lz4`. Los dos formatos dieron el mismo informe en la PC. Usar el emulador con `--msdc-model` compilado con la [revisión correspondiente](emmc.md#repetir-en-la-pc). El monitor crea en su carpeta temporal privada una muestra de 17 MiB que el dispositivo simulado sirve a las dos rutas. La GPT, los registros de MSDC0, los tiempos y la geometría LP del ensayo siguen siendo simulados.

```sh
python3 tools/check_emmc_sample.py "$SUPER_IMAGE"
python3 tools/build_sec_qemu.py --phone --emmc-crc --release \
  --edk2 "$EDK2" --workspace "$HOME/a05-crc" --jobs 6
fd="$HOME/a05-crc/Build/GalaxyA05-EmmcCrc/RELEASE_GCC/FV/GALAXY_A05_EMMC_CRC.fd"
python3 tests/check_phone_storage.py "$fd" "$STOCK/board.dtb" --a05-emulator "$emu" \
  --profile emmc-crc --super-image "$SUPER_IMAGE" --report local/crc.json
python3 tests/check_phone_storage.py "$fd" --a05-emulator "$emu" \
  --profile emmc-crc --case sample-absent
```

La última orden permite comprobar el rechazo de datos sintéticos sin disponer del AP. Los casos `sample-seq` y `sample-rnd` alteran un mismo bit en el origen común de PIO y DMA. `verify-shadow` altera solo el último bloque de la captura PIO. El [monitor](../tests/check_phone_storage.py) exige la causa de parada apropiada, 385 lecturas PIO en la ventana, cero arranques DMA y la reposición del host en los cuatro casos.
