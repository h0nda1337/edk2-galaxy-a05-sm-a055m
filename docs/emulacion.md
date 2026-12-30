# Ejecutar el perfil de la placa en QEMU

La prueba usa el mismo archivo `GALAXY_A05_SERVICES.fd` que genera `--phone --services board`. La adaptación está en la [máquina virt](https://www.qemu.org/docs/master/system/arm/virt.html) del host. El firmware de la placa conserva sus direcciones de GIC, las cuatro celdas por interrupción y el método SMC. Se puede repetir con el árbol sintético público o con el DTB de fábrica local más el [overlay de LK reconstruido](../tests/fixtures/a05m-lk.dtso).

## Preparación

En Debian se necesitan Python 3.11 o posterior, GNU tar, xz, el compilador C, pkg-config, Meson, Ninja, python3-venv, libglib2.0-dev, libfdt-dev, device-tree-compiler, binutils-aarch64-linux-gnu y un QEMU AArch64 estándar para las pruebas negativas. Usar un directorio nuevo en un sistema de archivos Linux. No hace falta instalar el emulador resultante.

```sh
mkdir -p local
curl -fL https://download.qemu.org/qemu-10.0.13.tar.xz -o local/qemu-10.0.13.tar.xz
python3 tools/build_virt_gic.py local/qemu-10.0.13.tar.xz \
  --workspace "$HOME/a05-virt-10.0.13" --jobs 4
```

El constructor comprueba los SHA-256 de la descarga y de `hw/arm/virt.c` antes de cambiar las tres entradas en la copia de trabajo. Para contrastar la procedencia también se puede verificar la [firma del archivo oficial](https://download.qemu.org/qemu-10.0.13.tar.xz.sig) con la [clave publicada por QEMU](https://www.qemu.org/download/). El archivo usado aquí pasó esa verificación. La huella y el hash figuran en [sources.lock.json](../sources.lock.json).

| Ventana de virt | Base original | Base de la prueba | Tamaño anunciado |
| --- | --- | --- | --- |
| GICD | `0x08000000` | `0x0c000000` | `0x40000` |
| GICR | `0x080a0000` | `0x0c040000` | `0x200000` |
| Bus de plataforma | `0x0c000000` | `0x0d000000` | `0x1000000` |

Se desplaza el bus para evitar una colisión. El modelo sigue siendo el GICv3 de QEMU. Anunciar una ventana más amplia no añade registros privados de MediaTek. El tercer rango de Samsung en `0x0c53a650`, el panel, el almacenamiento y el cargador de Samsung quedan fuera del modelo.

## Ejecución

Compilar como se indica en [Servicios](servicios.md). Conservar el QEMU estándar en el PATH.

```sh
FD=build/sec-phone-services-board/Build/GalaxyA05-Services-0/DEBUG_GCC/FV/GALAXY_A05_SERVICES.fd
EMU="$HOME/a05-virt-10.0.13/build/qemu-system-aarch64"
python3 tests/check_phone_services.py --profile board --a05-emulator "$EMU" "$FD"
# Segunda prueba opcional si se dispone del árbol local del mismo firmware
python3 tests/check_phone_services.py --profile board --a05-emulator "$EMU" "$FD" local/board.dtb
```

El comprobador obtiene primero el DTB propio del emulador y comprueba sus dos ventanas, los números de interrupción del temporizador y el método PSCI. El árbol que entrega a SEC se conserva por separado. Los identificadores de interrupción utilizados coinciden. La polaridad descrita y el número de celdas de los dos árboles difieren. El ensayo de la placa deja la CPU en espera. El [perfil de Shell](consola.md#apagado-y-reinicio-en-el-emulador) permite comprobar por separado las llamadas PSCI de apagado y reinicio.

El [cargador genérico](https://www.qemu.org/docs/master/system/generic-loader.html) coloca el FD en `0x40080000` y el DTB en `0x4bc80000`. Para conservar SMC en ambas pruebas, QEMU arranca con virtualización activa. Para EL1 se añade un [preámbulo del arnés](../tests/fixtures/el2-to-el1.S) que configura el acceso al temporizador y al GIC, enmascara las excepciones y realiza `eret` a EL1h siguiendo el [protocolo AArch64](https://docs.kernel.org/arch/arm64/booting.html). El arnés registra `CurrentEL` antes de entrar en el FD. El preámbulo nunca forma parte de la imagen.

## Evidencia y límites

Por cada árbol y compilación se verifican 38 casos. En 18 la aplicación devuelve éxito, en 4 el arnés simula una detención temprana y en 16 SEC rechaza una entrada inválida. Con ambos árboles en DEBUG y RELEASE se verificaron 152 casos, incluidas 72 ejecuciones satisfactorias. Entre las marcas de la aplicación debe aparecer una IRQ. También se comprueban el orden de las 12 marcas, la ubicación de DXE, BDS y la aplicación en RAM, la integridad del DTB y los bytes de la superficie con sus guardas.

## Entrada directa del diagnóstico mínimo

[El ensayo de entrada](../tests/check_phone_entry.py) usa QEMU estándar, las herramientas de `device-tree-compiler` y binutils para AArch64. Permite probar el FD sin UART o extraerlo de un [TAR de diagnóstico local](paquetes.md). La extracción se hace en la PC. LK y el transporte USB quedan fuera del ensayo.

```sh
python3 tests/check_phone_entry.py "$FD"
python3 tests/check_phone_entry.py --from-boot-tar local/AP-lab-boot.tar local/board.dtb
```

El último argumento es opcional. Sin él se utiliza el árbol sintético. El [código de prueba](../tests/fixtures/entry-state.S) se carga aparte en QEMU. Antes de saltar al FD guarda los valores observados de `CurrentEL`, `SCTLR`, la dirección de entrada, `x0` y las máscaras de excepciones. El comprobador lee estos datos por QMP, valida las marcas de ejecución y compara el DTB, la pantalla y dos guardas.

| Condición al entrar | Resultado |
| --- | --- |
| Dirección de LK, caché de instrucciones activa o inactiva, comprobación de alineación activa con caché de instrucciones | Se llega a DXE en los tres casos |
| DTB alineado a 8 bytes pero no a 16, FD desplazado 16 MiB o DTB inmediatamente después del FD | Se llega a DXE en los tres casos |
| Caché de datos activa, traducción de direcciones activa o traducción con ambas cachés | El diagnóstico rechaza los tres estados |
| Puntero de árbol nulo o desalineado, FD sin alinear a página, DTB dentro del FD, tamaño o firma de imagen incorrectos, DTB corto | El diagnóstico rechaza las siete entradas |

El [protocolo de Linux arm64](https://docs.kernel.org/arch/arm64/booting.html) permite ambas situaciones de caché de instrucciones y requiere que la MMU esté apagada. El requisito adicional de caché de datos apagada corresponde al [diagnóstico del proyecto](../A05Pkg/Sec/AArch64/Entry.S). Para ensayar el rechazo con MMU activa, el código de prueba instala un bloque con identidad que abarca al llamador, la imagen y el árbol. Los casos rechazados también exigen que se conserve cada byte del FD cargado.

DEBUG y RELEASE pasaron 128 casos combinando ambos árboles y EL1 y EL2. De ellos, 48 llegaron al patrón de DXE y 80 terminaron en el rechazo previsto. La copia del diagnóstico mínimo guardada para pruebas también pasó por separado los 64 casos, tanto desde su FD como desde el TAR. El [ensayo físico](hardware.md) confirma una entrada aceptada por SEC. Las franjas no distinguen entre EL1 y EL2.

## Comparar el arranque de Android con el ensayo de QEMU

[check_lk_handoff.py](../tools/check_lk_handoff.py) compara un solo registro conservado de LK con los bytes del overlay compilado mediante `dtc` y `fdtget`. Seleccionar explícitamente el serial del SM-A055M en una sesión de Android ya iniciada. En WSL se puede añadir `--adb adb.exe` para usar la conexión de Windows.

```sh
python3 tools/check_lk_handoff.py --serial "$ANDROID_SERIAL"
```

El lector comprueba el modelo, la compilación de Android y de arranque `A055MUBUGDZB2`, así como los índices de DTB y DTBO. Después consulta `SYSTEM_LAST_KMSG` y el tamaño de las propiedades visibles en `/proc/device-tree`. Solo imprime un resumen de campos técnicos. El registro puede proceder de un arranque anterior. La herramienta no reinicia ni escribe en el dispositivo.

También se puede pasar un archivo de texto local con `--log RUTA_PRIVADA` en lugar de `--serial`. Debe contener un único traspaso completo con el salto final a K64. En ese modo se omite la consulta a Android. Mantener los registros originales fuera de Git.

En el equipo probado coincidieron las 21 entradas de RAM, una de longitud cero, las 24 reservas, 17 con `no-map`, y el ramdisk de 12 436 757 bytes. Coincidieron también la base del framebuffer, el indicador de detección, la frecuencia registrada, la reserva de vídeo y el nombre de panel. Tanto el destino anunciado por LK como la última línea de salto indicaron `0x40080000`. La reserva `dtb_addr_mrdump` empieza en `0x4bc80000`. El valor real de `x0` al entrar en el firmware propio sigue pendiente de medición.

## Cuánta RAM tiene el A05

Para repetir la [medición con Android de fábrica](results/android-ram.json) en el SM-A055M, usar la misma conexión ADB seleccionada arriba. El parámetro `--ram` añade la lectura de `getconf PAGESIZE`, `/proc/zoneinfo` y el campo `MemTotal` de `/proc/meminfo`.

```sh
python3 tools/check_lk_handoff.py --serial "$ANDROID_SERIAL" --ram
```

El registro conservado de LK indica dos bloques de 2 GiB. La suma de los intervalos libres y las reservas cubre `[0x40000000, 0x140000000)` exactamente una vez. El mapa del cargador y los [contadores de zonas de Linux](https://docs.kernel.org/mm/physical_memory.html) corresponden a momentos distintos del arranque.

| Concepto | MiB |
| --- | ---: |
| 20 intervalos no vacíos de LK | 3631,238 |
| 17 reservas de LK con `no-map` | 174,695 |
| 7 reservas de LK sin `no-map` | 290,066 |
| DRAM física | **4096,000** |
| `MemTotal` en Android ya iniciado | 3661,816 |

Las zonas DMA32 y Normal sumaron 1 048 576 páginas presentes de 4096 bytes. De ellas, Android administraba 937 425 páginas en el momento de la lectura. La cifra equivale a los 3 749 700 KiB de `MemTotal`. La lectura de `/memory/reg` está restringida en este teléfono. Estos datos permiten comprobar el tamaño total y los límites, pero dejan abierta la forma exacta del árbol que recibe SEC.

## Cuánta RAM ve el firmware

| Medición del caso `native` | Resultado |
| --- | --- |
| RAM configurada en QEMU | 4 GiB |
| Suma de los 20 rangos no vacíos leídos por SEC | 3 807 629 312 bytes, unos 3,546 GiB |
| Región entregada a DXE | 64 MiB desde `0x6a000000`, 16 384 páginas de 4 KiB |
| Páginas libres de tipo `EfiConventionalMemory` durante la prueba | Alrededor de 55 MiB |

La suma del DTB describe los rangos antes de excluir asignaciones como el initrd. SEC solo publica la región de trabajo elegida como RAM de sistema. La aplicación recoge [`GetMemoryMap`](https://uefi.org/specs/UEFI/2.11/07_Services_Boot_Services.html) mientras conserva una página de prueba y el propio búfer del mapa. Puede cambiar el número de páginas libres al cambiar la compilación.

Al terminar, BDS conserva en `x19` la dirección del [informe en RAM](../A05Pkg/Include/A05MemoryReport.h). El [comprobador](../tests/memory_report.py) coteja los totales de SEC con el árbol entregado, reordena los descriptores, exige que cubran la región completa sin huecos ni solapamientos y vuelve a contar las páginas libres. También verifica el tamaño del mayor bloque libre y la página asignada. Las pruebas recortan o eliminan el último banco para demostrar que el inventario sigue al árbol. Una reserva adicional desplaza la región UEFI a `0x69000000`.

El resultado demuestra la ejecución en una CPU Cortex-A55 emulada. Aún hacen falta pruebas en el SM-A055M para confirmar la entrada del cargador, el estado del GIC real y la salida de pantalla.

## RAM ampliada en el emulador

El perfil separado `qemu-ram` conserva los 64 MiB de arranque de SEC y comunica a DXE el resto de los bancos con sus reservas. Requiere una marca y dos reservas del arnés en el árbol, límites físicos compatibles con la VM de 4 GiB y el modelo de GIC del A05. Las herramientas de empaquetado lo rechazan. El perfil `board` conserva su límite hasta conocer el mapa real que recibe SEC y poder verificar los propietarios de las reservas dinámicas.

```sh
python3 tools/build_sec_qemu.py --edk2 "$EDK2" --phone --services qemu-ram
RAM=build/sec-phone-services-qemu-ram/Build/GalaxyA05-LabRam/DEBUG_GCC/FV/A05_LAB_RAM.fd
python3 tests/check_phone_services.py --profile qemu-ram --a05-emulator "$EMU" "$RAM"
python3 tests/check_phone_services.py --profile qemu-ram --a05-emulator "$EMU" "$RAM" local/board.dtb
```

En el caso de referencia se midieron 929 597 páginas de 4 KiB en 58 descriptores. Había 920 773 páginas libres (3 596,77 MiB). La aplicación pidió una página de datos, escribió un patrón que depende de la dirección y del índice, lo leyó por completo y liberó la página. La dirección observada fue `0x13fda1000`. El origen de la RAM de la máquina es `0x40000000`, por eso algunas direcciones físicas superan los 4 GiB.

La [comprobación independiente](../tests/expanded_memory.py) extrae los bancos, el initrd, el mapa de reservas de la cabecera y los nodos habilitados de memoria reservada. Añade los rangos ocupados por el FD y el DTB. Contrasta página por página los límites de los intervalos con las asignaciones y reservas declaradas por UEFI. La traza también debe situar los marcadores de DXE, BDS y la aplicación dentro de descriptores de código.

Por árbol y compilación se prueban 54 casos, 22 con retorno satisfactorio de la aplicación. Los casos extra incluyen reservas solapadas sin alineación de página, una reserva por encima de 4 GiB en la cabecera del DTB, ausencia de la marca del arnés y bancos fuera de la máquina. Se dejan guardas en los extremos de las reservas de prueba. Con los dos árboles en DEBUG y RELEASE se completaron 216 casos, incluidas 88 ejecuciones de la aplicación. Estos recuentos corresponden al emulador.

## Tres formas de representar los mismos 4 GiB

`check_phone_framebuffer.py`, `check_phone_services.py`, `check_phone_shell.py` y `check_phone_linux.py` aceptan `--ram-shape`. El arnés conserva todas las reservas y comprueba que cambiar la descripción de DRAM deja los mismos intervalos utilizables, con las mismas direcciones iniciales y finales. Si falta una reserva y la operación expone memoria adicional, se interrumpe la prueba antes de arrancar QEMU.

| Opción | Entrada de SEC | Páginas EFI | Reserva en la Shell | Total de `memmap` |
| --- | --- | ---: | ---: | ---: |
| `mblocks` (por defecto) | 20 rangos no vacíos y uno vacío | 929 597 | 25,371 MiB | 3605,867 MiB |
| `ranks` | 2 × 2 GiB | 1 048 576 | 490,133 MiB | 3605,867 MiB |
| `contiguous` | 1 × 4 GiB | 1 048 576 | 490,133 MiB | 3605,867 MiB |

En el primer caso las reservas de LK ya quedan fuera de los intervalos de entrada. En los otros dos, SEC recibe toda la DRAM y las excluye en el mapa EFI. Por eso el [resultado con dos rangos](assets/qemu-shell-ranks.png) conserva las mismas 919 497 páginas disponibles que la [captura con los mblocks](assets/qemu-shell.png) en DEBUG. La contabilidad del [perfil Linux](linux.md) incluye además los 10 MiB de registros reservados mediante el árbol del sistema operativo.

```sh
SHELL_FD=build/sec-phone-services-qemu-shell/Build/GalaxyA05-LabShell/DEBUG_GCC/FV/A05_LAB_SHELL.fd
for shape in mblocks ranks contiguous
do
  python3 tests/check_phone_shell.py --a05-emulator "$EMU" --ram-shape "$shape" "$SHELL_FD"
done
```

Las variantes `ranks` y `contiguous` se ensayaron con ambos árboles en DEBUG y RELEASE. Se completaron 512 casos del diagnóstico mínimo, 432 de RAM ampliada, 272 de Shell y 32 arranques de Linux. El kernel de Samsung llegó a la primera etapa de Android y reprodujo el fallo posterior descrito en la [prueba del kernel](linux.md).

El perfil físico de diagnóstico conserva su límite de 64 MiB para DXE en todas las variantes. La [evidencia física hasta DXE](hardware.md) se obtuvo por separado.
