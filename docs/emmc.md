# Lectura de la eMMC en el Galaxy A05

**El [perfil `emmc-clock` en el A05 real](hardware-emmc.md#capacidad-y-primera-lectura) leyó EXT_CSD y el sector 1 por PIO.** Informó 58,2 GiB en modo HS y se detuvo al validar la cabecera GPT. La [marca 14](hardware-emmc.md#p14-en-el-teléfono) sí validó la GPT y completó las tres rondas DMA. En 4 KiB aleatorio alcanzó 27,354 MB/s con p50 de 130,077 µs y p95 de 186,539 µs. El ensayo previo `emmc-dma` se detuvo antes de CMD8. El perfil `emmc-read` solo se ha ejecutado en el emulador.

La [marca 9, `emmc-gpt`](gpt.md), identifica los campos que fallan y mide tres rondas cuando la GPT y la geometría LP son válidas. Las siguientes instrucciones de pantalla describen las marcas 6 a 8.

## Qué mostraría el teléfono

Bajo las franjas de SEC, MMU y DXE, [el controlador](../A05Pkg/Drivers/A05Dxe/ReadTest.c) pinta cuatro líneas. El primer renglón contiene el número de sectores de 512 bytes del área de usuario de la eMMC, la capacidad equivalente en GiB, el modo anunciado por la tarjeta, el método de transferencia y la profundidad de cola. La capacidad sale de `EXT_CSD.SEC_COUNT`. Excluye las áreas de arranque propias de la tarjeta y RPMB. El espacio libre en Android es otra medida.

Las tres filas siguientes muestran MB/s decimales, mediana y p95 en microsegundos. El objetivo es comparar una ronda física de 33 MiB a QD1 con la [referencia corta del teléfono](almacenamiento.md#referencia-para-la-prueba-corta-de-edk-ii). El controlador toma los tiempos con el contador arquitectónico y dibuja cada fila después de medir. El caudal usa tiempo de pared y las latencias miden las llamadas a `ReadBlocks`. La caché de la tarjeta, la traducción interna de bloques y la carga de Android pueden variar entre ensayos. El modo HS400 por sí solo no demuestra el caudal.

| Fila | Solicitudes cronometradas | Referencia de Android en MB/s | Mediana en µs | p95 en µs |
| --- | ---: | ---: | ---: | ---: |
| `SEQ 1M` | 16 | 289,478 | 3596 | 3851 |
| `SEQ 128K` | 128 | 215,914 | 599 | 655 |
| `RND 4K` | 256 | 21,344 | 175 | 232 |

Una fila `STOP` identifica el punto donde se paró la prueba. El firmware conserva los resultados anteriores. Si el controlador no responde al acceso MMIO en el SoC, la CPU podría quedar detenida antes de poder mostrar un código. El ensayo no instala un disco, monta volúmenes ni arranca Android.

### Comparar con One UI

Cuando se disponga de un resultado completo del teléfono, transcribir la cabecera y las tres filas a un archivo de texto y ejecutar `python3 tools/compare_emmc_read.py local/pantalla.txt`. El [comparador](../tools/compare_emmc_read.py) comprueba la coherencia de capacidad, formato y percentiles, vuelve a calcular la referencia corta y muestra el porcentaje de caudal y las diferencias de latencia en µs. Una diferencia positiva significa mayor espera en EDK II. Rechaza una parada, filas incompletas o valores imposibles. El texto por sí solo no demuestra de dónde proceden las cifras. Las muestras de QEMU no son mediciones de la tarjeta.

## Límites de acceso

1. [SEC](../A05Pkg/Sec/Storage.c) comprueba el nodo de memoria interna de la placa, su dirección, el ancho del bus, los tipos de tarjeta excluidos y posibles conflictos. Del controlador solo añade la primera página de 4 KiB de MSDC0 en `0x11230000`. La ranura SD está en otro controlador. También exige una pantalla válida.
2. [MSDC0](../A05Pkg/Drivers/A05Dxe/Msdc.c) espera que LK haya dejado la eMMC seleccionada, el reloj disponible, el bus de ocho líneas y el controlador libre. Lee `EXT_CSD` con CMD8. Se detiene si detecta otra área de acceso, cola de comandos activa, sectores incompatibles o un estado inesperado.
3. CMD17 y CMD18 leen sectores. Para las lecturas múltiples, AutoCMD23 fija la cantidad de bloques que debe entregar la tarjeta. La CPU vacía la FIFO por PIO. El controlador programa registros volátiles del host y reconoce eventos. No contiene órdenes de escritura de sectores, borrado, cambio de partición ni ajuste de voltaje o frecuencia. La marca 8 puede activar temporalmente la salida del reloj local. Al terminar con el host inactivo intenta reponer la configuración PIO y el contador de bloques. Ante un error deja de emitir órdenes y evita reconfigurar una transferencia aún activa.
4. Se verifica la [GPT primaria](https://uefi.org/specs/UEFI/2.11/05_GUID_Partition_Table_Format.html), sus dos CRC, el número, nombre y posición de `boot`, `super` y `userdata`, los límites declarados y cualquier solapamiento con `super`. Solo entonces se leen las dos estructuras de [geometría LP](https://android.googlesource.com/platform/system/core/+/refs/heads/main/fs_mgr/liblp/include/liblp/metadata_format.h) a 4096 y 8192 bytes del inicio de `super`. Deben coincidir con el formato de fábrica de A055MUBUGDZB2. Las dos copias del AP local declararon 65 536 bytes máximos de metadatos, dos ranuras y bloques lógicos de 4096 bytes. La prueba de formato incluye el CRC32 de los 52 bytes esperados. No autentica el sistema.
5. La interfaz privada [EFI Block I/O](https://uefi.org/specs/UEFI/2.11/13_Protocols_Media_Access.html) limita las lecturas a 256 MiB desde el LBA 1492992, un MiB dentro de `super`. Rechaza escrituras. Se coteja una primera página de referencia de 4 KiB con el inicio de los dos recorridos secuenciales. La prueba evita los sectores de datos de `userdata`, `boot`, `efs` y `metadata`. Solo se muestran métricas y códigos de estado.

## Lectura por DMA

El objetivo de [esta variante](../A05Pkg/Drivers/A05Dxe/MsdcDma.c) es acercar la velocidad a la de Android. Realiza la identificación, las comprobaciones de formato y la lectura de referencia por PIO. Antes de cronometrar, debe poder leer esos mismos 4096 bytes por DMA y compararlos con la referencia byte a byte. Solo entonces el indicador de la pantalla cambia de `PIO` a `DMA`. Un fallo detiene la prueba.

* El búfer ocupa un MiB dentro del área de 64 MiB que SEC entrega a DXE. La lista de descriptores, las dos páginas de guarda y la página de referencia quedan fuera de los destinos de transferencia. Todos los punteros de DMA tienen que caber en 32 bits.
* Cada solicitud de 1 MiB usa dos transferencias de 512 KiB. El cronómetro incluye ambas. Los descriptores dividen cada transferencia en segmentos de hasta 32 KiB. Cada segmento tiene su dirección y longitud verificables. No se usa una cola de varias lecturas.
* Los descriptores y datos de recepción tienen [mantenimiento de caché](https://github.com/tianocore/edk2/blob/2970e5699ba6267f3384ffab20f96647578aebc8/MdePkg/Include/Library/CacheMaintenanceLib.h) explícito. Se comprueban los errores de la tarjeta y del host, la devolución de propiedad del descriptor, dos palabras de control en los extremos de cada transferencia y las guardas. Estas palabras no comprueban la integridad del contenido intermedio. Si el motor no confirma su parada o una guarda cambia, el firmware conserva la asignación y se detiene.
* El controlador comprueba el árbol, la región de RAM y los registros de dirección. Se presupone que MSDC0 utiliza las mismas direcciones físicas bajas que la CPU. La ausencia de una traducción declarada en el árbol no garantiza esa correspondencia en ejecución. [La guía de Linux sobre DMA](https://www.kernel.org/doc/html/v6.6/core-api/dma-api-howto.html) explica la diferencia. Una asignación equivocada podría corromper memoria. QEMU no descarta este riesgo ni comprueba la coherencia física de las cachés del A05.

## Reloj heredado de LK

El perfil `emmc-clock` (marca 8) conserva la secuencia de lectura de `emmc-dma` (marca 7) y añade una comprobación de [MSDC_CFG](../A05Pkg/Drivers/A05Dxe/HostClock.c). El [ensayo de la marca 7](hardware-emmc.md) solo permite deducir que falló una de cuatro condiciones. La marca 8 observó `0x02200199` en su propio arranque y confirmó que faltaba CKPDN en esa ejecución.

| Estado observado | Acción |
| --- | --- |
| Todo ceros o todo unos, modo incorrecto, reset o transición de voltaje | Detenerse sin escribir en MSDC0. |
| CKSTB bajo | Esperar hasta 20 ms o 100 000 consultas por espera, lo que llegue primero. Si cambia otro campo o no se estabiliza, detenerse. |
| CKSTB alto y CKPDN activo | Mantener la salida de reloj. |
| CKSTB alto y solo falta CKPDN | Exigir ocho líneas, host sin actividad, DAT0 alto, FIFO vacía, sin cola activa, errores ni transferencia pendiente. Solicitar la salida local con el bit 1, esperar estabilidad y comprobar la configuración dos veces antes de PIO. |
| Error de transferencia o de cierre | Parar. Si el host está libre y conserva el ajuste de los demás campos, intentar reponer PIO, la salida local y el número de bloques. Si hay riesgo de DMA activo se mantiene la cuarentena. |

[Linux v6.6](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L879-L951) y [U-Boot v2025.01](https://github.com/u-boot/u-boot/blob/v2025.01/drivers/mmc/mtk-sd.c#L862-L937) desactivan CKPDN para el reloj a cero y lo activan después de CKSTB. El diagnóstico no escoge una frecuencia nueva. Conserva el divisor, el modo, los ajustes de señal, el voltaje y las fuentes de reloj. No implementa inicialización en frío ni recupera por fuerza un host detenido.

### Leer una parada de la marca 8

En un fallo de la primera fila, la tercera muestra el valor inicial de `CFG` en hexadecimal y los bits MODE, CKPDN, RST y CKSTB. La cuarta indica si se intentó activar la salida local (`SET`) y si se verificó la reposición de los registros del host (`BACK`). Un cero en ambos campos es normal si la prueba se detuvo antes de cualquier cambio.

* Antes de CMD8, `LAST` indica la última lectura de configuración usada en la comprobación. `TOP` muestra los campos de MSDC0 de `CLK_CFG_3` en `0x10000070` con máscara `0x8783`. `GATES` muestra en orden el bit 2 de `0x10001094` y el bit 9 de `0x100010c8`. Son los indicadores brutos de las compuertas de `hclk` y `source_cg`. No son una medida en MHz.
* Una vez emitida una orden, se muestra el último comando, una muestra del registro de eventos y la respuesta R1 si llegó. No se muestran datos de los sectores leídos.
* Si se completó una o más filas, la pantalla conserva las que preceden al error. Una cuarta fila `STOP  HOST RESTORE` invalida la comparación aunque todas las lecturas hayan terminado.

[SEC](../A05Pkg/Sec/Storage.c) verifica los cuatro enlaces de reloj del nodo MMC, los proveedores, sus descripciones y sus rangos contra el árbol de la placa. Solo para la marca 8 se añaden las dos páginas adyacentes de TOPCKGEN e INFRACFG_AO de 4 KiB cada una. [Se marcan como memoria de dispositivo sin permiso de escritura ni ejecución](../A05Pkg/Sec/Memory.c). La prueba lee tres palabras tras la parada previa al primer comando. Nunca solicita cambios a esos dos controladores compartidos.

Los identificadores 28 y 76 del proveedor de infraestructura corresponden a `ifr_msdc0` e `ifr_msdc0_clk` en la tabla `ifr_clks` del módulo de fábrica. La tabla `rn` de `clkchk-mt6768.ko` confirma bases y desplazamientos. Véanse las [huellas de los módulos de fábrica](../sources.lock.json), el [orden de los registros de estado](https://github.com/torvalds/linux/blob/v6.6/drivers/clk/mediatek/clk-gate.h) y las [operaciones de compuerta en Linux](https://github.com/torvalds/linux/blob/v6.6/drivers/clk/mediatek/clk-gate.c). La pantalla no determina el estado interno del chip con certeza a partir de estos bits.

[El lector de tablas](../tools/check_msdc_clock_sources.py) permite reconstruir el [mapa de selectores](results/msdc-clock-map.json) con los módulos locales y pyelftools 0.32. Primero exige que ambos archivos tengan las huellas del firmware de referencia. Después compara los nombres, posiciones, campos y direcciones de los módulos con el controlador de DXE. No carga los módulos en el kernel.

```sh
python3 tools/check_msdc_clock_sources.py --modules "$RAMDISK/lib/modules"
```

Para interpretar una parada previa a CMD8 de la marca 8, guardar las cuatro líneas del panel en `local/parada.txt` y ejecutar `python3 tools/check_msdc_clock_sources.py --panel local/parada.txt`. Esta opción solo necesita el mapa público y Python. Comprueba la coherencia entre `CFG` y sus cuatro bits y devuelve los nombres de las entradas seleccionadas. Un reloj puede estar seleccionado sin estar activo.

## Repetir en la PC

Se necesitan los [prerrequisitos de compilación](../README.md) y las [dependencias del emulador](emulacion.md). El modelo usa estructuras sintéticas en RAM y comprueba la secuencia de comandos, las direcciones y las longitudes. El paquete de QEMU se valida antes de extraerlo. Los comandos no interactúan con un teléfono.

```bash
python3 tools/build_virt_gic.py local/qemu-10.0.13.tar.xz \
  --workspace "$HOME/a05-test-msdc" --msdc-model --jobs 6
emu="$HOME/a05-test-msdc/build/qemu-system-aarch64"
python3 tools/build_sec_qemu.py --phone --emmc-read --release \
  --edk2 "$EDK2" --workspace "$HOME/a05-firmware-msdc" --jobs 6
fd="$HOME/a05-firmware-msdc/Build/GalaxyA05-Emmc/RELEASE_GCC/FV/GALAXY_A05_EMMC.fd"
python3 tests/check_phone_storage.py "$fd" --a05-emulator "$emu" --report local/sintetico.json
python3 tests/check_phone_storage.py "$fd" local/board.dtb --a05-emulator "$emu" --report local/fabrica.json
```

Para DEBUG, quitar `--release` y usar `DEBUG_GCC`. El segundo comando de pruebas prepara un traspaso simulado a partir del árbol de fábrica con el overlay 0. Para comprobar el contenido final del [TAR local](paquetes.md), sustituir la ruta del FD por la del TAR y añadir `--from-boot-tar`. El argumento `--case ok --capture local/virtual.png` guarda la salida del caso nominal en EL1. Todas las capacidades, modos y cifras de una captura virtual son simulados.

La [matriz de pruebas](results/qemu-storage.json) cubre 60 casos por combinación de EL y árbol, en DEBUG, RELEASE y RELEASE extraído del TAR. Se comprueba la salida de píxeles incluyendo las zonas que deben quedar intactas. Hubo 60 recorridos completos, 516 paradas previstas y 144 rechazos tempranos. Cada recorrido completo ejecutó una consulta EXT_CSD, cuatro lecturas de metadatos y 401 lecturas en la ventana de prueba. El modelo no reproduce el reloj, el estado real de LK ni los tiempos del medio.

Para probar DMA, usar `--emmc-dma` en vez de `--emmc-read`. La imagen se genera en `Build/GalaxyA05-EmmcDma/RELEASE_GCC/FV/GALAXY_A05_EMMC_DMA.fd`. El lector de TAR exige `--from-boot-tar --profile emmc-dma`. La [matriz DMA](results/qemu-storage-dma.json) cubre 87 casos por combinación de EL, árbol y formato. Hubo 60 recorridos completos, 768 paradas previstas y 216 rechazos tempranos. La diferencia entre las 400 solicitudes cronometradas y las 418 órdenes de lectura en la ventana se debe a las dos lecturas de referencia y a la división de las 16 solicitudes grandes. De las 418 órdenes, 417 usaron DMA.

La variante `--emmc-clock` genera `Build/GalaxyA05-EmmcClock/RELEASE_GCC/FV/GALAXY_A05_EMMC_CLOCK.fd`. Para leer el TAR usar `--from-boot-tar --profile emmc-clock`. La [matriz de reloj](results/qemu-storage-clock.json) contiene 126 casos por combinación, 1512 ejecuciones en total. Hubo 108 recorridos completos, 1056 paradas previstas y 348 rechazos antes de acceder al host. El contador de escrituras corresponde a registros volátiles de MSDC0. Las tres variantes prohíben escribir sectores de la tarjeta.

Con `--case gated` el emulador presenta `0x00300081`. La marca 7 se detiene y la 8 solicita una vez la salida, completa la ronda y la apaga. Con `--case off`, ambas se detienen antes de emitir CMD8. También se inyectaron cambios de configuración, pérdida de estabilidad, salida atascada, host ocupado y fallos de DMA. El monitor de QEMU recorre las tablas de traducción del invitado y verifica los permisos de las tres páginas de dispositivo y los límites sin mapear. Los relojes, los datos y los tiempos del emulador son simulados.

Los archivos locales de esta prueba se identifican por su SHA-256 en cada matriz. Para contrastar las secciones de código de una recompilación, se puede ejecutar `python3 tools/check_dxe_code.py RUTA_AL_FD --profile emmc-dma --reference docs/results/emmc-dma-code.json` o sustituir `emmc-dma` por `emmc-read` en ambos argumentos. Se conservan las huellas de las siete secciones de código de [DMA](results/emmc-dma-code.json), [PIO](results/emmc-read-code.json) y [reloj](results/emmc-clock-code.json). Para comprobar un paquete se debe comparar también el FD completo con el que se probó.

La implementación es propia. Las referencias de registros son [Linux v6.6](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c), [U-Boot v2025.01](https://github.com/u-boot/u-boot/blob/v2025.01/drivers/mmc/mtk-sd.c) y las [estructuras de eMMC de TianoCore](https://github.com/tianocore/edk2/blob/2970e5699ba6267f3384ffab20f96647578aebc8/MdePkg/Include/IndustryStandard/Emmc.h). Las versiones y huellas se documentan en [sources.lock.json](../sources.lock.json).

**Riesgo físico.** Instalar el diagnóstico en este teléfono implica sustituir temporalmente `boot`. Incluso con una copia original verificada existe riesgo de bucle de arranque y pérdida de datos. El modo de solo lectura se refiere al código de almacenamiento una vez iniciado el diagnóstico. Los comandos anteriores no instalan nada en el móvil.
