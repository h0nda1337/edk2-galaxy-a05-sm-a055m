# UEFI Shell y pantalla virtual del A05

El perfil `qemu-shell` arranca la [Shell de TianoCore](https://github.com/tianocore/edk2/tree/2970e5699ba6267f3384ffab20f96647578aebc8/ShellPkg/Application/Shell) desde el volumen del firmware. Se puede escribir desde una terminal y comprobar los píxeles del panel virtual. [Ver la captura completa de la prueba DEBUG](assets/qemu-shell.png).

## Repetir la prueba

Partir de la [compilación de EDK II](../README.md) y del [emulador con el GIC del A05](emulacion.md#preparación). Usar en `EDK2` la ruta al árbol de TianoCore fijado en `sources.lock.json`. En `EMU` se indica la ruta al ejecutable de QEMU adaptado. El árbol de prueba mínimo está en el repositorio.

```sh
python3 tools/build_sec_qemu.py --edk2 "$EDK2" --phone --services qemu-shell
FD=build/sec-phone-services-qemu-shell/Build/GalaxyA05-LabShell/DEBUG_GCC/FV/A05_LAB_SHELL.fd
python3 tests/check_phone_shell.py --a05-emulator "$EMU" "$FD" --capture build/a05-shell.png \
  --capture-handoff build/a05-handoff.png
```

Para abrir una sesión interactiva, usar una terminal de al menos 80 columnas y 50 filas.

```sh
python3 tests/check_phone_shell.py --a05-emulator "$EMU" "$FD" --interactive
```

Probar `mode`, `memmap` y `ver`. Con `exit 0`, la Shell devuelve el control a BDS y la CPU espera. Para salir de QEMU, pulsar Ctrl+A y después X. La sesión usa el puerto serie virtual PL011. El único sistema de archivos es el volumen de firmware de solo lectura, sin discos ni red. Para ejecutar el conjunto de pruebas con el DTB local, añadir `local/board.dtb` después de `"$FD"`. Para RELEASE, compilar con `--release` y sustituir `DEBUG_GCC` por `RELEASE_GCC`.

## Cómo interpretar la RAM

Estos valores proceden de una ejecución DEBUG en EL1 con la máquina de 4 GiB. Los recuentos libres dependen de los módulos cargados y del momento de la consulta.

| Medición | MiB | Cómo se obtiene |
| --- | ---: | --- |
| Bancos declarados | 3 631,238 | 929 597 páginas en 20 rangos del DTB |
| Páginas reservadas dentro de esos bancos | 25,371 | 6 495 páginas |
| Total de `memmap` | 3 605,867 | Bancos menos reservas |
| Libres durante A05SelfTest | 3 593,766 | `GetMemoryMap` antes de iniciar la Shell |
| Libres durante `memmap` | 3 591,785 | 919 497 páginas, 3 766 259 712 bytes |
| Memoria convencional al terminar los servicios de arranque | 3 591,570 | Mapa entregado al cargador de prueba en una sesión separada |

El [comando de TianoCore](https://github.com/tianocore/edk2/blob/2970e5699ba6267f3384ffab20f96647578aebc8/ShellPkg/Library/UefiShellDebug1CommandsLib/MemMap.c) muestra en «Total Memory» un entero en MB y el valor en bytes. La tabla convierte los bytes a MiB. La diferencia entre los 4 GiB de la máquina y la suma de los bancos ya queda fuera del inventario de SEC. Solo se descuentan las reservas que se solapan con bancos declarados. El perfil de placa mantiene su [límite de 64 MiB para DXE](emulacion.md#cuánta-ram-ve-el-firmware).

## Qué se comprueba

1. El [arnés](../tests/shell_fixture.py) añade bajo `/chosen` un [simple-framebuffer](https://www.kernel.org/doc/Documentation/devicetree/bindings/display/simple-framebuffer.yaml) de 720 × 1600, formato `x8r8g8b8` y paso de 2880 o 2944 bytes por fila. SEC valida esos datos, el framebuffer heredado y las reservas del ensayo de RAM antes de dibujar.
2. El [controlador propio](../A05Pkg/Drivers/A05Gop/Gop.c) publica un único modo del [protocolo GOP](https://uefi.org/specs/UEFI/2.11/12_Protocols_Console_Support.html). La biblioteca `FrameBufferBltLib` realiza las operaciones de dibujo. Los controladores de consola de TianoCore envían texto al panel y al puerto serie virtual.
3. [BDS](../A05Pkg/Drivers/A05Bds/Console.c) conecta ambas consolas, selecciona 80 × 50 y muestra la medición de A05SelfTest. Resuelve la ruta completa de cada aplicación en el volumen de firmware y la entrega a `LoadImage`.
4. La [prueba](../tests/check_phone_shell.py) escribe comandos por serie y valida la respuesta, el mapa completo de `memmap`, las marcas de ejecución, la integridad del DTB y el retorno de la aplicación. Mediante QMP lee la superficie antes y después de los comandos. Compara los píxeles visibles de los dos pasos de fila y verifica las guardas a ambos lados.
5. Cada árbol y compilación cubre cuatro regresos a BDS, cuatro salidas de los servicios de arranque y 26 rechazos de descripciones inválidas en EL1 y EL2. Con el árbol público y el reconstruido de fábrica en DEBUG y RELEASE se completaron 136 casos, incluidos 16 regresos satisfactorios a BDS y 16 traspasos al cargador.

## Probar la entrega de memoria a un cargador

En la sesión interactiva se puede ejecutar [A05Handoff.efi](../A05Pkg/Applications/Handoff/Handoff.c). El controlador oficial [FvSimpleFileSystemDxe](https://github.com/tianocore/edk2/tree/2970e5699ba6267f3384ffab20f96647578aebc8/MdeModulePkg/Universal/FvSimpleFileSystemDxe) expone los archivos EFI de ese mismo volumen en `FS0:`.

```text
map -r
ls fs0:\A05Handoff.efi
fs0:\A05Handoff.efi
```

La aplicación guarda el modo GOP, registra la notificación de salida y pide el mapa con `GetMemoryMap`. A continuación invoca [ExitBootServices](https://uefi.org/specs/UEFI/2.11/07_Services_Boot_Services.html#efi-boot-services-exitbootservices). En una sesión nueva se puede usar `fs0:\A05Handoff.efi -retry` para que la primera clave caduque al asignar una página adicional. Tras recibir `EFI_INVALID_PARAMETER`, el cargador vuelve a pedir el mapa y usa la clave nueva. En ambos casos se exige una sola notificación de salida.

Al finalizar ya no se puede escribir en la Shell. El cargador consulta la hora mediante los servicios de ejecución, pinta una [franja verde](assets/qemu-handoff.png) en el caso normal o azul tras reintentar y deja la CPU en espera. Usa la dirección y el paso de fila guardados antes de salir. La franja aparece en la captura de QMP. Para cerrar la máquina virtual desde el terminal, usar Ctrl+A y después X.

El [verificador](../tests/exit_report.py) lee en `x19` la dirección del informe de 128 bytes. En la misma página se guarda el mapa de la primera aplicación y en las 16 siguientes se reserva espacio para el mapa final. La prueba contrasta los rangos, el tipo de memoria del cargador y de las tablas, las dos sumas CRC, la retirada de las interfaces de arranque y la posición de la franja. El código de A05SelfTest se comprueba contra el primer mapa porque sus páginas se pueden reasignar cuando la aplicación devuelve el control.

Esta prueba finaliza en la aplicación de laboratorio. Todavía queda arrancar un sistema operativo y comprobar el traspaso físico.

El formato y el paso de fila se proporcionan expresamente para QEMU. Queda pendiente medirlos en el traspaso real de LK. La captura procede de la memoria de la máquina virtual. El panel del SM-A055M, el controlador de pantalla MediaTek y la entrada física todavía necesitan pruebas. El [empaquetador](paquetes.md) rechaza este perfil.
