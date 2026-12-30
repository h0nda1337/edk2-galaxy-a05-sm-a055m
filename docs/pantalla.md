# Pantalla heredada de LK en el SM-A055M

En el [SM-A055M físico](hardware.md) se observaron los tres grupos de franjas del perfil mínimo sobre el logotipo de Samsung. La superficie heredada de LK permite mostrar el diagnóstico sin inicializar de nuevo el panel.

## El problema que reproduce la prueba

En el [CPH2205](https://github.com/h0nda1337/oppo-reno5-lite-cph2205-edk2-uefi/blob/f45d24d96c667ca384abc54dc34cda3de6b1b47f/docs/RECOVERY_DIAGNOSTICS.md#L70-L85) se observó que la propiedad nativa `/chosen/atag,videolfb` coincidía con el framebuffer activo y las propiedades separadas señalaban otra zona. Esto dio una hipótesis comprobable para el Galaxy A05.

| Evidencia del SM-A055M TCE A055MUBUGDZB2 | Base | Tamaño |
| --- | --- | --- |
| Propiedades separadas en el DTB de fábrica con overlay 0 | `0x7e605000` | `0x017e8000` |
| Reserva de pantalla registrada por LK al arrancar Android | `0x75e50000` | `0x00fb0000` |

El árbol de fábrica tiene `atag,videolfb-islcm_inited = 0`. Tras arrancar Android, el directorio `/proc/device-tree/chosen` mostró además una propiedad nativa de 60 bytes. El acceso por ADB permitió comprobar su tamaño. Los valores del árbol en vivo quedaron sin leer.

El módulo `lib/modules/mediatek-drm.ko` del ramdisk de proveedor de esta compilación contiene `_parse_tag_videolfb`. La función consulta la propiedad nativa y lee la dirección a partir del byte 0, la frecuencia a partir del 12, el tamaño a partir del 16 y el nombre a partir del 20. El SHA-256 del módulo examinado localmente es `1afb3c7f21f6e1e96550056c551d7f00586c2dc58ba32506e0b750aea8c68058`. El campo de detección del panel en el byte 8 se interpreta siguiendo la [estructura del proyecto CPH2205](https://github.com/h0nda1337/oppo-reno5-lite-cph2205-edk2-uefi/blob/f45d24d96c667ca384abc54dc34cda3de6b1b47f/OppoReno5LitePkg/Library/OppoHandoffLib/OppoHandoffLib.c) y el registro de LK. Esta interpretación sigue pendiente de confirmación con el DTB de entrada del A05.

## Geometría del panel en Android

El registro de LK identifica el panel `n28_ft8057s_dsi_vdo_hdp_dsbj_mantix`. Su identificador también figura en el árbol de fábrica y en `panel-wt-n28-dsbj-ft8057s-hdp-vdo.ko` del ramdisk de proveedor. El módulo examinado tiene SHA-256 `9ef984bc8345005af39999fda9bd82599346aafce59e0fd47dfe06ce695f0b40`. El modo predeterminado describe 720 × 1600, con reloj de 103 740 kHz y totales de 894 × 1934, unos 60 Hz. Android reportó el mismo tamaño físico mediante `wm size`.

Para repetir la comprobación con los dos módulos locales de esa versión se pueden consultar los símbolos con las herramientas de GNU para AArch64.

```sh
aarch64-linux-gnu-objdump -t "$PANEL" | grep default_mode
aarch64-linux-gnu-objdump -sj .rodata --start-address=0x5a0 --stop-address=0x5c0 "$PANEL"
aarch64-linux-gnu-objdump -d --disassemble=mtk_crtc_fill_fb_para "$DRM"
```

En esta versión el símbolo `default_mode` está en `.rodata+0x5a0`. Los primeros campos de [drm_display_mode](https://github.com/torvalds/linux/blob/v6.6/include/drm/drm_modes.h) son el reloj y las temporizaciones horizontales y verticales en little endian. En el módulo de pantalla, `mtk_crtc_fill_fb_para` lee la etiqueta de LK y redondea cada dimensión a múltiplos de 32. Con cuatro bytes por píxel, 736 píxeles por fila dan 2944 bytes. La cuenta de tres superficies de 1600 filas da 14 131 200 bytes y cabe en la reserva de 16 449 536.

Esto justifica probar en [QEMU](consola.md) tanto 2880 como 2944 bytes por fila. Los tres grupos visibles corresponden a los primeros 768 KiB de la reserva de LK. El orden de los canales de color sigue abierto.

## Paso de fila observado

En el primer arranque físico, la foto respalda **736 píxeles por fila, 2944 bytes**, incluidos 16 píxeles fuera del ancho visible. Es una estimación geométrica para este arranque. El controlador de pantalla no se consultó directamente.

La [rutina de dibujo](../A05Pkg/Library/A05DiagnosticLib/Diagnostic.c) alterna palabras de 32 bits en memoria lineal. Si el cambio cae en medio de una fila, el borde de la franja da un salto de una fila en la columna `índice_de_palabra % paso_en_píxeles`. Ese salto mide unos dos píxeles en la fotografía. Se excluyeron el primer borde cerca del recorte de la cámara y el último cerca del bisel.

El [medidor](../tools/check_lk_pitch.py) busca el salto descendente más marcado en cada uno de los once bordes restantes, compensando la inclinación de la foto. Convierte la posición predicha en pantalla a coordenadas de la foto mediante una aproximación de los bordes del panel. Entre los 81 pasos enteros de 720 a 800, solo 736 explica los once saltos con un margen de 20 píxeles de la foto. El error mediano es 3 y el máximo es 11. Con 720, el error mediano es 299. [Coordenadas y resultados](results/a05-lk-pitch.json).

Para volver a medir se necesita la [foto privada original](hardware.md) y Pillow. El segundo comando vuelve a comparar las coordenadas públicas sin usar la imagen.

```sh
python3 tools/check_lk_pitch.py "$FOTO_LOCAL"
python3 -m unittest discover -s tests -p 'test_dxe_evidence.py'
```

## Qué permite una escritura

1. En una placa compatible con `mediatek,MT6768`, usar primero la propiedad nativa de 60 bytes en little endian. Exigir la dirección y el tamaño de LK y el campo de detección igual a 1. Si la propiedad está presente pero es inválida, omitir toda escritura.
2. Solo en ausencia de la propiedad nativa, aceptar las celdas separadas en big endian si coinciden la dirección y el tamaño y ambos indicadores de detección e inicialización valen 1.
3. Verificar el nodo habilitado `/reserved-memory/mblock-16-framebuffer`, su propiedad `no-map`, la ausencia de `reusable` y un único rango idéntico. Descartar solapamientos con otras reservas, firmware, DTB, initrd, RAM utilizable o dispositivos mapeados.
4. Limitar la señal al primer MiB. Evitar configurar registros del panel o suponer que la geometría del OPPO sirve para el Samsung.

## Qué significa cada franja

La idea de dejar una señal por etapa parte de las [pruebas nativas del CPH2205](https://github.com/h0nda1337/oppo-reno5-lite-cph2205-edk2-uefi/blob/f45d24d96c667ca384abc54dc34cda3de6b1b47f/docs/NATIVE_FIRMWARE.md). El A05 usa un patrón propio en escala de grises. Cada etapa escribe en una zona distinta de la superficie ya validada. Las franjas se hacen más estrechas a medida que avanza el arranque.

| Desplazamiento desde la base | Franjas blancas | Punto que se alcanzó |
| --- | --- | --- |
| `0x00000–0x3ffff` | 1 ancha | SEC validó el DTB y eligió el área de trabajo, aún con la pila temporal |
| `0x40000–0x7ffff` | 2 medianas | La nueva pila, los HOB y la activación de la MMU funcionaron |
| `0x80000–0xbffff` | 4 finas | DXE Core ejecutó el controlador de la placa |
| `0xc0000–0xfffff` | 8 más finas | [Aplicación EFI](servicios.md) tras superar las pruebas. El perfil mínimo conserva esta zona intacta |

La barrera de sincronización termina las escrituras de una etapa antes de continuar. La geometría y el formato del barrido todavía pueden afectar la apariencia en el panel real.

Los casos `hold-sec` y `hold-mmu` simulan una parada en cada punto inicial. Solo el arnés de QEMU coloca un bucle en la RAM de la máquina virtual tras la marca correspondiente. La comparación exige la secuencia exacta de marcas y el contenido esperado de las cuatro zonas, con una palabra de guarda a cada extremo. En los demás casos se ejecuta el FD sin esa intervención.

## Cómo interpretar el resultado

El [overlay de prueba](../tests/fixtures/a05m-lk.dtso) reconstruye la propiedad nativa y conserva los campos separados de fábrica. Con esta combinación el lector anterior omitía el patrón. El lector nuevo lo dibuja en QEMU. También se prueba el caso inverso con una propiedad nativa incorrecta y campos separados válidos. DXE debe alcanzar la firma posterior al diagnóstico y dejar la superficie intacta.

Estas pruebas de QEMU miden escrituras en RAM emulada. La [medición independiente de la foto](results/a05-dxe-bands.json) permite contrastar las marcas visibles en el teléfono. Una pantalla sin franjas, por sí sola, sería inconcluyente.
