# Galaxy A05 SM-A055M EDK II UEFI

Port experimental AARCH64 de EDK II para el Samsung Galaxy A05 SM-A055M (a05m), sin BootShim.

**EDK II llegó a DXE en un SM-A055M real.** En el [ensayo físico del 30 de diciembre de 2026](docs/hardware.md) el panel mostró una franja de SEC, dos tras activar la MMU y cuatro del controlador `A05Dxe`. Se restauró el `boot` original y ADB confirmó el regreso a Android. El diagnóstico físico usa 64 MiB para DXE y se detiene ahí. [Mediciones de las franjas](docs/results/a05-dxe-bands.json) · [Identidad del código probado](docs/results/a05-dxe-code.json)

**[P18 completó las 43 operaciones de lectura en el A05](docs/relectura-gpt.md#resultado-en-el-a05-físico).** Las tres copias de 16 KiB son idénticas y coinciden las 50 entradas usadas. El CRC del respaldo falla en las tres. El diagnóstico se detuvo sin modificar la GPT. [Registro físico](docs/results/a05-rescan-hardware.json) · [Pruebas en QEMU](docs/results/qemu-storage-rescan.json)

**[P17 verificó la GPT primaria y 64 KiB de referencia en el A05](docs/respaldo-gpt.md#resultado-físico-del-1-de-enero-de-2027-utc).** El CRC de la cabecera de respaldo es válido. El de sus 16 KiB de entradas falló en la primera lectura. El diagnóstico se detuvo en R6. Se restauró `boot` y se verificó One UI por ADB. [Registro físico](docs/results/a05-tail-hardware.json) · [Simulación independiente](docs/results/qemu-storage-tail.json)

**[P16 retomó la eMMC física tras cerrar DMA](docs/reapertura-emmc.md).** El segundo lector verificó la GPT primaria y la cabecera de respaldo. La comparación de geometría se detuvo en `R4`. Se restauró el arranque original y ADB confirmó One UI. Este perfil no mide velocidad.

**[P15 midió la eMMC del A05 por DMA](docs/hardware-emmc.md#p15-en-el-teléfono) el 31 de diciembre de 2026 UTC.** DXE validó la GPT primaria, comparó 33 MiB antes de medir y verificó 99 MiB cronometrados. Se restauró `boot` y ADB confirmó el arranque de Android `A055MUBUGDZB2`.

| Lectura a QD1 | P15 (MB/s) | Meta de One UI (MB/s) | p50 / p95 de P15 (µs) | Cumple las tres metas |
| --- | ---: | ---: | ---: | --- |
| 1 MiB secuencial | 84,108 | 289,478 | 12 431,308 / 12 719,000 | No |
| 128 KiB secuencial | 83,268 | 215,914 | 1569,616 / 1570,154 | No |
| 4 KiB aleatoria | 27,428 | 21,344 | 130,154 / 186,770 | Sí |

Las [metas cortas](docs/almacenamiento.md#referencia-para-la-prueba-corta-de-edk-ii) usan un archivo F2FS de One UI. P15 lee directamente una zona de `super` que también se midió con el [control en EROFS](docs/control-sistema.md). Son medianas de tres rondas. EDK II aún no ha medido escritura en la eMMC física.

## Evolución de la lectura

La [referencia larga de One UI](docs/almacenamiento.md) midió 285,53 MB/s en lecturas secuenciales de 1 MiB y 0,167 ms de latencia mediana en lecturas aleatorias de 4 KiB. Esas mediciones corresponden a Android en el mismo dispositivo.

Los [candidatos de lectura de eMMC](docs/emmc.md) cuentan sectores, verifican la tabla de particiones y miden lecturas de bloques en una zona limitada de `super`. En QEMU, `emmc-read` pasó [720 ensayos por PIO](docs/results/qemu-storage.json) y `emmc-dma` pasó [1044 ensayos por DMA](docs/results/qemu-storage-dma.json). En la [primera prueba física de `emmc-dma`](docs/hardware-emmc.md), DXE dibujó texto y se detuvo al comprobar el modo y el reloj de MSDC0, antes de leer sectores. Se restauró `boot` y volvió a arrancar Android. La [referencia corta de One UI](docs/almacenamiento.md#referencia-para-la-prueba-corta-de-edk-ii) permite comparar las mismas 400 solicitudes por ronda.

El [perfil `emmc-clock`](docs/hardware-emmc.md#capacidad-y-primera-lectura) obtuvo 122 142 720 sectores (58,24 GiB) por CMD8 y leyó el LBA 1 por PIO. `STOP  GPT LAYOUT` detuvo esa prueba antes de DMA. Volvió a arrancar Android con el `boot` original. Los [1512 casos de QEMU](docs/results/qemu-storage-clock.json) validan la lógica de esa versión.

El [perfil `emmc-gpt`](docs/gpt.md) agrega diagnósticos de cabecera, validación de solapamientos y tres rondas de lectura con mediana de caudal, p50 y p95. Pasó [1980 casos en QEMU](docs/results/qemu-storage-gpt.json). En una [comparación con las 50 entradas numeradas de fábrica](docs/gpt.md#comparación-de-las-marcas-8-y-9-con-las-50-entradas), 31 escenarios reprodujeron el mismo mensaje de la foto en la versión anterior. La captura de P14 identifica una longitud de cabecera superior a los 92 bytes que exigía el primer lector.

El perfil [`emmc-verify`](docs/verificacion-emmc.md) compara 33 MiB por DMA con una referencia PIO antes de cronometrar. Pasó [2136 pruebas en QEMU](docs/results/qemu-storage-verify.json). Las [reducciones en instrucciones invitadas](docs/results/qemu-dma-work.json) solo describen el trabajo de CPU en el emulador.

El perfil [`emmc-crc`](docs/muestra-emmc.md) añade una comprobación de los datos contra la imagen de fábrica de `A055MUBUGDZB2` antes de activar DMA. En los [2172 ensayos de QEMU](docs/results/qemu-storage-crc.json) detectó cambios que afectarían por igual a las dos rutas de lectura. P14 conservó esta comprobación en el teléfono.

El perfil [`emmc-system`](docs/control-sistema.md#comparación-desde-edk-ii) replica las posiciones del control EROFS de One UI y verifica los 99 MiB de las tres rondas tras cronometrar cada fila. Pasó [2256 ensayos en QEMU](docs/results/qemu-storage-system.json). Las metas de rendimiento siguen siendo las de la prueba corta sobre F2FS.

El [candidato de solo lectura `emmc-observe`](docs/observacion-emmc.md) coteja tres lecturas del LBA 1 y muestra los selectores de reloj junto con el diagnóstico GPT. Conserva la comparación de los 99 MiB y descarta las cifras si cambia el reloj observado. Pasó [2376 ensayos en QEMU](docs/results/qemu-storage-observe.json). En el [A05 físico](docs/hardware-emmc.md#p14-en-el-teléfono) completó el recorrido con `V1` y tres filas de resultados.

[P15](docs/reloj-emmc.md) añade dos lecturas del circuito de reloj en cada muestra y el tamaño exacto de la cabecera GPT. Pasó [2664 arranques en QEMU](docs/results/qemu-storage-pll.json) con resultados reproducibles. En el [teléfono](docs/hardware-emmc.md#p15-en-el-teléfono) mostró una cabecera primaria de 512 bytes y dos campos de divisor coincidentes. El modelo del reloj es compatible con unos 48 MHz en DDR52.

El [análisis del bus y las seis metas a QD1](docs/enlace-emmc.md) muestra por qué las cuatro filas secuenciales requieren HS400. El host observado al entrar en EDK II concuerda con DDR52. La [calibración de HS200 y del estrobo de HS400](docs/enlace-emmc.md#calibración-simulada-de-hs200) se prueba en QEMU con respuestas simuladas. El [ensayo completo de cambio de modo y regreso](docs/cambio-enlace.md) pasó 35 665 casos por compilación y 72 arranques de la Shell con sus controles. El [contador de tiempo de Android y los límites por operación](docs/almacenamiento.md#presupuesto-de-tiempo-por-fila) permiten comprobar la aritmética del panel. La transición a HS400 sigue pendiente en el teléfono.

La [prueba de los registros de MediaTek en la Shell](docs/registros-enlace.md) usa los campos del módulo de Samsung y el reloj calculado con P15. Verifica 529 pasos, incluidas las lecturas de vuelta a DDR52. [Resultados simulados](docs/results/qemu-msdc-timing.json) · [Campos de la placa](docs/results/a05-msdc-timing.json)

En [las trazas de One UI](docs/tiempos-bloque.md), cada operación de 1 MiB produjo dos solicitudes de 512 KiB. El [experimento de caché en QEMU](docs/dma-solapada.md) aprovecha la espera de la segunda mitad para procesar la primera. Con respuesta inmediata redujo entre 12,88 % y 39,87 % la mediana de instrucciones estimadas por llamada. Este perfil solo funciona en el laboratorio. El [temporizador de escritura en RAM](docs/consola.md#contador-de-escrituras-y-vaciado-en-ram) separa el tiempo de cada operación del vaciado y descarta las nueve filas si falla la comprobación final.

## Resultados en el emulador

**[QX1 compara dos lecturas por DMA y tres por PIO en QEMU](docs/comparacion-dma-pio.md).** Detecta cambios de un solo sector y rechaza una GPT con un CRC incorrecto incluso si las cinco lecturas coinciden. [Resultados sintéticos](docs/results/qemu-crosscheck.json).

**[QS1 verifica el lector PIO del A05 con el decodificador SCSI de Windows en QEMU](docs/lectura-scsi.md).** READ(10) y READ(16) recuperaron los mismos 64 KiB antes y después de releer la GPT. [978 ejecuciones de laboratorio](docs/results/qemu-scsi-window.json).

**[Windows 11 ARM64 llegó a la selección de país desde una instalación limpia en QEMU](docs/controlador-windows.md).** El miniport accedió a NTFS después de UEFI y superó el primer reinicio con MSDC como único disco. Se repitió con [lecturas por DMA](docs/dma-windows.md) y escrituras PIO. Al pausar el segundo arranque se contaron 83 710 comandos, cero errores y el motor DMA en reposo. En intentos anteriores hubo una pantalla azul y una parada por temporizador. [Contadores](docs/results/qemu-windows-msdc.json) · [Prueba sin Windows](docs/placa-windows-qemu.md) · [Control por USB](docs/windows-arm64.md). El arranque físico en el A05 sigue pendiente.

En [QEMU con el GIC del A05](docs/emulacion.md) se verificaron estos resultados en EL1 y EL2.

- Los [4 GiB del A05](docs/emulacion.md#cuánta-ram-tiene-el-a05) se verificaron en Android mediante ADB. El [perfil de servicios de la placa](docs/servicios.md) llega a BDS y ejecuta una aplicación EFI en una ventana de 64 MiB.
- El perfil [qemu-shell](docs/consola.md) abre la UEFI Shell 2.2. [`memmap`](docs/assets/qemu-shell-ranks.png) muestra 3605,87 MiB tras descontar reservas y 3591,79 MiB disponibles en DEBUG. El [cargador de prueba](docs/consola.md#probar-la-entrega-de-memoria-a-un-cargador) completa `ExitBootServices`. Una [prueba de escritura y lectura](docs/consola.md#probar-cada-palabra-libre) verifica los 3591,57 MiB libres del mapa final en QEMU.
- Los perfiles [qemu-linux](docs/linux.md) y [qemu-ramboot](docs/linux.md#arrancar-el-kernel-del-a05-desde-ram) arrancan el kernel original `A055MUBUGDZB2` y los dos ramdisks hasta el primer `/init` de Android. En el segundo, se verifica que el kernel y el initrd permanecen intactos en RAM. Después falla el controlador MediaTek `aee_hangdet`. En una [prueba independiente con Debian](docs/assets/qemu-linux.png), Linux recibe la pantalla EFI de 720 × 1600 y un proceso propio verifica 256 MiB de RAM.

> **Riesgo de pérdida de datos. No instalar las imágenes de laboratorio.** En la prueba física de `c390bee` no se observaron las franjas. El equipo se reinició en bucle y, tras volver a escribir el `boot.img` de fábrica, Android entró en Recovery con `fs_mgr_mount_all:M02R`. Los registros muestran después un borrado completo desde el menú de Recovery y, en otra sesión, un reinicio normal. ADB confirmó que Android volvió a arrancar. Restaurar solo `boot` no garantiza conservar los datos.

## Compilar y probar el código de diagnóstico

Requiere Git, Python 3, LLVM (clang, ld.lld, lld-link, llvm-objcopy y llvm-objdump) y QEMU para ARM y AArch64.

```sh
python tools/fetch_edk2.py
python tools/build_lab.py --edk2 vendor/edk2
```

Si el enlazador ELF de Windows falla, se puede usar `--wsl-elf-linker Debian` con LLVM instalado en esa distribución. El script compila las sondas propias y ejecuta cuatro casos en QEMU virt (AArch32 SVC y AArch64 EL1, EL2 y EL3). También genera `build/A05Bringup.efi`, una aplicación que se puede ejecutar desde un entorno UEFI AARCH64 existente.

## Fuentes

- [TianoCore EDK II](https://github.com/tianocore/edk2), revisión fijada en `sources.lock.json`.
- El [port del CPH2205 del mismo autor](https://github.com/h0nda1337/oppo-reno5-lite-cph2205-edk2-uefi/blob/f45d24d96c667ca384abc54dc34cda3de6b1b47f/docs/RECOVERY_DIAGNOSTICS.md#L70-L85) orientó la interpretación de `atag,videolfb`. Las direcciones y las comprobaciones de esta placa se obtuvieron del A05.
- Código propio del proyecto en `A05Pkg`, `tools` y `tests`. El proyecto se desarrolla sin BootShim. La procedencia de los drivers se documentará al incorporarlos.
- [Samsung Open Source Release Center](https://opensource.samsung.com/), fuente prevista para contrastar la descripción de la placa con el firmware de fábrica.

En la [prueba con 4 GiB en QEMU](docs/emulacion.md#cuánta-ram-ve-el-firmware), SEC reconoce 20 rangos que suman 3,546 GiB. El perfil de placa limita DXE a 64 MiB. El [ensayo de RAM ampliada](docs/emulacion.md#ram-ampliada-en-el-emulador) permite a la aplicación EFI usar unos 3 597 MiB en la máquina virtual. Con la Shell abierta se midieron [unos 3 592 MiB libres](docs/consola.md#cómo-interpretar-la-ram). El siguiente hito físico es llegar a BDS y verificar la ejecución de una aplicación EFI.

## Validación

- Las cuatro sondas pasaron en QEMU virt. AAVMF cargó `A05Bringup.efi` como `EFI/BOOT/BOOTAA64.EFI` en QEMU AARCH64 e imprimió `A05 UEFI bring-up: application entry reached.`
- `python tools/inventory_adb.py` reproduce el inventario de solo lectura en `config/SM-A055M-adb.json`. Android reportó `mt6768`, SoC `MT6769V/CZ` y estado `unlocked`. Los nombres de nodos orientan la investigación de GIC, temporizador, PSCI, UART, eMMC y framebuffer. Sus propiedades de hardware siguen pendientes porque Android denegó la lectura del DTB y de los nodos consultados.
- El [cotejo por ADB](docs/emulacion.md#comparar-el-arranque-de-android-con-el-ensayo-de-qemu) confirmó que el overlay de QEMU reproduce los 20 bancos de RAM no vacíos y las 24 reservas registradas por LK durante un arranque de Android. El diagnóstico visual funciona. Quedan por confirmar el mapa completo recibido por el firmware y el nivel de excepción de entrada. La prueba AAVMF usa el firmware de QEMU.

Para examinar un DTB local con device-tree-compiler instalado, ejecutar `python3 tools/inspect_dtb.py archivo.dtb`. El inspector informa regiones de memoria, reservas del encabezado FDT, nodos de memoria reservada y propiedades de GIC, PSCI, UART y MMC. Las reservas dinámicas aparecen con dirección pendiente. El mapa UEFI debe usar el DTB que entrega el cargador, con sus ajustes y overlays aplicados.

## Entrada AARCH64 y memoria inicial

La configuración del kernel de fábrica, leída de `/proc/config.gz` en el SM-A055M TCE con `A055MUBUGDZB2`, confirma ARM64 con páginas de 4 KiB y `CONFIG_KEXEC` y `CONFIG_KEXEC_FILE` deshabilitados. Los dos UART visibles por ADB se enlazan al controlador `mt6577-uart`.

La entrada candidata usa el protocolo de arranque de Linux AARCH64, que pasa el DTB en `x0`. La referencia oficial `ArmVirtQemuKernel` llegó a DXE y BDS en QEMU mediante ese protocolo. Para repetir la compilación, usar un checkout completo de EDK II en la revisión fijada y GCC cruzado para AARCH64.

```sh
git submodule update --init
make -C BaseTools
. edksetup.sh
export GCC_AARCH64_PREFIX=aarch64-linux-gnu-
build -p ArmVirtPkg/ArmVirtQemuKernel.dsc -a AARCH64 -t GCC -b DEBUG
qemu-system-aarch64 -machine virt,virtualization=on -cpu cortex-a53 -m 1024 \
  -nographic -kernel Build/ArmVirtQemuKernel-AArch64/DEBUG_GCC/FV/QEMU_EFI.fd
```

`A05EarlyMemoryLib` selecciona una región alineada dentro de un banco de RAM. Lee los bancos, las reservas del encabezado y los nodos `reserved-memory` del DTB que recibe del cargador. También excluye la imagen cargada, el DTB y el initrd. La prueba de host cubre reservas solapadas, direcciones por encima de 4 GiB, rangos desbordados y falta de espacio. La lectura del DTB se verificó con un árbol sintético que contiene dos bancos, reservas y un initrd.

La prueba de integración con la plataforma virtual usa la misma revisión de EDK II y BaseTools ya compilado.

```sh
python3 tools/build_sec_qemu.py --edk2 /ruta/al/checkout/edk2
qemu-system-aarch64 -machine virt,virtualization=on -cpu cortex-a53 -m 1024 \
  -nographic -kernel build/sec-qemu/Build/ArmVirtQemuKernel-AArch64/DEBUG_GCC/FV/QEMU_EFI.fd
```

SEC entrega a DXE descriptores HOB separados para RAM disponible y reservada. La prueba con 1 GiB de RAM y `/memreserve/ 0x7f000000 0x01000000` eligió `0x7b000000` para los 64 MiB de SEC. DXE inicializó memoria en `0x7b001000` y llegó a BDS sin solapar la reserva en las asignaciones registradas. Para repetir la prueba con QEMU y `dtc` instalados, ejecutar `python3 tests/check_sec_qemu_reservations.py RUTA_AL_FD`.

La prueba construye el mapa de traducción MMU con los HOB de RAM disponible y agrega la imagen de firmware y la ventana MMIO de QEMU. Las reservas ajenas a la imagen quedan fuera de ese mapa. La prueba de integración añade nodos sintéticos con los nombres del GIC y UART del A05 y comprueba que SEC incorpora sus rangos como memoria de dispositivo antes de llegar a BDS. Los tamaños sintéticos sirven para probar la integración con EDK II.

`A05PlatformMmioLib` lee las direcciones y tamaños de `reg` y redondea los límites a páginas de 4 KiB. En el DTB de fábrica, el nodo raíz `/interrupt-controller` (`arm,gic-v3`) describe el distribuidor en `0x0C000000` (256 KiB) y los redistribuidores en `0x0C040000` (2 MiB). Los dos UART describen 4 KiB cada uno en `0x11002000` y `0x11003000`. El lector se verificó con ese árbol. [Binding GICv3](https://www.kernel.org/doc/Documentation/devicetree/bindings/interrupt-controller/arm,gic-v3.yaml)

## Imágenes de fábrica

Con Python 3.11 o posterior y `lz4`, `python tools/extract_stock_ap.py AP_FIRMWARE.tar.md5 local/stock` extrae `boot.img`, `vendor_boot.img`, `dtbo.img` y las demás imágenes de arranque presentes. También acepta el ZIP que contiene el AP. El script comprueba los formatos y guarda los tamaños y SHA-256 en `manifest.json`. Mantener estos archivos en almacenamiento local. Usar `unpack_bootimg.py` de AOSP para extraer el DTB de `vendor_boot.img`. [Herramienta oficial de AOSP](https://android.googlesource.com/platform/system/tools/mkbootimg/+/refs/heads/main/unpack_bootimg.py)

Si `vendor_boot` contiene varios árboles concatenados, `python tools/split_vendor_dtbs.py local/unpacked/dtb local/stock-dtbs` extrae cada árbol e informa su desplazamiento y SHA-256. Inspeccionar cada candidato con `inspect_dtb.py`. La selección del árbol y sus overlays depende de la variante de placa y del cargador de Samsung.

El SM-A055M TCE consultado con ADB reportó `ro.boot.dtb_idx=0` y `ro.boot.dtbo_idx=0`. En el paquete de fábrica `A055MUBUGDZB2`, el DTB de `vendor_boot` y el DTBO están en tablas Android de versión 0 con una entrada cada una. Ejecutar el desempaquetador de `vendor_boot` desde Linux para que pueda crear los enlaces simbólicos del ramdisk.

```sh
python3 mkdtboimg.py dump local/unpacked/dtb --dtb local/base --decompress
python3 mkdtboimg.py dump local/stock/dtbo.img --dtb local/overlay --decompress
fdtoverlay -i local/base.0 -o local/board.dtb local/overlay.0
```

El árbol reconstruido tiene SHA-256 `1d516a1d2e887fa6a72bf44f1fab9fa4d317964cc8b67287fd431f628bc3885e`. El lector aplaza las solicitudes dinámicas conocidas de los controladores Android de esta placa cuando solo declaran un tamaño. Las reservas estáticas de esos nodos se respetan cuando el cargador proporciona `reg`, igual que las demás reservas estáticas y las del encabezado FDT. Una solicitud dinámica desconocida sin dirección detiene la selección de RAM. La geometría final se debe comprobar en el DTB de ejecución. `boot.img` tiene encabezado v4 con kernel gzip y ramdisk vacío. `vendor_boot.img` tiene encabezado v4 y declara `0x40080000` como dirección del kernel. [Herramienta DTBO de AOSP](https://android.googlesource.com/platform/system/libufdt/+/refs/heads/main/utils/src/mkdtboimg.py)

En un arranque de fábrica de `A055MUBUGDZB2`, el registro `SYSTEM_LAST_KMSG` de Android conservó la dirección de salto a Linux AARCH64 (`0x40080000`) y una reserva de framebuffer de `0xfb0000` bytes en `0x75e50000`. Se puede localizar el registro con `adb shell dumpsys dropbox` y consultarlo con `adb shell dumpsys dropbox --print NOMBRE_DEL_REGISTRO`. El árbol visible con ADB también contiene `/reserved-memory/mblock-16-framebuffer/reg` y un nodo `zone-movable-cma-memory` que solo expone su nombre. SEC omite ese nodo cuando carece de propiedades de reserva. La prueba en QEMU reproduce esa forma del árbol. Estas direcciones provienen de un arranque de Android y el diagnóstico sigue leyendo el DTB que recibe en cada arranque.

`tools/package_boot_v4.py` genera un contenedor de laboratorio v4 sin firmar. Conserva los metadatos del encabezado de fábrica y coloca el firmware comprimido con gzip en la sección del kernel. AOSP desempaquetó la prueba inicial con un FD de ArmVirt y se recuperó el FD byte por byte. En la prueba física posterior de `c390bee`, la herramienta notificó que transfirió la imagen. En ese intento faltó una señal de ejecución. La [prueba posterior del perfil mínimo](docs/hardware.md) sí mostró la firma de DXE. [Formato de arranque de AOSP](https://source.android.com/docs/core/architecture/bootloader/boot-image-header)

## Compilación de diagnóstico para la placa

La definición `A05Pkg/GalaxyA05.dsc`, el volumen `A05Pkg/GalaxyA05.fdf` y la [entrada SEC](A05Pkg/Sec/AArch64/Entry.S) pertenecen a la placa. La cabecera ARM64 salta al volumen del propio firmware. El código de entrada admite EL1 o EL2 con la MMU y la caché de datos apagadas. SEC lee el DTB en su dirección original, elige memoria, habilita la MMU, descomprime el volumen DXE y carga DXE Core. Los módulos de TianoCore publican los protocolos de arquitectura de CPU y PCD antes del diagnóstico. Este perfil termina en DXE.

```sh
python3 tools/build_sec_qemu.py --phone --edk2 /ruta/al/checkout/edk2
FD=build/sec-phone/Build/GalaxyA05/DEBUG_GCC/FV/GALAXY_A05.fd
python3 tests/check_phone_framebuffer.py "$FD" --disable-uart --matrix
python3 tests/check_phone_entry.py "$FD"
```

Con `--release` el resultado queda en `RELEASE_GCC`. El puerto serie está desactivado por defecto. La opción de laboratorio `--phone-uart` requiere reloj y pines de UART0 ya configurados. La compilación nativa usa archivos de TianoCore y del proyecto directamente. El generador de la plataforma ArmVirt de comparación se usa al omitir `--phone`.

El diagnóstico limita las asignaciones de DXE a 64 MiB dentro del intervalo `[0x4e000000, 0x6e000000)` que LK describió como RAM en un arranque de Android. El DTB de entrada debe ofrecer espacio suficiente tras excluir reservas, imagen, DTB e initrd. El caso nominal selecciona `[0x6a000000, 0x6e000000)`. Reservar los 16 MiB superiores en la prueba desplaza ese intervalo a `[0x69000000, 0x6d000000)`. El resto de la RAM del teléfono permanece fuera del asignador.

Para verificar el traspaso con el DTB de fábrica reconstruido, ejecutar `python3 tests/check_phone_dxe_trace.py RUTA_AL_FD local/board.dtb`. La prueba busca en la traza de QEMU la firma de instrucciones del controlador despachado por DXE Core. La [prueba en el teléfono](docs/hardware.md) usa la firma visual de ese mismo controlador.

SEC y DXE escriben grupos de una, dos y cuatro franjas blancas en el primer MiB del framebuffer heredado si el [diagnóstico de pantalla](docs/pantalla.md) verifica la descripción del panel, una reserva exclusiva `no-map` y la ausencia de conflictos con RAM o MMIO. La reserva puede estar fuera de la RAM utilizable. La prueba toma del registro de LK los 20 rangos de RAM no vacíos, la dirección de entrada del firmware (`0x40080000`), la del DTB (`0x4bc80000`) y el rango del initrd. QEMU pasa el DTB en `x0` y prueba la entrada desde EL1 y EL2. [Protocolo de arranque AARCH64](https://docs.kernel.org/arch/arm64/booting.html)

La prueba requiere `dtc`, `fdtoverlay`, `fdtput` y QEMU con Cortex-A55. El primer comando usa un árbol sintético. El segundo usa el árbol de fábrica reconstruido localmente. El arnés mide `CurrentEL`, verifica la ubicación del controlador DXE, compara el árbol recibido byte por byte y comprueba el MiB completo con una palabra de guarda a cada lado. Distingue un rechazo explícito de SEC de un fallo de CPU y de un DXE que omite el dibujo por seguridad. El arnés nunca se incluye en el FD.

```sh
python3 tests/check_phone_framebuffer.py RUTA_AL_FD --disable-uart --matrix
python3 tests/check_phone_framebuffer.py RUTA_AL_FD local/board.dtb --disable-uart --matrix
```

El overlay de prueba `tests/fixtures/a05m-lk.dtso` reproduce las 21 entradas de RAM de LK, incluida la de tamaño cero, y sus 24 reservas. Los nombres y los 17 atributos `no-map` de esas reservas se cotejaron con los nodos de Android. Los campos de pantalla son una reconstrucción de laboratorio. El tamaño de pantalla de Android fue 720 × 1600 y LK identificó el panel `n28_ft8057s_dsi_vdo_hdp_dsbj_mantix`. QEMU no emula el panel ni la composición de MediaTek.

## Verificar paquetes en la PC

El [control de paquetes](docs/paquetes.md) trabaja sin USB por defecto. También permite [contrastar la tabla de particiones y los enlaces de Android](docs/paquetes.md#contrastar-el-destino-de-boot) con lecturas opcionales por ADB. Usar el perfil mínimo recién compilado sin UART y el `boot.img` original del AP de la misma versión. Mantener todos los archivos de Samsung fuera del repositorio.

```sh
python tools/inspect_fd.py RUTA_AL_FD
python tools/package_boot_v4.py --stock-boot local/stock/boot.img --firmware RUTA_AL_FD --output local/boot-lab.img
python tools/package_boot_tar.py --boot local/boot-lab.img --output local/AP-lab-boot.tar
python tools/package_boot_tar.py --boot local/stock/boot.img --output local/AP-stock-boot.tar
python tools/check_boot_pair.py --stock-boot local/stock/boot.img --firmware RUTA_AL_FD \
  --diagnostic local/AP-lab-boot.tar --restore local/AP-stock-boot.tar
```

La [prueba de entrada directa](docs/emulacion.md#entrada-directa-del-diagnóstico-mínimo) permite repetir el arranque virtual desde el TAR local con `--from-boot-tar`.

Cada TAR generado por el proyecto contiene solo `boot.img`. El AP completo de fábrica de TCE `A055MUBUGDZB2` también contiene `userdata.img.lz4`. El SHA-256 del `boot.img` original es `40b8e6d688dcaaf1414ff9777e89cbfb2f19241d79be56970cd4246ad9be84d4`.

En el [ensayo del perfil mínimo](docs/hardware.md), la herramienta de flasheo comunicó éxito en ambas operaciones. No se hizo una lectura posterior de la partición. Hay que distinguir el resultado del transporte, el arranque de Android (`sys.boot_completed=1`), la conservación de los datos y una señal propia de EDK II. Ninguno de estos resultados demuestra los demás.
