# Comprobación de los discos virtuales de Windows ARM64

[Volver al controlador de Windows](controlador-windows.md) · [Contadores publicados](results/qemu-windows-msdc.json)

Esta prueba se limita al dispositivo de laboratorio `LABM0002` de QEMU. Comprueba las tres imágenes cerradas del experimento. No accede al teléfono. El disco virtual tiene una GPT sintética con 128 entradas en ambos extremos. Se mantiene separado del análisis de las [tablas del A05](respaldo-gpt.md).

## Qué se verifica

[check_windows_overlay.py](../tools/check_windows_overlay.py) abre una base inmutable, su capa de preparación y una capa de ejecución con esa preparación como padre. Exige tres archivos QCOW2 v3 regulares, geometría fija de 122 142 720 sectores de 512 bytes y clústeres de 64 KiB. Rechaza referencias inesperadas, capas adicionales, enlaces, instantáneas internas y archivos de datos externos. Verifica los SHA-256 de las dos entradas, comprueba las tres estructuras con `qemu-img check` sin reparación y vuelve a consultar los metadatos de archivo al terminar.

| Zona del disco virtual | Comprobación |
| --- | --- |
| Primer y último MiB | Coincidencia byte a byte con la base, MBR protector, cabeceras GPT, CRC de cabeceras y tablas, identidad y límites de las tres particiones, nombres y entradas vacías |
| ESP, LBA 2048 a 534527 | Se permiten clústeres procedentes de las capas de preparación y de ejecución |
| MSR, LBA 534528 a 567295 | Los 16 MiB coinciden con la base |
| NTFS, LBA 567296 a 50898943 | Se permiten clústeres de ambas capas. El sector de arranque coincide con su copia y declara la geometría esperada |
| 34 786 MiB posteriores a NTFS | Marcas de 4096 bytes con valores `A5` y `5A`, relleno nulo en sus clústeres y garantía de lectura a cero en el intervalo interior |

Se recorre el mapa completo de cada capa con `qemu-img map`. Cada extensión debe empezar donde termina la anterior. Se rechaza cualquier extensión que una capa aporte fuera de ESP y NTFS, incluso si entrega ceros idénticos a los de la base. Los contadores `esp_bytes` y `ntfs_bytes` son el tamaño lógico de los clústeres aportados por la capa activa al cerrar la VM. Varias escrituras al mismo clúster pueden aparecer una sola vez. Una asignación eliminada antes de cerrar puede desaparecer del mapa. Para estudiar el historial se necesitan también las trazas de E/S. La auditoría no comprueba la coherencia interna del sistema de archivos ni sustituye una verificación de los datos de usuario.

## Prueba reproducible sin Windows

Desde la raíz del repositorio, en Linux con Python 3 y las utilidades `qemu-img` y `qemu-io` de QEMU 10.0.13, se puede ejecutar lo siguiente.

```sh
PYTHONPATH=tools:tests python3 -B -m unittest -v test_windows_overlay test_windows_msdc_trace
```

[La prueba de integración](../tests/test_windows_overlay.py) crea archivos dispersos temporales sin instalar Windows. Escribe únicamente en esos archivos. Si faltan las utilidades, se marca como omitida. Los casos negativos incluyen una tabla modificada con CRC recalculados y un clúster a cero dentro de la MSR.

## Comprobación de una ejecución local cerrada

Se necesitan el inventario privado de la imagen base y de la preparación antes de arrancar la VM, las tres capas y sus rutas originales de respaldo. Conviene conservar una copia cerrada de la capa de ejecución antes de cada reinicio para poder distinguir las dos etapas. No se debe auditar una imagen en uso. El verificador no monta volúmenes ni modifica las entradas.

```sh
python3 -B tools/check_windows_overlay.py \
  --base "$BASE" --prepared "$PREPARADA" --active "$CAPA_CERRADA" \
  --base-hash "$SHA256_BASE" --prep-hash "$SHA256_PREPARADA" \
  > "$EJECUCION/audit.json" &&
python3 -B tests/summarize_windows_msdc.py "$EJECUCION"
```

El primer archivo contiene identificadores de las imágenes locales. Se conserva en privado. El [resumidor](../tests/summarize_windows_msdc.py) valida la forma del informe junto con las trazas y solo publica contadores y comprobaciones. Para el caso histórico `write_timeout` se añade `--expect-write-timeout` al segundo comando. Los archivos de Windows, las imágenes, las claves de prueba y las trazas privadas no se distribuyen con el repositorio.
