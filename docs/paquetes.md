# Verificación local del firmware y la restauración

**Riesgo de pérdida de datos.** El perfil mínimo está en desarrollo. Las pruebas de esta página se ejecutan en la PC y cubren los archivos. El teléfono puede rechazar la imagen, dejar de arrancar o requerir un restablecimiento aun después de volver al `boot.img` de fábrica. No se incluye firmware de Samsung en este repositorio.

## Qué contiene el FD

El compilador llama a [inspect_fd.py](../tools/inspect_fd.py) para validar el resultado de la plataforma nativa. Las imágenes anteriores a este formato deben recompilarse.

1. Verifica los 64 bytes de cabecera [Linux arm64](https://docs.kernel.org/arch/arm64/booting.html), la longitud de 3 MiB y el salto al volumen en `FD+0x80000`. Los ocho bytes siguientes contienen `A05P`, versión 1, el indicador de servicios, el nivel de virtualización de laboratorio y el indicador UART. El resto del espacio previo al volumen queda libre para la pila temporal.
2. Recorre ambos [volúmenes PI](https://uefi.org/specs/PI/1.9/V3_Design_Discussion.html), comprueba las sumas de las cabeceras y exige que la rama inicial del primer volumen apunte a la entrada ejecutable de su [imagen TE](https://uefi.org/specs/PI/1.9/V1_TE_Image.html) AArch64.
3. Descomprime la sección LZMA con límites de memoria y de tamaño. Contrasta nombre, GUID, orden, tipo y formato PE32+ AArch64 de cada módulo con las listas del inspector. El perfil mínimo admite seis módulos. Los servicios usan dieciocho, el laboratorio de [consola virtual](consola.md) usa veintiocho, [Linux por EFI](linux.md) usa veintisiete y [Linux desde RAM](linux.md#arrancar-el-kernel-del-a05-desde-ram) usa veintiséis.

La marca distingue las variantes para evitar errores accidentales. La comprobación estructural no autentica al autor ni detecta por sí sola cualquier alteración del código. Conservar el SHA-256 del FD probado y compararlo con el del comprobador del par.

## Comprobación de los dos TAR

Usar los [comandos del README](../README.md#verificar-paquetes-en-la-pc). El empaquetador exige el SHA-256 completo de `boot.img` de A055MUBUGDZB2 TCE. Comprueba el [formato Android v4](https://source.android.com/docs/core/architecture/bootloader/boot-image-header) y conserva la primera página de 4096 bytes excepto el campo `kernel_size`. La imagen experimental contiene un único flujo gzip y relleno a página con ceros. Es una imagen experimental sin firma de Samsung.

Por defecto se acepta el perfil `minimal`. Los servicios de placa requieren `--profile board`. Los [diagnósticos de eMMC](emmc.md) tienen seis módulos y cambian el último controlador de la imagen mínima. El perfil debe coincidir al generar el boot, empaquetar el TAR y verificar el par. Las imágenes de QEMU y las que tienen UART activado quedan excluidas.

| Perfil de almacenamiento | Marca | Último módulo | Comprobación previa |
| --- | ---: | --- | --- |
| `--profile emmc-read` | 6 | `A05EmmcDxe` | Lecturas por CPU |
| `--profile emmc-dma` | 7 | `A05EmmcDmaDxe` | Comparación entre CPU y DMA |
| `--profile emmc-clock` | 8 | `A05EmmcClockDxe` | Reloj local de MSDC0, PIO y DMA |
| `--profile emmc-gpt` | 9 | `A05EmmcGptDxe` | GPT, geometría LP y tres rondas |
| `--profile emmc-verify` | 10 | `A05EmmcVerifyDxe` | 33 MiB por DMA contra PIO |
| `--profile emmc-crc` | 11 | `A05EmmcCrcDxe` | CRC de datos de fábrica |
| `--profile emmc-system` | 12 | `A05EmmcSystemDxe` | Referencia EROFS y 99 MiB comprobados |
| [`--profile emmc-observe`](observacion-emmc.md) | 14 | `A05EmmcObserveDxe` | Tres lecturas de la cabecera y tres muestras de reloj |
| [`--profile emmc-pll`](reloj-emmc.md) | 15 | `A05EmmcPllDxe` | Dos campos del PLL y tamaño de la cabecera GPT |

La marca 13 identifica [`qemu-overlap`](dma-solapada.md). El empaquetador la excluye. El inspector comprueba el módulo además de la marca para detectar etiquetas cambiadas.

Si se suministra un PIT para estos perfiles, el comprobador exige las entradas de `super` y `userdata`. Si se usa `--serial`, también exige que Android identifique `11230000.mmc` y que ambos enlaces apunten a los números 44 y 50. Esas verificaciones no leen sectores del teléfono.

El verificador admite un único miembro regular llamado `boot.img`, comprueba el fin del TAR y rechaza extensiones, enlaces o contenido adicional. Compara la imagen de restauración completa con el original y los bytes descomprimidos del diagnóstico con el archivo FD. Las dos comparaciones se realizan sobre los archivos locales. Una confirmación del transporte USB no equivale a leer de vuelta la partición.

## Contrastar el destino de boot

El verificador también admite una o más tablas locales con `--pit`. En el ZIP de referencia, `A05M_EUR_OPEN.pit` se encuentra dentro del TAR `CSC_OWO_A055MOWOGDZB2_…`. Extraer únicamente ese archivo para la comprobación. La segunda ruta del ejemplo representa una captura de 16 KiB guardada anteriormente. Se puede omitir si solo se dispone de la tabla de fábrica.

```sh
python3 tools/check_boot_pair.py --stock-boot local/stock/boot.img --firmware RUTA_AL_FD \
  --diagnostic local/AP-lab-boot.tar --restore local/AP-stock-boot.tar \
  --pit local/A05M_EUR_OPEN.pit --pit local/captura.pit --serial "$ANDROID_SERIAL"
```

- [El lector de la tabla](../tools/boot_target.py) está limitado a este modelo y versión. Comprueba los 7800 bytes de fábrica por SHA-256. En una captura contrasta la cabecera y las 55 entradas (7288 bytes en total) y exige relleno nulo a partir del byte 7800. Excluye de la comparación los 512 bytes intermedios porque varían entre el archivo del CSC y las capturas.
- La tabla coloca `boot.img` en la partición 35, desde el sector 1 102 032 hasta el 1 167 567 inclusive. Los 65 536 sectores de 512 bytes corresponden a los 32 MiB de la imagen original. Se comprueban también los límites de `persist`, `vendor_boot`, `init_boot` y `recovery`. En la prueba local coincidieron la tabla del CSC y las cuatro capturas completas guardadas.
- Solo `--serial` activa lecturas ADB. Con Android iniciado se comprueban modelo, versión, región TCE, estado desbloqueado, enlaces de las particiones 34 a 38 y nivel de batería. Se consulta únicamente el equipo indicado. En el A05 de prueba el enlace de `boot` resolvió a `/dev/block/mmcblk0p35`. Android restringió el acceso al tamaño en sysfs. El tamaño indicado proviene de la tabla guardada.

El comando carece de operaciones de reinicio o flasheo. Los enlaces identifican el destino actual, pero el contenido instalado de `boot` y la tabla actual en el equipo quedan sin verificar. Guardar las capturas y los identificadores del dispositivo fuera del repositorio.

## Repetir las pruebas

```sh
python3 tests/check_packaging.py local/stock/boot.img RUTA_AL_FD_MINIMO
# Si se compilaron las variantes, añadirlas como entradas de rechazo
python3 tests/check_packaging.py local/stock/boot.img RUTA_AL_FD_MINIMO \
  RUTA_A_SERVICIOS RUTA_A_LAB_EL1 RUTA_A_LAB_EL2 RUTA_A_UART RUTA_A_LAB_RAM RUTA_A_LAB_SHELL \
  RUTA_A_LAB_LINUX RUTA_A_LAB_RAMBOOT
python3 tests/check_phone_framebuffer.py RUTA_A_UART --uart-negative
```

La primera prueba repite la construcción, altera cabeceras y secciones y simula errores como mezclar dos TAR, agregar `userdata.img` o concatenar dos flujos gzip. La segunda cubre también la selección incorrecta de perfil. La tercera comprueba que SEC se detiene antes de pintar o acceder al puerto si se pide UART y el DTB lo omite, lo deshabilita o declara un rango incorrecto.

Para una verificación independiente se usó [unpack_bootimg.py de AOSP](https://android.googlesource.com/platform/system/tools/mkbootimg/+/refs/heads/main/unpack_bootimg.py) sobre el `boot.img` extraído del TAR de diagnóstico. Al descomprimir su archivo `kernel`, el FD coincidió byte por byte con el original y pasó otra vez las pruebas de DXE en QEMU.
