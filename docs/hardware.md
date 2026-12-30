# Primer arranque físico confirmado hasta DXE

El 30 de diciembre de 2026 el Samsung Galaxy A05 **SM-A055M** TCE con `A055MUBUGDZB2` y cargador desbloqueado mostró las siete franjas del perfil `minimal` de EDK II AARCH64. Tras restaurar la imagen original de `boot`, el mismo teléfono volvió a Android 15 con ADB autorizado.

## Qué llegó a ejecutarse

En la parte superior del panel, sobre la pantalla del cargador de Samsung, aparecieron tres grupos de franjas blancas. Cada punto del arranque escribe en sus propios 256 KiB. Las etapas posteriores conservan las marcas anteriores.

| Franjas | Autor de la señal | Qué se puede concluir |
| --- | --- | --- |
| 1 ancha | [SEC](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/blob/ff40d02d6b3b3821407fa9bb79adcdbb2aa7d9e8/A05Pkg/Sec/Sec.c#L218) | La entrada directa AArch64 funcionó. SEC procesó el DTB y eligió la región de trabajo. |
| 2 medianas | [SEC después de configurar la MMU](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/blob/ff40d02d6b3b3821407fa9bb79adcdbb2aa7d9e8/A05Pkg/Sec/Sec.c#L259-L284) | La nueva pila y la información de pantalla en los HOB funcionaron con la traducción de memoria activa. |
| 4 finas | [A05DxeEntry](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/blob/ff40d02d6b3b3821407fa9bb79adcdbb2aa7d9e8/A05Pkg/Drivers/A05Dxe/A05Dxe.c#L19-L32) | DXE Core despachó el controlador de la placa y el panel presentó su patrón. |

El [código de dibujo](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/blob/ff40d02d6b3b3821407fa9bb79adcdbb2aa7d9e8/A05Pkg/Library/A05DiagnosticLib/Diagnostic.c) exige una reserva de `0xfb0000` bytes en `0x75e50000`. Los tres grupos ocupan los primeros 768 KiB. Se conservó el resto del logotipo. La pantalla ya estaba inicializada por LK. No se reprogramaron los relojes ni el panel.

Este firmware limita DXE a **64 MiB**. El controlador termina esperando en `WFE`. No incluye BDS, Shell, una aplicación EFI, un controlador de almacenamiento ni una orden de apagado. El observador indicó que el equipo se apagó después de la foto. Se desconoce la causa. La señal tampoco distingue entre EL1 y EL2. Quedan por identificar el mapa completo de RAM y la propiedad exacta del DTB que seleccionó el framebuffer.

## Comprobar la observación

La foto original permanece privada. Se publican [los extremos de las franjas medidos en siete columnas](results/a05-dxe-bands.json). En cada columna hay siete intervalos. Las medianas de las distancias entre sus inicios son **170, 87, 88, 44, 44 y 45 píxeles de la foto**, coherentes con la proporción 4, 2, 2, 1, 1, 1 que produce el firmware. Las columnas evitan la cámara frontal. Los intervalos son semiabiertos y se miden después de aplicar la orientación EXIF.

Para volver a medir el original con Pillow 11.1.0, o comprobar las coordenadas publicadas sin la foto, usar respectivamente los dos comandos siguientes desde la versión actual del repositorio.

```sh
python3 tools/check_dxe_photo.py "$FOTO_LOCAL" --rows 200 850 \
  --columns 756 907 1058 1179 1572 1724 1875
python3 -m unittest discover -s tests -p 'test_dxe_evidence.py'
```

El [medidor](../tools/check_dxe_photo.py) exige al menos 200 en cada canal RGB, descarta destellos de menos de cuatro píxeles y tolera un 12 % de desviación en los períodos. La prueba pública comprueba la geometría de las medidas. Verificar su extracción requiere la foto. La asociación con el diagnóstico depende también de los archivos y del registro del ensayo.

## Identidad del firmware

La revisión [ff40d02](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/tree/ff40d02d6b3b3821407fa9bb79adcdbb2aa7d9e8) reproduce las [siete secciones ejecutables](results/a05-dxe-code.json) de este ensayo. Se usó GCC AArch64 14.2.0 y [EDK II 2970e569](https://github.com/tianocore/edk2/tree/2970e5699ba6267f3384ffab20f96647578aebc8), sin BootShim ni UART.

| Archivo local | Bytes | SHA-256 |
| --- | ---: | --- |
| FD mínimo | 3 145 728 | `054d744a484c6fb0d777cacd166c899825ecbe743cb150e3ac5ce4082e73a15b` |
| `boot.img` de diagnóstico | 98 304 | `ba91255b6b3cd2c4feb28d8a72b7f22e58ddf87d02aca9aad1535d9d6213c9f3` |
| TAR de diagnóstico | 102 400 | `6f77b4edf7b5a8a08e357211871ecbde958884e2d4a4e307ddce82e086579cfa` |
| `boot.img` original | 33 554 432 | `40b8e6d688dcaaf1414ff9777e89cbfb2f19241d79be56970cd4246ad9be84d4` |
| TAR de restauración | 33 556 480 | `3a61ef915de0b8d4ecc67be4d9240f7c3b512ef3111347ff9b834e88395fcd0f` |

Para repetir la compilación sin modificar el checkout, preparar el árbol de TianoCore y BaseTools como indica el [README](../README.md). En Linux, con `EDK2` como ruta absoluta de ese árbol, ejecutar desde la raíz del proyecto lo siguiente.

```sh
set -e
lab=$(mktemp -d)
mkdir "$lab/src"
git archive ff40d02d6b3b3821407fa9bb79adcdbb2aa7d9e8 | tar -xf - -C "$lab/src"
SOURCE_DATE_EPOCH=1788134400 python3 "$lab/src/tools/build_sec_qemu.py" \
  --phone --release --edk2 "$EDK2" --workspace "$lab/ws"
fd="$lab/ws/Build/GalaxyA05/RELEASE_GCC/FV/GALAXY_A05.fd"
python3 tools/check_dxe_code.py "$fd" --reference docs/results/a05-dxe-code.json
python3 tests/check_phone_entry.py "$fd"
```

En dos compilaciones limpias coincidieron el perfil, la entrada y cada sección `.text` de SEC y de los seis módulos DXE. El SHA-256 del FD completo cambió. Las rutas de depuración se incrustan en las imágenes y [BaseTools genera valores aleatorios de protección de pila](https://github.com/tianocore/edk2/blob/2970e5699ba6267f3384ffab20f96647578aebc8/BaseTools/Source/Python/build/build.py#L291-L306). Al repetir con la ruta original, SEC coincidió byte por byte y en cada ejecutable DXE variaron ocho bytes de datos de protección de pila. Las comparaciones de código no sustituyen la [verificación de los archivos íntegros](paquetes.md).

El TAR usado en el ensayo se verificó localmente y pasó 64 [casos de entrada en QEMU](emulacion.md#entrada-directa-del-diagnóstico-mínimo) con dos árboles. En 24 se alcanzó DXE y en 40 SEC rechazó la entrada según lo previsto. Solo la observación del panel procede de la ejecución física de EDK II.

## Retorno a Android

Se comprobó la tabla de fábrica contra cuatro capturas previas y se cotejaron los enlaces de Android. Samloader 2.2.0 por VCOM recibió dos TAR, cada uno con un solo `boot.img`, en sesiones separadas de Download Mode. El diagnóstico y la restauración terminaron con código 0. El segundo registro indica 32 MiB, cierre de sesión y solicitud de reinicio. No se solicitó borrar datos ni se envió el AP completo.

Tras el reinicio, ADB confirmó `sys.boot_completed=1`, `ro.build.PDA=A055MUBUGDZB2`, `ro.bootimage.build.version.incremental=A055MUBUGDZB2`, `ro.boot.bootreason=reboot,download`, `device_provisioned=1` y `user_setup_complete=1`. Se volvió a comprobar la [memoria en Android](results/android-ram.json). No se leyó la partición instalada byte por byte ni se inspeccionaron archivos personales.

**Existe riesgo de pérdida de datos.** En el intento anterior con `c390bee`, sin señal confirmada, el equipo terminó en Recovery y después se registró un borrado. El resultado de esta prueba del perfil mínimo no garantiza una restauración sin pérdidas en otro intento.
