# Windows ARM64 con MSDC como único disco virtual

El 1 de enero de 2027 UTC, Windows 11 Pro ARM64 llegó a la selección de país en QEMU desde NTFS a través del [miniport de laboratorio](../Windows/A05Msdc/Miniport.c). En el [ensayo anterior](windows-arm64.md) hacía falta un disco USB virtual después de UEFI. Aquí el invitado solo vio el dispositivo ACPI sintético de almacenamiento. En la primera instalación el reinicio produjo una pantalla azul. Una copia del disco en ese estado llegó a la selección de país. Después de otro intento con un fallo de temporizador, una tercera instalación partió de la imagen preparada sin cambios de sesiones anteriores y completó la primera fase y el reinicio sin reintentos.

El resultado se limita a QEMU. No se completó la configuración de usuario ni se probó el escritorio. El controlador comprueba una identidad de laboratorio y carece de soporte para el host físico de MediaTek. Los resultados del SM-A055M se documentan por separado en [P16](reapertura-emmc.md) y [P17](respaldo-gpt.md).

## Qué cambia al salir de UEFI

1. EDK II lee la eMMC simulada en PIO, comprueba el medio y carga el gestor de arranque ARM64. Un evento de salida registra los contadores de firmware. El modelo cambia su identificación y reinicia los contadores de E/S al entregar el host.
2. Windows descubre un [miniport virtual Storport](https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/initialization-of-storage-virtual-miniport-drivers) de una sola unidad. El adaptador exige un recurso de 4 KiB en `0x0BA00000` y la etiqueta específica del modelo. La cola admite una operación en curso y transferencias de hasta 64 KiB. La ruta inicial atiende las peticiones SCSI por PIO síncrono. La variante 0.2.2.0 usa DMA para las lecturas posteriores a la apertura y conserva las escrituras PIO. Ambas consultan el estado por sondeo.
3. [A05Open](../Windows/A05Msdc/Msdc.c) valida EXT_CSD, el MBR protector, las dos cabeceras GPT y ambos juegos de 128 entradas. Exige la plantilla de disco de prueba. [El lector compartido](../A05Pkg/Include/Library/A05PioRead.h) espera la terminación completa antes de entregar los datos. El código de Windows no acepta la GPT física observada en P17.
4. [Scsi.c](../Windows/A05Msdc/Scsi.c) traduce capacidad, identificación, estado, lecturas y errores. La variante predeterminada `LABM0001` es de solo lectura. `LABM0002` requiere otro binario, otra identificación y una [capa desechable](../Windows/A05Msdc/Cow/Overlay.inc) en el emulador. El modelo vuelve a comprobar los límites, relee cada escritura y atiende el vaciado explícito. El token de laboratorio y el registro de vaciado son interfaces sintéticas.

| Región del modelo LABM0002 | LBA inicial | LBA final incluido | Escritura en la capa temporal |
| --- | ---: | ---: | --- |
| ESP de 260 MiB | 2048 | 534527 | Sí |
| MSR de 16 MiB | 534528 | 567295 | Bloqueada |
| NTFS de 24 GiB | 567296 | 50898943 | Sí |
| Resto, incluidas ambas GPT | | | Bloqueada |

Cada comando de escritura debe quedar enteramente dentro de una sola región permitida. Los identificadores son los del disco sintético de laboratorio. Esta distribución no describe espacio disponible en el teléfono.

## Evidencia del invitado

[Contadores y auditoría de imágenes](results/qemu-windows-msdc.json). En WinPE ARM64 26100.1, el controlador de solo lectura mostró un disco GPT de 58 GiB. [Probe.exe](../Windows/A05Msdc/Probe.c) terminó con código 0. Verificó un patrón de 640 KiB de lecturas, 8 secuenciales de 64 KiB y 32 dispersas de 4 KiB, las firmas en ambos extremos, la ESP, una zona a cero y la protección de escritura. El control con un CRC de transporte erróneo al leer la cabecera final no publicó el disco. El dispositivo mostró código 10 y la sonda terminó con código 2.

| Traza del modelo de escritura | Lectura UEFI en bytes | Lectura en Windows en bytes | Escritura en Windows en bytes | Observación |
| --- | ---: | ---: | ---: | --- |
| `first_setup` | 52 665 344 | 2 475 151 872 | 1 766 355 968 | Windows solicitó reinicio, cuatro vaciados registrados |
| `restart_3b` | 48 448 512 | 969 694 208 | 43 034 624 | [SYSTEM_SERVICE_EXCEPTION](https://learn.microsoft.com/en-us/windows-hardware/drivers/debugger/bug-check-0x3b--system-service-exception) con estado 0xC0000005 |
| `resume_to_oobe` | 50 751 488 | 1 711 341 056 | 222 047 744 | Selección de país en una copia del disco anterior |
| `write_timeout` | 52 665 344 | 1 545 715 200 | 1 398 046 208 | Otra instalación limpia, parada por temporizador |
| `clean_setup` | 52 665 344 | 2 485 423 104 | 1 763 684 352 | Tercera instalación, reinicio solicitado y cuatro vaciados |
| `clean_restart` | 48 448 512 | 1 723 564 032 | 208 899 584 | Selección de país después del primer reinicio |
| `timed_setup` | 52 665 856 | 2 483 429 376 | 1 709 737 984 | 0.2.1.0, reinicio solicitado y cuatro vaciados |
| `timed_restart` | 48 449 024 | 1 712 116 224 | 206 501 888 | Selección de país con diagnóstico del temporizador |
| `dma_setup` | 52 669 952 | 2 490 562 048 | 1 721 369 600 | 0.2.2.0, reinicio solicitado y cuatro vaciados |
| `dma_restart` | 48 453 120 | 1 716 652 544 | 208 923 136 | Selección de país con lecturas DMA y escrituras PIO |

Las columnas de Windows son los últimos contadores registrados por eventos. Pueden quedar operaciones posteriores. Se pausó la VM con la interfaz inactiva en la pantalla de región. En `resume_to_oobe` se observaron 85 515 comandos, 1 712 246 272 bytes leídos y 14 970 órdenes de escritura. En `clean_restart` se observaron 83 550 comandos, 1 725 215 232 bytes leídos y 14 427 órdenes de escritura. Las cifras no miden rendimiento físico. Los registros de E/S no demuestran por sí mismos qué se veía en pantalla. Esa observación se hizo localmente.

En `clean_setup` y `clean_restart` se alojó la capa temporal de cambios del anfitrión en tmpfs. Se mantuvieron la misma base, el controlador, el emulador, el firmware y los ocho núcleos virtuales. La VM se cerró al solicitar el reinicio y se lanzó por segunda vez sobre la misma capa. El resultado muestra que la secuencia puede completarse, pero esta ejecución por sí sola no permite atribuir el fallo anterior al soporte de la capa ni dar por resuelta la estabilidad. No se seleccionó ningún país.

En una instalación nueva con la versión 0.2.1.0 se mantuvo el mismo límite de espera. La placa virtual llegó a la selección de país al primer reinicio sin registrar un fallo del temporizador. En la pausa de `timed_restart`, el contador del dispositivo mostró 83 844 comandos, 1 722 670 592 bytes leídos, 14 796 escrituras y cero errores. No se eligió un país. Se guardó una copia cerrada de la capa de ejecución en cada etapa. Las cifras de la auditoría del segundo arranque son acumuladas. Ninguna de las dos copias aportó clústeres fuera de ESP y NTFS. Esta ejecución no permite establecer la causa del fallo anterior.

El fallo 0x3B se observó durante una asignación de memoria en el núcleo. No se ha determinado su causa. En el ensayo `write_timeout`, el controlador indicó `A05_TIMER` en WRITE(10) de ocho sectores. En la captura posterior, la FIFO estaba vacía y el registro de eventos marcaba `0x1108`. Las siguientes solicitudes devolvieron error sin incrementar los contadores de tarjeta. El registro tardío no establece qué condición vio el controlador al vencer el plazo. Hay que distinguir un fallo de la [consulta del contador](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/storport/nf-storport-storportqueryperformancecounter), una lectura regresiva, el vencimiento del plazo de un segundo y el agotamiento del bucle de sondeo. La ejecución fallida se conserva como evidencia negativa.

[La compilación opcional 0.2.1.0](temporizador-msdc.md) registra la causa exacta y el progreso al detenerse. Las pruebas con reloj simulado comprobaron que la imagen temporal puede contener la escritura completa aunque la solicitud termine con error. [24 casos verificados en QEMU](results/qemu-msdc-timer.json).

La [auditoría de los discos virtuales cerrados](auditoria-disco-virtual.md) comprueba la base, ambos extremos de la GPT, la MSR, la copia del sector de arranque NTFS y dos marcas que delimitan 34 786 MiB libres dentro del modelo. Las capas solo aportaron clústeres en ESP y NTFS. En los ensayos originales con el controlador sin traza de temporizador, la primera fase y el reinicio usaron el mismo disco sin conservar una copia cerrada intermedia.

## Pruebas sin medios de Microsoft

La [prueba de la placa virtual](placa-windows-qemu.md) reconstruye el firmware y ejecuta una aplicación EFI propia en una ESP temporal para comprobar el relevo real en `ExitBootServices` y el paso a las lecturas SCSI.

Desde la raíz, con Python 3.11 o posterior y compilador C17, la prueba nativa cubre las 256 operaciones posibles del primer byte de CDB, límites de acceso, respuestas tardías, errores y peticiones incompatibles. Se ejecutó bajo ASan y UBSan y se repitió en AArch64 emulado. La prueba de trazas valida contadores publicados, errores y casos negativos sin tocar ningún disco físico.

```bash
A05_CC='clang-19 -fsanitize=address,undefined -fno-sanitize-recover=all' python3 tests/test_windows_msdc.py
A05_CC='aarch64-linux-gnu-gcc -static' A05_RUNNER=qemu-aarch64 python3 tests/test_windows_msdc.py
python3 tests/test_windows_msdc_trace.py
```

Para ejecutar directamente el transporte y las CDB en AArch64 se necesitan GCC cruzado, las dependencias de [QEMU 10.0.13](emmc.md#repetir-en-la-pc), `qemu-img` y `qemu-io`. Usar dos subdirectorios nuevos. El script crea los discos de prueba en su propio directorio temporal. El invitado mínimo simula el cambio de propietario de la tarjeta. No carga Windows ni ejecuta callbacks de Storport.

```bash
ws=$(mktemp -d)
python3 tools/build_virt_gic.py "$QEMU_ARCHIVE" --workspace "$ws/ro" --windows-model readonly --jobs 5
python3 tools/build_virt_gic.py "$QEMU_ARCHIVE" --workspace "$ws/cow" --windows-model overlay --jobs 5
python3 tests/run_windows_handoff.py --readonly "$ws/ro/build/qemu-system-aarch64" \
  --overlay "$ws/cow/build/qemu-system-aarch64"
```

Se verificaron 8 casos de lectura y 11 de la capa temporal. El caso positivo de escritura comprobó 132 096 bytes en cuatro transferencias y cinco vaciados. Se comparó el disco resultante con la imagen esperada y se verificó que la base permaneciera idéntica.

## Lectura por DMA en el modelo virtual

La variante [0.2.2.0](dma-windows.md) conserva los seis comandos de apertura en PIO y utiliza descriptores MSDC para las lecturas posteriores. Requiere otro modelo de QEMU con una identidad propia. La prueba incluye una comparación directa con el constructor de listas de EDK II, un relevo real de UEFI con un invitado sintético y cinco paradas por fallos inyectados.

En una instalación limpia de Windows 11 ARM64 con esta variante se registraron 84 914 lecturas DMA en la primera fase y 68 927 hasta el último evento del reinicio. En la pantalla de región, el motor quedó inactivo y se confirmaron 83 710 comandos sin errores. [Resultados y validación de registros](dma-windows.md#arranque-de-windows-11-arm64-con-la-versión-0220).

## Compilación del miniport ARM64

En Windows se usaron `clang-cl` y `lld-link` 22.1.4, WDK ARM64, SDK CPP y bibliotecas SDK CPP ARM64 10.0.26100.6584 con cabeceras 10.0.26100.0. Los directorios de salida deben ser nuevos. El script genera archivos sin firmar, sin instalar controladores ni cambiar certificados del equipo.

```powershell
$kit = @{ WdkRoot = $env:WDK_ROOT; SdkRoot = $env:SDK_ROOT }
.\Windows\A05Msdc\Build.ps1 @kit -Fixture ReadOnly -OutDir .\build\windows\readonly
.\Windows\A05Msdc\Build.ps1 @kit -Fixture Overlay -OutDir .\build\windows\overlay
```

Los ensayos completos necesitaron medios ARM64 locales, una imagen preparada con un [controlador firmado para pruebas](https://learn.microsoft.com/en-us/windows-hardware/drivers/install/how-to-install-test-signed-driver-for-setup-and-boot) y firmware de la placa virtual. El repositorio no distribuye discos, binarios de Microsoft, claves, certificados, fotografías ni imágenes para flashear el teléfono.

Para validar trazas privadas, [el resumidor](../tests/summarize_windows_msdc.py) procesa `args.json`, `uart.log` y `error.log` de una ejecución. Admite `counters.json` de una pausa inactiva y `audit.json` de la imagen cerrada. El parámetro `--expect-write-timeout` exige el registro específico de la parada y `timeout.json`. Un fallo del temporizador nunca se acepta como éxito de arranque.
