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

Por defecto se acepta el perfil `minimal`. Para ensayar en la PC los archivos nativos con servicios hay que seleccionar expresamente `--profile board` al generar y verificar el paquete experimental. Las imágenes de QEMU y las que tienen UART activado quedan excluidas en ambos casos.

El verificador admite un único miembro regular llamado `boot.img`, comprueba el fin del TAR y rechaza extensiones, enlaces o contenido adicional. Compara la imagen de restauración completa con el original y los bytes descomprimidos del diagnóstico con el archivo FD. Las dos comparaciones se realizan sobre los archivos locales. Una confirmación del transporte USB no equivale a leer de vuelta la partición.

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
