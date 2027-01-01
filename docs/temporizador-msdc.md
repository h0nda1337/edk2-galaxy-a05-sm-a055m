# Diagnóstico del temporizador de MSDC en ARM64

En una [instalación anterior de Windows en QEMU](controlador-windows.md#evidencia-del-invitado), WRITE(10) devolvió `A05_TIMER` después de solicitar ocho sectores. Se observó `0x1108` en el registro de eventos al inspeccionar la máquina detenida. Con esos datos sigue siendo imposible saber qué condición activó la parada.

La variante opcional **0.2.1.0** añade tres registros al buzón virtual de `LABM0002` cuando falla el temporizador. Conserva el plazo de un segundo y el máximo de 131 072 consultas. No reintenta la operación. La decisión queda registrada antes de comprobar que siguen presentes la identidad del adaptador y la marca de la capa temporal. Sin esas dos marcas, el controlador omite la telemetría.

## Prueba con Windows 11 ARM64 en QEMU

En las ejecuciones [`timed_setup` y `timed_restart`](controlador-windows.md#evidencia-del-invitado) se cargó la versión 0.2.1.0 desde el único disco de laboratorio. Windows solicitó el primer reinicio y llegó a la pantalla de configuración regional. No se observaron eventos de parada del temporizador en esas dos trazas. El adaptador todavía opera en PIO en ambas direcciones. Esta prueba positiva es independiente de la inyección de fallos.

## Qué pasa con los datos

Los [24 ensayos AArch64](results/qemu-msdc-timer.json) inyectan el mismo grupo de 12 secuencias en lectura y escritura. El invitado de prueba arranca sin Windows. Tras el relevo de UEFI simulado, valida la GPT virtual y llama a las mismas funciones de transporte y SCSI del miniport. QEMU recibe una imagen QCOW2 temporal con una base sintética y aislada. Se compara el disco lógico completo con una segunda imagen construida de forma independiente y se comprueba el hash de la base tras cada cierre.

| Momento de la inyección | Resultado |
| --- | --- |
| Falla la consulta inicial | Se detiene antes de enviar el comando de datos |
| Falla la muestra inicial del bucle, el reloj retrocede o se alcanza un segundo | Quedan 4096 bytes pendientes |
| El reloj permanece fijo y el invitado deja de ver los eventos de finalización | El límite independiente de 131 072 consultas detiene el bucle |
| Vence el plazo en la consulta 64 de una operación de 64 KiB | Se transfirieron 8192 bytes. El modelo no completó la escritura y el búfer del cliente de lectura se conservó intacto |
| Falla la última consulta, se observa un retroceso o vence el plazo al terminar la transferencia | Se identifica la causa y se distingue un retroceso de un pulso de uno de 100 µs |
| El contador queda a un pulso del límite | Se completan los 4096 bytes en ambas direcciones. La escritura con FUA registra un vaciado |

**En las cinco escrituras que fallaron después de transferir todos los bytes, la imagen temporal ya contenía los 4096 bytes nuevos.** El invitado recibió un error y no solicitó el vaciado. La lectura de la imagen cerrada comprueba el contenido de ese modelo después del cierre normal. La durabilidad ante un corte de alimentación queda sin medir. En los 22 casos de fallo se rechazaron los intentos posteriores de abrir, leer, escribir y vaciar, sin emitir otro comando de tarjeta.

Los ensayos adicionales en C cubren frecuencias de 1 kHz, 13 MHz y 10 GHz, el límite de representación de los intervalos, el desbordamiento del contador y la pérdida de la marca del disco antes de comunicar el error. El código de diagnóstico se compila solo para el adaptador de escritura virtual. El controlador de solo lectura y la compilación normal de la capa temporal conservaron sus binarios. Las secciones ejecutables de los perfiles DEBUG y RELEASE de P18 y QS1 también coincidieron con sus referencias.

## Registro de la parada

[Timer.inc](../Windows/A05Msdc/Cow/Timer.inc) envía tres palabras consecutivas de 32 bits. No envía sectores, direcciones de memoria, LBA ni valores absolutos del reloj.

| Palabra | Bits | Significado |
| --- | --- | --- |
| D1 | 23 | 0 lectura, 1 escritura |
| D1 | 22–20 | 1 fallo inicial, 2 fallo de muestra, 3 contador anterior al inicial, 4 plazo vencido, 5 límite de consultas |
| D1 | 19–17 | Final de datos, respuesta automática y respuesta de comando. En lectura se acumulan los eventos observados. Sin muestra para causas 1 y 5 |
| D1 | 16–0 | Bytes restantes, entre 0 y 65 536 |
| D2 | 23–0 | Índice desde cero, 131 072 al salir del bucle por agotamiento |
| D3 | 23–0 | Magnitud del intervalo en microsegundos para las causas 3 y 4. Se trunca y se limita a 16 777 215 |

En el caso sintético `write_final_second`, las palabras `d1ce0000 d2000020 d30f4240` indican un segundo en la muestra 32, cero bytes restantes y eventos `0x1108`. Un error al consultar el contador en el mismo punto produce `d1ae0000 d2000020 d3000000`. Ambas secuencias presentan el mismo estado de tarjeta. No se puede atribuir una de ellas al incidente anterior.

## Cómo repetirlo

En el [entorno de compilación](controlador-windows.md#compilación-del-miniport-arm64), con un directorio de salida nuevo, se genera un controlador de laboratorio sin firmar.

```powershell
.\Windows\A05Msdc\Build.ps1 -Fixture Overlay -TraceTimer -WdkRoot $env:WDK_ROOT -SdkRoot $env:SDK_ROOT -OutDir .\build\windows\timed
```

El SHA-256 de `A05Lab.sys` sin firmar en el entorno probado es `93e6bfa7b954d476ecbf717c62dc83063a54df2f19c845bff4cb338164478a22`. Para reproducir la inyección se necesita el [emulador con el modelo overlay](controlador-windows.md#pruebas-sin-medios-de-microsoft), `qemu-img`, `qemu-io`, Python 3.11 y el compilador cruzado GCC. La variable `QEMU_COW` apunta al ejecutable `qemu-system-aarch64` resultante.

```bash
log=$(mktemp -d)
python3 tests/test_msdc_timer.py
A05_CC='clang -fsanitize=address,undefined -fno-sanitize-recover=all' python3 tests/test_windows_msdc.py
A05_CC='aarch64-linux-gnu-gcc -static' A05_RUNNER=qemu-aarch64 python3 tests/test_windows_msdc.py
python3 tests/run_msdc_timer.py --overlay "$QEMU_COW" > "$log/timer.json"
cmp "$log/timer.json" docs/results/qemu-msdc-timer.json
```

Para leer una nueva traza que incluya el fallo, ejecutar `python3 tests/decode_msdc_timer.py "$log/error.log"`. El analizador requiere las tres palabras consecutivas y contadores congelados hasta el fin de la traza. Rechaza las trazas sin diagnóstico, incluidas las de la versión anterior.
