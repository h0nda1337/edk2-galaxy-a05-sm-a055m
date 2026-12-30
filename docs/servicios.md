# BDS y prueba de los servicios UEFI

El [perfil mínimo probado en el teléfono](hardware.md) se detiene en DXE. Los resultados de esta página se obtuvieron en QEMU. Los perfiles de servicios dejan que DXE Core continúe hasta BDS, la fase de selección de arranque. El controlador [A05Bds](../A05Pkg/Drivers/A05Bds/Bds.c) carga la aplicación de diagnóstico desde su ruta completa en el volumen de firmware de la placa. El perfil de consola inicia también la Shell de TianoCore desde el mismo volumen. La separación de etapas se inspira en la [experiencia del CPH2205](https://github.com/h0nda1337/oppo-reno5-lite-cph2205-edk2-uefi/blob/f45d24d96c667ca384abc54dc34cda3de6b1b47f/docs/NATIVE_FIRMWARE.md).

## Qué ejecuta la prueba

1. SEC compara las direcciones y tamaños de los registros de interrupción con el perfil compilado. También examina el método PSCI, el estado de los nodos y la lista de interrupciones del temporizador. Si el árbol no concuerda, detiene el arranque antes de configurar el controlador.
2. DXE ejecuta los controladores de TianoCore. BDS comprueba la publicación de los 13 protocolos de arquitectura requeridos por [DXE Core en la revisión fijada](https://github.com/tianocore/edk2/blob/2970e5699ba6267f3384ffab20f96647578aebc8/MdeModulePkg/Core/Dxe/DxeMain/DxeProtocolNotify.c#L22-L34).
3. BDS llama a [`LoadImage` y `StartImage`](https://uefi.org/specs/UEFI/2.11/07_Services_Boot_Services.html) para ejecutar [A05SelfTest](../A05Pkg/Applications/SelfTest/SelfTest.c). La aplicación comprueba su protocolo de imagen cargada, asigna una página, verifica que aparezca en el mapa y la libera. Crea una variable volátil propia, verifica su valor, la elimina y comprueba que desapareció. También lee el reloj virtual y espera un evento de temporizador de 30 ms.
4. Una vez superadas esas comprobaciones, la aplicación añade ocho franjas finas si existe una pantalla válida. Devuelve `EFI_SUCCESS` al BDS. La traza distingue el inicio de la aplicación, la ejecución de las pruebas y el retorno satisfactorio. El monitor comprueba además que llegó una interrupción durante la prueba de temporizador.

Las variables se guardan en RAM y el reloj se inicializa a partir de `SOURCE_DATE_EPOCH`. La prueba no mide el reloj físico de Samsung, no ejecuta una actualización por cápsula y no solicita un reinicio. Una [prueba aparte de la Shell](consola.md#apagado-y-reinicio-en-el-emulador) verifica las peticiones de apagado y reinicio exclusivamente en QEMU. El perfil carece de controladores de almacenamiento del teléfono.

## Perfiles y límites de la evidencia

| Perfil | GICD | GICR | Método PSCI | Alcance de la prueba en QEMU |
| --- | --- | --- | --- | --- |
| `board` | `0x0c000000` | `0x0c040000` | SMC | Paradas y errores con QEMU estándar. Aplicación EFI en EL1 y EL2 con [el emulador adaptado](emulacion.md) |
| `qemu-el1` | `0x08000000` | `0x080a0000` | HVC | Arranque de la aplicación desde EL1 |
| `qemu-el2` | `0x08000000` | `0x080a0000` | SMC | Arranque de la aplicación desde EL2 |
| `qemu-ram` | `0x0c000000` | `0x0c040000` | SMC | [RAM ampliada](emulacion.md#ram-ampliada-en-el-emulador) en EL1 y EL2, solo con el emulador adaptado |
| `qemu-shell` | `0x0c000000` | `0x0c040000` | SMC | [UEFI Shell y GOP](consola.md) en EL1 y EL2 con el emulador adaptado |
| `qemu-linux` | `0x0c000000` | `0x0c040000` | SMC | [Entrega a Linux por EFI](linux.md) con el kernel del A05 o el de Debian, solo en QEMU |
| `qemu-ramboot` | `0x0c000000` | `0x0c040000` | SMC | [Kernel e initrd desde RAM](linux.md#arrancar-el-kernel-del-a05-desde-ram) mediante `LoadImage` y un `LoadFile2` propio del ensayo en QEMU |

El perfil de la placa usa el DTB de Samsung con los cambios de LK reconstruidos. Con QEMU estándar el arnés detiene el perfil `board` antes de despachar el controlador de interrupciones. Con `--a05-emulator` comprueba primero que el modelo ofrece las ventanas del A05. Los perfiles `qemu-el1` y `qemu-el2` conservan la descripción de RAM y pantalla del A05 y sustituyen los datos del GIC, del temporizador y de PSCI con los que la [máquina virt](https://www.qemu.org/docs/master/system/arm/virt.html) exporta en su DTB. **Los perfiles de QEMU son exclusivos para la PC.**

## Reproducción en Linux

Usar el checkout y las herramientas del [README](../README.md). El siguiente ejemplo compila en directorios separados por perfil. Las imágenes llevan nombres distintos para evitar confusiones.

```sh
EDK2=/ruta/al/checkout/edk2
for perfil in board qemu-el1 qemu-el2; do
  python3 tools/build_sec_qemu.py --phone --services "$perfil" --edk2 "$EDK2"
done

python3 tests/check_phone_services.py --profile board \
  build/sec-phone-services-board/Build/GalaxyA05-Services-0/DEBUG_GCC/FV/GALAXY_A05_SERVICES.fd
for nivel in 1 2; do
  python3 tests/check_phone_services.py --profile "qemu-el$nivel" \
    "build/sec-phone-services-qemu-el$nivel/Build/GalaxyA05-Services-$nivel/DEBUG_GCC/FV/A05_LAB_EL$nivel.fd"
done
```

Para probar con el DTB de fábrica, añadir `local/board.dtb` como último argumento del comprobador. Para repetir con optimizaciones de publicación, compilar con `--release` y sustituir `DEBUG_GCC` por `RELEASE_GCC`. En cada configuración se verifican ambos árboles. Con QEMU estándar el perfil de la placa cubre 40 casos. Cada perfil virtual cubre 40 casos, de los que 18 llegan a ejecutar la aplicación. El resto comprueba paradas controladas o rechazos explícitos. Ver también la [medición de RAM desde la aplicación](emulacion.md#cuánta-ram-ve-el-firmware).
