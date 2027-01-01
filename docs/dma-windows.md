# Lectura por DMA desde el adaptador ARM64 de laboratorio

La opción `-ReadDma` del [miniport de Windows](controlador-windows.md) introduce un receptor de descriptores MSDC solo en QEMU. Hace falta el modelo `dma`, con su propia identidad tras `ExitBootServices`. El adaptador utiliza el mismo dispositivo ACPI sintético `LABM0002` de la [placa de prueba](placa-windows-qemu.md). La variante de solo lectura y las dos variantes PIO conservan sus binarios originales.

## Relevo del controlador

1. EDK II arranca en PIO. Solo al salir de UEFI el dispositivo cambia de `0x41303557` a `0x41305744`. El nuevo controlador comprueba el recurso de laboratorio en `0x0BA00000`. Nunca se enlaza a la dirección MSDC0 del A05.
2. El adaptador de [Storport](../Windows/A05Msdc/Cow/StorportDma.inc) solicita una [asignación contigua no paginada](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/storport/nf-storport-storportallocatecontiguousmemoryspecifycachenode) de 19 páginas de 4096 bytes. Solicita memoria sin caché dentro de los primeros 4 GiB de direcciones. Comprueba la [dirección para el dispositivo](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/storport/nf-storport-storportgetphysicaladdress) en cada página y el último byte. No pasa al emulador punteros de la solicitud SCSI.
3. Se mantienen los seis comandos PIO de apertura. Se verifican EXT_CSD, MBR protector, las dos cabeceras GPT, las dos tablas y la disposición exacta de la plantilla virtual. Solo después de una apertura válida el emulador acepta iniciar DMA.
4. El [receptor](../Windows/A05Msdc/Cow/ReadDma.inc) prepara un GPD, un segundo GPD libre que termina la lista y uno o dos BD de hasta 32 KiB cada uno. Emite CMD17 o CMD18 con AutoCMD23. Espera las respuestas antes de iniciar el motor. Ante un error de transferencia exige la parada del motor y deja la tarjeta fuera de servicio. Si no confirma la parada, retiene la asignación.
5. El [modelo](../tests/fixtures/a05-lab-dma.inc) comprueba que las 19 páginas pertenecen a la RAM principal del invitado y fija la dirección de la primera transferencia. Calcula todos los destinos a partir de esa región. Rechaza cambios de dirección, enlaces, tamaño, suma de comprobación o propiedad de los descriptores. Los datos se depositan a partir del desplazamiento 8192. Se reservan marcas de 128 bytes antes y después de cada transferencia.
6. El controlador examina los eventos, la propiedad de la lista, los descriptores completos y las marcas. Restaura el modo PIO antes de entregar los datos al solicitante. Las escrituras siguen la ruta PIO preexistente y solo se aceptan en la ESP y NTFS de una imagen desechable. No hay transmisión por DMA.

El modelo simplifica el controlador de MediaTek. La entrega de los datos es síncrona. Los campos de estado y las interrupciones aceptados son un contrato del emulador. Las marcas detectan algunos errores de longitud y no certifican todo el contenido. Una coincidencia casual con un marcador de ocho bytes también puede detener la lectura. Quedan fuera de esta prueba la asignación del bus real, la coherencia de caché en el teléfono, la alimentación, las interrupciones físicas y el rendimiento de la memoria flash.

## Evidencia sin medios de Windows

El [ensayo de formato](../tests/CompareMsdcDma.c) compara byte a byte las imágenes de lista del controlador de Windows y de las funciones `Describe` y `FillList` de [MsdcDma.c](../A05Pkg/Drivers/A05Dxe/MsdcDma.c) para las 128 longitudes de 512 bytes a 64 KiB. Se invoca solo el constructor de la lista. El perfil físico limita por separado los tamaños y destinos de las solicitudes.

El [ensayo en memoria](../tests/ReplayWindowsDma.c) completó 768 lecturas válidas y 866 pruebas negativas, entre ellas una inversión por cada uno de los 768 bits de la lista de 96 bytes. Se repitió con AddressSanitizer y UndefinedBehaviorSanitizer en el anfitrión y con el ejecutable estático AArch64 en `qemu-aarch64`. En ambos casos se ejecutaron 82 830 645 comprobaciones.

Se arrancó seis veces la misma imagen de EDK II con ocho núcleos virtuales y una aplicación EFI sintética. El [invitado](../tests/WindowsDmaGuest.inc) usa páginas asignadas antes de abandonar UEFI en lugar de Storport. Los contadores de E/S se contrastan con el dispositivo y con la imagen esperada del disco cerrado.

| Ensayo tras la apertura | Resultado |
| --- | --- |
| Lecturas, escritura PIO en NTFS y relectura | 4 lecturas DMA, 132 096 bytes, 2 listas de dos BD. Una escritura de 65 536 bytes y 2 vaciados. Copia de ejecución idéntica a la prevista |
| Error de CRC de datos | La primera solicitud falla sin devolver datos al cliente |
| Faltan los 8 bytes finales | Se detecta la marca sin sobrescribir |
| Se altera un byte tras el búfer | La comprobación de la guarda rechaza el contenido |
| El GPD sigue en poder del dispositivo | Se rechaza la transferencia |
| El motor permanece activo tras STOP | Se conserva la asignación y se rechazan las solicitudes posteriores |

En los cinco casos negativos se conservaron los 65 536 bytes originales del búfer SCSI. No se emitió otro comando a la tarjeta y el disco coincidió con la base. Cada caso empieza con una imagen nueva.

## Arranque de Windows 11 ARM64 con la versión 0.2.2.0

Una instalación limpia en la placa virtual de ocho núcleos solicitó el reinicio. Al volver a arrancar desde la misma capa de disco, apareció la pantalla de selección de país. Se pausó el invitado sin continuar la configuración. El único disco de arranque usó MSDC antes y después de la entrega del controlador.

| Último evento de Windows | Lecturas DMA | Con dos BD | Bytes por DMA | Escrituras PIO | Vaciados | Errores |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Primera fase | 84 914 | 33 197 | 2 490 527 744 | 153 240 | 4 | 0 |
| Reinicio | 68 927 | 16 902 | 1 716 618 240 | 14 336 | 1 | 0 |

Los [contadores publicados](results/qemu-windows-msdc.json) incluyen además los 34 304 bytes PIO de apertura de cada fase. Las filas corresponden al último evento registrado, que puede ser anterior a la pausa. En la pantalla de región se leyeron 83 710 comandos acumulados, 1 717 970 944 bytes recibidos y 14 709 solicitudes de escritura. El registro de configuración había vuelto a PIO. Dos muestras coincidieron en el contador y en los registros de estado, control, descriptor, interrupciones y FIFO, todos estos últimos a cero. Se comprobó el cierre de cada capa con la [auditoría de disco](auditoria-disco-virtual.md).

Las cifras describen volúmenes de datos de una ejecución. El emulador no reproduce los tiempos de la eMMC del A05. La prueba tampoco establece la causa de los [fallos observados en versiones previas](controlador-windows.md#evidencia-del-invitado).

## Repetición

Usar las herramientas y el firmware `overlay` de la [placa virtual](placa-windows-qemu.md#reproducir-sin-una-iso). La compilación de QEMU requiere un directorio de trabajo nuevo. El programa de ensayo construye sus propios discos dispersos en un directorio temporal.

```sh
set -eu
work=$(mktemp -d)
python3 tools/build_virt_gic.py "$QEMU_ARCHIVE" --workspace "$work/dma" --windows-model dma --jobs 4
python3 tests/run_windows_dma.py --edk2 "$EDK2" --firmware "$FD_OVERLAY" \
  --emulator "$work/dma/build/qemu-system-aarch64"
A05_CC='clang -fsanitize=address,undefined -fno-sanitize-recover=all' python3 tests/test_windows_dma.py
A05_CC='aarch64-linux-gnu-gcc -static' A05_RUNNER=qemu-aarch64 python3 tests/test_windows_dma.py
```

Con las [dependencias del WDK y el SDK](controlador-windows.md#compilación-del-miniport-arm64) puede compilarse la variante 0.2.2.0 sin instalarla en el anfitrión.

```powershell
.\Windows\A05Msdc\Build.ps1 -Fixture Overlay -TraceTimer -ReadDma -WdkRoot $env:WDK_ROOT -SdkRoot $env:SDK_ROOT -OutDir .\build\windows\dma
```

El SHA-256 del binario ARM64 sin firmar fue `0faeee073c34a10559ef1f9b590a3f5305d46145d311b832906e443296597df5`. En las trazas del invitado, `python3 tests/summarize_windows_msdc.py --expect-read-dma "$EJECUCION"` exige que coincidan todos los pares de eventos de DMA y del modelo de almacenamiento. Se validan las cantidades de lecturas de uno y dos descriptores y las cotas de bytes de cada intervalo. Las mediciones de rendimiento y la GPT del A05 físico se tratan por separado en [P15](reloj-emmc.md) y [P18](relectura-gpt.md).

### Comprobar el final del reinicio

El [lector de contadores](../tests/capture_msdc_idle.py) espera el invitado ya pausado en QEMU, con un socket QMP local y los tres registros privados de la [ejecución](controlador-windows.md#compilación-del-miniport-arm64). Comprueba la ruta del socket en los argumentos del emulador y la identidad del dispositivo antes de leer los demás registros. Evita el puerto que extrae datos de la FIFO. No pausa ni reanuda la VM.

```sh
python3 tests/capture_msdc_idle.py "$EJECUCION" --qmp "$SOCKET_QMP"
python3 tests/summarize_windows_msdc.py "$EJECUCION" --expect-read-dma
```

Se crean `counters.json` y `dma-idle.json` sin sobrescribir archivos. En el ensayo documentado se tomaron los contadores y los registros DMA en dos pasos durante la misma pausa. La herramienta repite ahora ambas lecturas juntas. El resumidor rechaza una muestra de contadores DMA en reposo que carezca de la comprobación del motor o use otro número de comandos. La primera fase terminó al solicitar reinicio y carece de una muestra de registros en reposo.
