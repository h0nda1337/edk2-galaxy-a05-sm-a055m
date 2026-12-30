# Pantalla heredada de LK en el SM-A055M

## El problema que reproduce la prueba

En el [CPH2205](https://github.com/h0nda1337/oppo-reno5-lite-cph2205-edk2-uefi/blob/f45d24d96c667ca384abc54dc34cda3de6b1b47f/docs/RECOVERY_DIAGNOSTICS.md#L70-L85) se observó que la propiedad nativa `/chosen/atag,videolfb` coincidía con el framebuffer activo y las propiedades separadas señalaban otra zona. Esto dio una hipótesis comprobable para el Galaxy A05.

| Evidencia del SM-A055M TCE A055MUBUGDZB2 | Base | Tamaño |
| --- | --- | --- |
| Propiedades separadas en el DTB de fábrica con overlay 0 | `0x7e605000` | `0x017e8000` |
| Reserva de pantalla registrada por LK al arrancar Android | `0x75e50000` | `0x00fb0000` |

El árbol de fábrica tiene `atag,videolfb-islcm_inited = 0`. Tras arrancar Android, el directorio `/proc/device-tree/chosen` mostró además una propiedad nativa de 60 bytes. El acceso por ADB permitió comprobar su tamaño. Los valores del árbol en vivo quedaron sin leer.

El módulo `lib/modules/mediatek-drm.ko` del ramdisk de proveedor de esta compilación contiene `_parse_tag_videolfb`. La función consulta la propiedad nativa y lee la dirección a partir del byte 0, la frecuencia a partir del 12, el tamaño a partir del 16 y el nombre a partir del 20. El SHA-256 del módulo examinado localmente es `1afb3c7f21f6e1e96550056c551d7f00586c2dc58ba32506e0b750aea8c68058`. El campo de detección del panel en el byte 8 se interpreta siguiendo la [estructura del proyecto CPH2205](https://github.com/h0nda1337/oppo-reno5-lite-cph2205-edk2-uefi/blob/f45d24d96c667ca384abc54dc34cda3de6b1b47f/OppoReno5LitePkg/Library/OppoHandoffLib/OppoHandoffLib.c) y el registro de LK. Esta interpretación sigue pendiente de confirmación con el DTB de entrada del A05.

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

La prueba mide escrituras en RAM emulada. En el A05 aún falta saber si el cargador llega a ejecutar el firmware y si el controlador de pantalla presenta esa superficie. Una pantalla sin franjas por sí sola no permite distinguir esos dos casos.
