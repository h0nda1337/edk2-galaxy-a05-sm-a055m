# Primer arranque de Windows 11 ARM64 en QEMU

El [ensayo posterior con un miniport ARM64](controlador-windows.md) logró llegar a la pantalla de región sin el controlador USB virtual. Esta página conserva los resultados anteriores para poder comparar.

El 31 de diciembre de 2026, **Windows 11 Pro ARM64 llegó a la selección de país después de reiniciarse** con un volumen NTFS de 24 GiB. En los dos arranques, EDK II leyó el disco por el modelo MSDC. Al terminar los servicios de arranque, Windows siguió usando el mismo disco por un controlador USB xHCI de QEMU.

El ensayo fue virtual. **El Galaxy A05 físico sigue sin una ruta de almacenamiento validada para Windows.** Se detuvo la prueba en la primera pregunta de configuración, sin confirmar la región. El escritorio queda pendiente.

## Qué cambia al terminar los servicios de UEFI

| Prueba | Resultado observado |
| --- | --- |
| WinPE ARM64 desde la eMMC simulada | Arrancó en RAM como `X:`. En el perfil de placa, el host de prueba apareció con código 28 y WinPE no enumeró discos fijos. |
| Windows completo, solo MSDC de lectura | EDK II leyó 52 619 264 bytes, incluidos 46 602 240 de NTFS. Tras `ExitBootServices`, Windows se detuvo con [INACCESSIBLE_BOOT_DEVICE (0x7B)](https://learn.microsoft.com/en-us/windows-hardware/drivers/debugger/bug-check-0x7b--inaccessible-boot-device). |
| Windows completo, USB virtual desde el inicio | Con xHCI sobre PCIe, Windows llegó a la selección de país. El volumen compacto pasó de 7,05 a 9,08 GiB asignados en NTFS después del apagado. |
| Windows completo, MSDC seguido de USB | Un único disco virtual conservó los cambios durante el reinicio. El firmware usó PIO y Windows usó xHCI descrito por ACPI, sin PCIe. Volvió a aparecer la selección de país. |

En el último ensayo, el modelo deshabilitó su interfaz PIO al salir de UEFI. Los contadores del emulador separan las transferencias USB de las lecturas del firmware.

| Paso | BCD | Bytes por MSDC | De ellos en NTFS | Bytes USB durante UEFI |
| --- | ---: | ---: | ---: | ---: |
| Preparación | 16 KiB | 52 619 264 | 46 602 240 | 0 |
| Tras el reinicio | 24 KiB | 50 114 560 | 44 032 000 | 0 |

La primera versión del firmware de laboratorio exigía un BCD de 16 KiB y falló al reiniciar. Windows había ampliado el archivo a 24 KiB. Se verificaron el gestor EFI y los destinos de arranque sin conexión. Tras admitir ambos tamaños se repitió la segunda etapa y después el ciclo completo desde una imagen limpia.

La selección de país se observó a los 46 min 47 s en el ciclo completo y a los 53 min 31 s en el control USB. Son tiempos de emulación con carga variable en el anfitrión. La sesión sin PCIe se cerró desde QEMU y se descartaron los cambios. Las cifras de ocupación proceden del control USB tras apagar Windows.

## Cómo comprobar los resultados

Se usaron QEMU 10.0.13, ocho Cortex-A55 virtuales y 4 GiB de RAM. El firmware de laboratorio se basó en [`9e7a4a1`](https://github.com/h0nda1337/edk2-galaxy-a05-sm-a055m/tree/9e7a4a1c6ae1855bb53ea0b64a195e841fc537b9). WinPE aplicó la imagen 24H2, compilación 26100.4349, índice 6 en español de México, con [DISM y Compact OS](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/compact-os?view=windows-11). [BCDBoot](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/bcdboot-command-line-options-techref-di?view=windows-11) preparó el arranque UEFI.

La GPT de prueba reproduce la capacidad observada en [P15](hardware-emmc.md#p15-en-el-teléfono), 122 142 720 sectores de 512 bytes. Contiene una ESP FAT32 de 260 MiB, una MSR de 16 MiB y NTFS desde el sector 567 296. Se verificaron ambas GPT y la copia del sector de arranque de NTFS. La capa temporal no aportó bloques a los 34 786 MiB de control que siguen a NTFS. Ese intervalo sintético no indica cuánto espacio tiene libre Android.

La comprobación se ejecuta con Python 3 desde la raíz del repositorio.

```sh
python3 tests/test_windows_handoff.py
```

La [prueba](../tests/test_windows_handoff.py) coteja los [eventos y contadores publicados](results/qemu-windows-arm64.json) de UEFI y QEMU, la geometría y la actividad USB tras el reinicio. Comprueba la coherencia de la traza guardada. La observación de la pantalla se hizo en el laboratorio local. El repositorio no distribuye el entorno de arranque de Windows, los discos ni los medios de Microsoft.

## Qué falta en el A05

El xHCI virtual es un control experimental. El árbol de fábrica describe `mediatek,mt6768-mmc` y `mediatek,mt6768-usb20`. En los INF de la imagen probada no se identificó un controlador ARM64 específico para esos dispositivos. El fallo 0x7B en el modelo tampoco identifica por sí solo el motivo de un hipotético fallo físico.

La siguiente prueba de menor riesgo sería [WinPE en RAM](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/winpe-intro?view=windows-11). Requiere validar el mapa real de memoria, las tablas ACPI y un medio legible. El WIM de prueba ocupó 313,78 MiB y el diagnóstico físico actual reserva 64 MiB para DXE. Para usar Windows desde el almacenamiento interno también debe funcionar el controlador de arranque de Windows. Esta prueba mantuvo intactas las particiones del teléfono.
