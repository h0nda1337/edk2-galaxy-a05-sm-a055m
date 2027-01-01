# Prueba del relevo de almacenamiento en una placa virtual ARM64

El objetivo es que UEFI lea la partición de arranque por MSDC y entregue la tarjeta al código de almacenamiento del invitado. Hay dos pruebas independientes que usan el mismo firmware.

* [Windows 11 y WinPE en QEMU](controlador-windows.md) emplean imágenes locales, ACPI, Plug and Play y el miniport Storport. Los medios de Microsoft y los certificados de prueba quedan fuera del repositorio.
* [La prueba sintética](../tests/run_windows_board.py) necesita una aplicación EFI propia y un disco temporal generado desde cero. Ejecuta la ruta de EDK II hasta `ExitBootServices`, la devolución de llamada del firmware y los módulos portables [Msdc.c](../Windows/A05Msdc/Msdc.c) y [Scsi.c](../Windows/A05Msdc/Scsi.c). Sirve para separar un problema en el relevo de un problema en el sistema operativo.

Ambos ensayos usan exclusivamente una máquina virtual. El [firmware](../Windows/VirtualBoard/WinLab.c) se prepara en una copia privada de A05Pkg. Conserva el perfil `qemu-linux` de laboratorio y añade módulos que el empaquetador de diagnósticos físicos rechaza. No es una imagen para el teléfono.

## Qué representa la placa

El [generador de tablas](../tools/windows_virtual_acpi.py) comprueba la huella del DTB de referencia local. Lee las afinidades, los tipos de núcleo, los registros del GIC, el método PSCI y las interrupciones. La máquina ejecuta ocho Cortex-A55. El A05 tiene seis A55 y dos A75. No se emulan su gestión de energía, las señales de eMMC ni el ajuste del enlace.

| Tabla | Datos verificados |
| --- | --- |
| MADT | Revisión 5, ocho estructuras GICC de 80 bytes, MPIDR de 0x000 a 0x700 en pasos de 0x100, GICv3 en 0x0C000000 y 0x0C040000 |
| GTDT | Interrupciones 29, 30, 27 y 26. El firmware comprueba por separado que el contador trabaja a 13 MHz |
| FADT | ACPI de hardware reducido y llamadas SMC a PSCI. AcpiTableDxe completa el puntero a DSDT y actualiza la suma |
| DSDT | Ocho procesadores ACPI0007 y un único dispositivo de almacenamiento en 0x0BA00000. LABM0001 es de lectura y LABM0002 solo escribe en la capa virtual. La DSDT no expone PCI |

Las estructuras GICC siguen el [formato MADT de ACPI 6.4](https://uefi.org/htmlspecs/ACPI_Spec_6_4_html/05_ACPI_Software_Programming_Model/ACPI_Software_Programming_Model.html). La ventana de almacenamiento y ambos identificadores son exclusivos del laboratorio. El árbol de la máquina virtual conserva la descripción de su bus PCI para validar la configuración de QEMU antes de instalar ACPI.

## Reproducir sin una ISO

Se probaron en Debian un compilador cruzado GCC 14.2, Clang y LLD 19, iASL 20250404, Python 3.13, dtc con fdtget, fdtput y fdtoverlay, mtools, qemu-img y qemu-io. Usar las [dependencias de QEMU](emmc.md#repetir-en-la-pc) y el entorno de EDK II de este repositorio. Se necesitan un checkout limpio de EDK II con BaseTools compilado, el archivo fuente de QEMU 10.0.13 y el DTB local de referencia. La huella exigida para el DTB es `1d516a1d2e887fa6a72bf44f1fab9fa4d317964cc8b67287fd431f628bc3885e`. Las pruebas unitarias del primer comando también funcionan sin ese archivo. Las que requieren iASL o dtc se omiten si faltan esas herramientas.

Con `EDK2`, `QEMU_ARCHIVE` y `STOCK` definidos, desde la raíz del repositorio y en Bash, usar directorios nuevos.

```bash
python3 -B tests/test_windows_board.py
ws=$(mktemp -d)
for model in readonly overlay; do
  python3 -B tools/build_virt_gic.py "$QEMU_ARCHIVE" \
    --workspace "$ws/emu-$model" --windows-model "$model" --jobs 5
  python3 -B tools/build_windows_board.py --board "$STOCK/board.dtb" \
    --edk2 "$EDK2" --workspace "$ws/fw-$model" --model "$model" --jobs 5
done
fdpath=build/Build/A05WinLab/RELEASE_GCC/FV/A05_WIN_LAB.fd
ro="$ws/fw-readonly/$fdpath"
cow="$ws/fw-overlay/$fdpath"
python3 -B tools/check_windows_board.py --readonly "$ro" --overlay "$cow" \
  --reference docs/results/windows-virtual-board.json
python3 -B tests/run_windows_board.py --edk2 "$EDK2" \
  --readonly "$ws/emu-readonly/build/qemu-system-aarch64" \
  --overlay "$ws/emu-overlay/build/qemu-system-aarch64" \
  --readonly-fd "$ro" --overlay-fd "$cow"
```

El [verificador](../tools/check_windows_board.py) compara con el [registro de los ensayos](results/windows-virtual-board.json) las 33 secciones de código de cada variante y las cuatro plantillas ACPI. Muestra la huella de cada FD reconstruido por separado. Esa huella completa puede variar aunque coincidan las secciones ejecutables y las tablas. Al comparar los dos perfiles entre sí cambian el código de A05Bds, la plantilla DSDT y el valor inicial del reloj virtual de RealTimeClock. Para conservar la comparación con las ejecuciones originales el script usa `SOURCE_DATE_EPOCH` 1788134400 en lectura y 1798761600 en la variante de escritura.

## Qué comprueba la aplicación de prueba

El script genera una ESP FAT32, las dos tablas GPT, datos conocidos y, en la variante de escritura, una cabecera de volumen de prueba y dos marcas exteriores. Solo existe un sector que imita el inicio de NTFS. La aplicación [WindowsBoardGuest.c](../tests/WindowsBoardGuest.c) ocupa la ruta que espera el firmware. El resto de los archivos se rellena con ceros para cumplir las comprobaciones de tamaño. El rótulo de arranque del firmware identifica la ruta elegida. La evidencia de esta ejecución es el resultado `SYNTHETIC PASS` del programa propio.

1. La aplicación intenta abrir el controlador antes del relevo y exige que el número de comandos permanezca constante. Obtiene el mapa de memoria y llama a `ExitBootServices`. Solo la devolución de llamada de [LabCard](../Windows/VirtualBoard/LabCard.inc) puede transferir la tarjeta.
2. Después del relevo comprueba la identidad virtual y la reapertura en seis comandos. Lee un patrón de 64 KiB a través de READ(10) y el sector de arranque de la ESP. Verifica que las órdenes fuera de rango y las escrituras protegidas se rechazan antes de alcanzar la tarjeta.
3. En LABM0001 se exige protección de escritura. Se repite el arranque con un error de CRC al leer el último sector después del relevo. La tarjeta debe quedar cerrada incluso ante nuevas solicitudes.
4. En LABM0002 se escribe un único patrón de 64 KiB en el sector 601088 de la capa temporal, se vacía y se relee. El anfitrión compara el disco virtual completo con una segunda capa que contiene únicamente ese cambio. También vuelve a calcular la huella de la base en ambas variantes.

En los cinco arranques de control, la ruta de lectura registró 66 comandos y 3 300 864 bytes antes del relevo. La ruta con capa virtual registró 72 y 2 786 816 bytes. Los registros del modelo coincidieron con los contadores de EDK II. Se comprobó además que tanto un CRC incorrecto en la cabecera final durante UEFI como una marca exterior alterada detienen la ejecución antes de iniciar la aplicación. La prueba coteja las lecturas antes del relevo con los datos del emulador y valida la secuencia de eventos posterior completa.

El programa no ejecuta el gestor de arranque de Microsoft, el núcleo de Windows ni los callbacks de Storport. El resultado comprueba la transición en la placa virtual. Sigue pendiente validar esa transición en el A05.
