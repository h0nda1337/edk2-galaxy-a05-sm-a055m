# Ensayo de registros para el enlace de P15

El ensayo `-timing` de la Shell de QEMU traduce la [secuencia lógica](cambio-enlace.md) a siete palabras del controlador MediaTek y cinco tipos de órdenes de tarjeta. Permite comprobar qué cambia al variar el reloj, el flanco y los retardos. **Todas las respuestas proceden de RAM.** La prueba carece de acceso al controlador físico, a los relojes y al almacenamiento. La aplicación exige el perfil de laboratorio, excluido del empaquetador de Android.

La [captura física de P15](reloj-emmc.md) fija `CFG=0x02200199`, PCW `0xEC4EC`, posdivisor 2, capacidad, revisión 8 de EXT_CSD, tipo `0x57`, `HS_TIMING=1` y 100 ms para CMD6. Los 1,8 V de señal y 700 mV de núcleo, el divisor de entrada 8, el registro inicial de estrobo tomado del árbol y las ventanas de calibración son hipótesis del laboratorio. Los 47 999 985 y 191 999 939 Hz son etiquetas nominales redondeadas hacia arriba. La velocidad real y el estado eléctrico del A05 siguen pendientes de medición.

## Campos comprobados

[El auditor de la PC](../tools/check_msdc_timing.py) comprueba el DTB y el módulo de fábrica de la compilación `A055MUBUGDZB2`. Parte de la asociación entre el nodo de MSDC0 y la ficha de compatibilidad de MT6768. Contrasta los operandos que seleccionan campos, los saltos relevantes y la llamada de muestreo de EXT_CSD. Conserva solo [las máscaras y las huellas](results/a05-msdc-timing.json). Esto identifica rutas del código de Samsung sin demostrar que One UI las ejecutara en una sesión concreta.

* **Reloj.** En la disposición de 12 bits, CKDIV ocupa 19–8, CKMOD ocupa 21–20 y el bit 22 habilita el camino rápido de HS400. El [cálculo de MediaTek en Linux](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L822-L887) distingue la ruta SDR de las rutas DDR. El [modelo](../A05Pkg/Library/A05StrobeLib/TimingSim.c) selecciona los divisores antes de redondear la frecuencia. Las imágenes intermedias eliminan CKPDN y CKSTB. Este último se trata como indicador de lectura. Solo se acepta la confirmación final del modelo, con un límite de 100 000 sondeos y 20 ms, salvo los 100 ms de CMD6.
* **HS200.** Con [el valor de temporización 9](https://github.com/torvalds/linux/blob/v6.6/include/linux/mmc/host.h#L53-L60), la ruta conjunta estudiada cambia el bit 1 de IOCON, el 3 de PATCH0 y el 25 de PATCH2. Se conservan los bits ajenos al ajuste. El ensayo usa las dos etapas de [retardo de comando y datos](enlace-emmc.md#calibración-simulada-de-hs200) de la placa. Elige el centro de una franja dentro de un banco.
* **HS400.** Los dos puntos de la ruta TOP estudiada usan el campo 14–10 del registro de estrobo en el desplazamiento 12. Se ensayan 32 posiciones de DLY1, con DLY3 constante. El ensayo conserva el ajuste de HS200 hasta el regreso final a DDR52.

| Etapa modelada | CKMOD | CKDIV | Bit 22 | CFG con reloj activo |
| --- | ---: | ---: | ---: | --- |
| DDR52 heredado | 2 | 1 | 0 | `0220019B` |
| SDR y entrada lenta a HS200 | 0 | 2 | 0 | `0200029B` |
| HS200 rápido | 0 | 0 | 0 | `0200009B` |
| HS400 rápido | 3 | 0 | 1 | `0270009B` |
| HS400 lento antes del regreso | 3 | 1 | 0 | `0230019B` |

## Qué se confirma en cada paso

La [interfaz de simulación](../A05Pkg/Include/Library/A05TimingSim.h) exige una respuesta completa antes de continuar. El coordinador genera **529 pasos** al incluir la habilitación y el cierre, 31 intercambios de control y verificación, 392 muestras de CMD21 y 104 muestras del estrobo. El [formato de las órdenes](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/host/mtk-sd.c#L928-L994) distingue R1, R1b, tamaño de bloque y AutoCMD23. El bit 13 de escritura de datos se mantiene a cero.

La [codificación de CMD6](https://github.com/torvalds/linux/blob/v6.6/drivers/mmc/core/mmc_ops.c#L578-L583) queda limitada a los índices 183 y 185 con los [valores de modo y ancho](https://github.com/torvalds/linux/blob/v6.6/include/linux/mmc/mmc.h#L323-L358). Se simulan exclusivamente los cambios de ancho y temporización de la tarjeta. CMD13 emplea RCA virtual 1. CMD8, CMD21 y CMD18 devuelven una copia sintética de EXT_CSD, un patrón de 128 bytes y una página de 4096 bytes situada en el primer LBA de la partición ficticia `super`. Ningún argumento de usuario elige un sector. El controlador comprueba todo EXT_CSD salvo BUS_WIDTH, de solo escritura.

Se exige coincidencia de las siete palabras, reposo, tamaño completo y estado esperado. Cada byte de la lectura de registros se prepara con el complemento del valor previsto. Con un búfer inicializado a cero, la omisión de un cero en IOCON llegó a pasar inadvertida durante el desarrollo. La prueba actual omite por separado cada byte y altera individualmente cada bit. Solo puede descartarse como punto de calibración una respuesta explícita de CRC de datos recuperado, con reposo, estado y registros ya verificados. Un error de transporte sin clasificar detiene la secuencia.

El único error de integridad que permite continuar es una página distinta en HS400 con reposo y entrega completos. Se vuelve a DDR52 y se exige la coincidencia de tarjeta, página y registros, incluido el cierre `02200199`. Aun con ese regreso confirmado se rechaza el resultado del ajuste. Ante un estado incierto se interrumpe el ensayo sin deducir una secuencia inversa. El modelo no resuelve la recuperación eléctrica en el dispositivo.

## Resultados y reproducción

[Resultados en QEMU](results/qemu-msdc-timing.json). Por compilación se cotejan seis trazas completas con [la referencia en Python](../tests/check_msdc_timing_replay.py) y 158 157 casos del [ejecutable AArch64](../tests/ReplayMsdcTiming.c). Las 44 aceptaciones incluyen 32 condiciones iniciales y 12 cambios del byte de solo escritura. Hay 154 017 rechazos sin regreso confirmado y 4096 rechazos de la página intermedia tras comprobar el retorno. Entre los primeros se incluyen 14 812 omisiones y 118 496 cambios de un bit en las siete palabras.

La [aplicación de la Shell](../A05Pkg/Applications/Handoff/TimingTest.c) verifica un recorrido y cinco fallos por ejecución. Los 24 arranques sin discos cubren dos compilaciones, dos árboles, tres distribuciones de RAM y entrada por EL1 y EL2. En cada arranque el comando rechaza un argumento extra y ejecuta dos veces las seis pruebas. Para usarlo a mano tras `map -r`, introducir `fs0:\A05Handoff.efi -timing`.

Se requieren los [prerrequisitos de la Shell](consola.md), `qemu-aarch64`, el [emulador de la placa](emmc.md#repetir-en-la-pc) en `EMU` y el DTB de fábrica. Conservar los objetos de compilación. El auditor estático adicional utiliza el módulo local verificado de la misma compilación, que permanece fuera del repositorio.

```bash
python3 tools/check_msdc_timing.py --dtb "$STOCK/board.dtb" --modules "$MODULES" > timing-board.json
diff -u docs/results/a05-msdc-timing.json timing-board.json
ws=$(mktemp -d)
python3 tools/build_sec_qemu.py --phone --services qemu-shell --edk2 "$EDK2" --workspace "$ws"
python3 tools/build_sec_qemu.py --phone --services qemu-shell --edk2 "$EDK2" --workspace "$ws" --release
lab="$ws/Build/GalaxyA05-LabShell"
python3 tests/check_msdc_timing_replay.py --edk2 "$EDK2" --a05-emulator "$EMU" \
  --dtb "$STOCK/board.dtb" "$lab/DEBUG_GCC/FV/A05_LAB_SHELL.fd" "$lab/RELEASE_GCC/FV/A05_LAB_SHELL.fd"
python3 -B -m unittest discover -s tests -p test_msdc_timing.py
```

Las huellas de FD y objetos pueden cambiar con las rutas y herramientas del entorno. Las seis trazas, los campos, los recuentos y las condiciones de aceptación son las referencias de comportamiento. Un paso de esta prueba no autoriza un cambio físico de modo ni acredita el caudal de One UI.
