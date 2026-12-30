# De EDK II al primer proceso de Linux en QEMU

**Solo para la PC.** Los perfiles `qemu-linux` y `qemu-ramboot` entregan el control al [stub EFI de Linux](https://docs.kernel.org/admin-guide/efi-stub.html) desde BDS. Se usa el GICv3 del [modelo adaptado](emulacion.md), una CPU Cortex-A55 y 4096 MiB de RAM virtual. El [ensayo físico](hardware.md) llegó hasta DXE en el perfil mínimo. El arranque de Linux por UEFI en el A05 sigue pendiente. El modelo carece de la eMMC y de gran parte de los periféricos MediaTek.

| Prueba | Resultado observado |
| --- | --- |
| [Kernel Samsung y ramdisks A055MUBUGDZB2](results/qemu-linux-a05.json) | Linux reconoce A05 EDK II y ejecuta `/init`. Android confirma la carga de `bootprof`, `sec_debug`, `sec_ext` y `sec_extra_info`. Luego hay un fallo de kernel en `readl` de `aee_hangdet`. One UI queda fuera del resultado. |
| [Kernel Debian arm64 y PID 1 propio](results/qemu-linux-debian.json) | El primer proceso comprueba EFI, la RAM y la pantalla que Linux recibió por GOP. Escribe y lee 33 554 432 palabras de 64 bits en una asignación de 256 MiB, la libera y queda en espera. |

[Captura de la consola de Linux, 720 × 1600](assets/qemu-linux.png). El archivo se obtuvo leyendo la superficie virtual con QMP después de que el programa de prueba escribiera en `/dev/tty1`.

## Repetir las pruebas

Usar Linux, el [entorno de compilación](../README.md), el [QEMU adaptado](emulacion.md#preparación), las herramientas de `device-tree-compiler`, binutils y GCC para `aarch64-linux-gnu`. La prueba independiente usa también la libc estática de destino. Los comandos suponen que `EDK2` apunta al árbol fijado de TianoCore y `EMU` al ejecutable adaptado.

```sh
python3 tools/build_sec_qemu.py --edk2 "$EDK2" --phone --services qemu-linux
FD=build/sec-phone-services-qemu-linux/Build/GalaxyA05-LabLinux/DEBUG_GCC/FV/A05_LAB_LINUX.fd
mkdir -p local
```

Para RELEASE, añadir `--release` al compilador y usar `RELEASE_GCC` en la ruta. Los informes y las capturas requieren nombres nuevos.

### Debian, sin imágenes del teléfono

El [kernel de instalación para arm64](https://www.debian.org/releases/trixie/debian-installer/) se contrastó con el índice `InRelease` firmado por Debian y los SHA-256 del instalador. La versión y el hash del kernel están en [sources.lock.json](../sources.lock.json). La prueba verifica la copia local antes de pasarla a QEMU.

```sh
URL=$(python3 -c 'import json; print(json.load(open("sources.lock.json"))["debian_control"]["url"])')
curl --fail --location "$URL" --output local/linux-debian
python3 tests/check_phone_linux.py --a05-emulator "$EMU" --debian "$FD" local/linux-debian \
  --report local/debian.json --capture local/debian.png
```

[El programa de prueba](../tests/fixtures/linux-init.c) corre como PID 1 en un initramfs temporal. Verifica la tabla de EFI, contrasta memoria con `sysinfo`, comprueba los datos de `/dev/fb0` y dibuja el resultado. El anfitrión compara cada intervalo de RAM y reserva de primer nivel de `/proc/iomem` con los intervalos calculados desde el DTB. Comprueba los bordes del framebuffer y el contenido de la pantalla. El proceso termina al cerrar el emulador.

### Android de fábrica

Usar una carpeta privada con los tres archivos originales `boot.img`, `vendor_boot.img` e `init_boot.img` de SM-A055M TCE A055MUBUGDZB2. El [extractor de la prueba](../tests/linux_stock.py) exige sus tamaños y SHA-256. Descomprime el kernel y concatena los ramdisks de [vendor_boot](https://source.android.com/docs/core/architecture/partitions/vendor-boot-partitions) e [init_boot](https://source.android.com/docs/core/architecture/partitions/generic-boot) sin relleno intermedio. El total de 12 436 757 bytes coincide con el rango descrito por LK. Se conservan los módulos y la política de Samsung. La consola debe confirmar la verificación de firma de las reglas de DEFEX antes de iniciar Android.

```sh
python3 tests/check_phone_linux.py --a05-emulator "$EMU" "$FD" local/boot-images \
  --report local/a05.json
```

Ambas pruebas aceptan como tercer argumento el DTB de fábrica combinado con el overlay 0. Sin ese argumento utilizan la base sintética. Con `--padded` el paso de fila es de 2944 bytes en lugar de 2880. Con `--boot-only` se omiten los casos negativos. Los dos pasos se prueban en el emulador. La [estimación en el panel físico](pantalla.md#paso-de-fila-observado) favorece 2944 bytes.

**Qué significa que la prueba pase.** En el caso de Samsung se exige el primer proceso y los cuatro módulos indicados. Se registra por separado el desenlace posterior en `later_state`. En las pruebas publicadas hay una advertencia de `vmap` durante la carga de `sec_debug` y un pánico posterior de `aee_hangdet`. Un fallo previo, una firma ausente, un fallo posterior desconocido o una discrepancia en el mapa hacen fallar el ensayo. El caso Debian requiere completar la prueba de memoria sin pánico. En ambas variantes el stub informó de la ausencia de `EFI_RNG_PROTOCOL` en esta compilación.

### Arrancar el kernel del A05 desde RAM

El perfil `qemu-ramboot` usa los mismos tres archivos locales de Samsung. El arnés los prepara con [el cargador genérico de QEMU](https://www.qemu.org/docs/master/system/generic-loader.html) sin `-bios`, `-kernel` ni `-initrd`. El perfil omite `QemuKernelLoaderFsDxe` y rechaza un DTB virtual que incluya `fw_cfg`.

```sh
python3 tools/build_sec_qemu.py --edk2 "$EDK2" --phone --services qemu-ramboot
RAM_FD=build/sec-phone-services-qemu-ramboot/Build/GalaxyA05-LabRamBoot/DEBUG_GCC/FV/A05_LAB_RAMBOOT.fd
python3 tests/check_phone_linux.py --a05-emulator "$EMU" "$RAM_FD" local/boot-images \
  --report local/a05-ramboot.json
```

1. El kernel de Samsung descomprimido ocupa 33 380 864 bytes en `0x41000000`. **Es una posición artificial para esta prueba.** En el teléfono LK cargó la imagen de arranque en `0x40080000`, donde aquí se ejecuta el FD. El initrd de 12 436 757 bytes sí conserva la dirección observada en LK, `0x47c80000`.
2. [SEC](../A05Pkg/Sec/RamBoot.c) exige el marcador de laboratorio, los tamaños y las cabeceras esperados. Cada imagen debe caber en un único banco y tener una reserva exclusiva que tampoco comparta el final de su última página. SEC configura ambas fuentes como solo lectura.
3. [BDS](../A05Pkg/Drivers/A05Bds/RamBoot.c) carga el kernel con `LoadImage` desde memoria e instala [EFI_LOAD_FILE2_PROTOCOL](https://uefi.org/specs/UEFI/2.11/13_Protocols_Media_Access.html#efi-load-file2-protocol) para el initrd. El ensayo exige una copia satisfactoria solicitada por el stub de Linux entre `StartImage` y el evento de salida de los servicios de arranque. Tras llegar a Android, el anfitrión vuelve a leer ambas regiones con QMP y verifica sus SHA-256 completos.
4. En [DEBUG con los 20 intervalos de LK](results/qemu-ramboot-a05.json) el autotest EFI contó 3563,672 MiB libres. Linux recibió 3584,031 MiB en total, con 3376,078 MiB disponibles en EL1 y 3352,078 MiB en EL2 al inicio. El total disminuye 31,836 MiB frente a `qemu-linux` porque las 8150 páginas de origen del kernel permanecen reservadas. El initrd ya estaba excluido en los dos perfiles. El instante del autotest es anterior a `LoadImage`.

Se repitieron 24 arranques en DEBUG y RELEASE con EL1 y EL2, los [tres mapas de RAM](emulacion.md), el árbol sintético a 2880 bytes por fila y el de fábrica a 2944. En todos se verificaron las copias, el primer `/init` y los cuatro módulos, seguidos del pánico en `aee_hangdet`. También se comprobaron 720 rechazos en SEC, incluidos archivos ausentes, tamaños erróneos y reservas compartidas. **El resultado depende de la precarga desde la PC.** Siguen pendientes la lectura del almacenamiento físico y el arranque en el teléfono.

## Memoria observada con `qemu-linux`

Una ejecución DEBUG con el árbol sintético, entrada EL2 y fila de 2880 bytes produjo las siguientes cifras. La memoria libre varía con la versión del kernel, los archivos cargados y el momento de medición.

| Medida | Samsung | Debian |
| --- | ---: | ---: |
| 20 bancos no vacíos de LK | 3631,238 MiB | 3631,238 MiB |
| RAM convencional en el autotest EFI | 3551,695 MiB | 3558,773 MiB |
| Total que anuncia Linux al arrancar | 3615,867 MiB | 3615,867 MiB |
| Disponible en el mensaje inicial de Linux | 3383,914 MiB | 3357,648 MiB |
| `MemTotal` en el proceso de prueba | Sin medición | 3428,828 MiB |
| `MemFree` antes de la prueba de 256 MiB | Sin medición | 3398,160 MiB |

En EL1 el kernel de Samsung anunció 3407,914 MiB disponibles. La [Shell](consola.md) declara 3605,867 MiB tras excluir reservas. La diferencia de 10 MiB con el total de Linux corresponde a seis búferes de registro de Samsung. El perfil `qemu-linux` contempla estas 2560 páginas como `EfiBootServicesData` y publica en el árbol del sistema operativo sus reservas estáticas sin `no-map`, según [DTSpec 3.5.4](https://devicetree-specification.readthedocs.io/en/latest/chapter3-devicenodes.html#reserved-memory-and-uefi). Siguen ocupadas. La memoria clasificada como `EfiReservedMemoryType` suma otras 3935 páginas. El perfil físico conserva su límite de 64 MiB para DXE.

## Recorrido y comprobaciones de `qemu-linux`

1. El arnés coloca el FD en `0x40080000` y entrega en `x0` el árbol reconstruido de LK en `0x4bc80000`. La CPU comienza en el arnés, que salta directamente a la entrada AArch64 del FD. No se usa BootShim.
2. SEC exige ambas marcas de laboratorio y el mapa esperado. QEMU deja un segundo DTB en `0x40000000` con los dispositivos de [virt](https://www.qemu.org/docs/master/system/arm/virt.html). El arnés incorpora únicamente el nodo de diagnóstico de Samsung y los seis búferes. SEC contrasta las reservas de ambos árboles y copia el de la máquina a un HOB. El DTB de LK se conserva intacto.
3. [FdtClientDxe](https://github.com/tianocore/edk2/tree/2970e5699ba6267f3384ffab20f96647578aebc8/EmbeddedPkg/Drivers/FdtClientDxe) publica el árbol virtual. [QemuKernelLoaderFsDxe](https://github.com/tianocore/edk2/tree/2970e5699ba6267f3384ffab20f96647578aebc8/OvmfPkg/QemuKernelLoaderFsDxe) expone el kernel y el initrd enviados por `fw_cfg`. BDS comprueba el mapa, identifica el volumen por su GUID y llama a `LoadImage` y `StartImage`. El stub obtiene el initrd mediante `LoadFile2` y ejecuta `ExitBootServices`.
4. El comprobador exige la secuencia de SEC a BDS, una interrupción de temporizador y el evento de salida de servicios antes de evaluar los mensajes del kernel y del primer proceso. No se conecta ningún disco, dispositivo USB o interfaz de red a la máquina virtual.

Se probaron DEBUG y RELEASE en EL1 y EL2 con ambos kernels, el árbol sintético, el de fábrica y una variante sintética con fila de 2944 bytes. En total hubo 24 arranques y 224 rechazos de entradas inválidas. Las pruebas de rechazo alteran marcas, dispositivos virtuales o reservas y exigen una parada en SEC antes de escribir en la pantalla. El empaquetador excluye `qemu-linux` y `qemu-ramboot`. Las imágenes extraídas, trazas y registros de consola permanecen en archivos temporales privados.
