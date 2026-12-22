# Caso técnico: recuperación de un despliegue tras dependencias incompletas

Documento anonimizado. No incluye direcciones, nombres de host, usuarios, rutas internas, credenciales, logs originales de producción, datos financieros ni identificadores de issues privadas.

## 1. Contexto

Cashflow Control es una aplicación Node.js con API Express, frontend estático generado con Astro y persistencia SQLite. El despliegue documentado se ejecuta en Ubuntu y el proceso queda gestionado por systemd.

Una actualización controlada instala dependencias de forma reproducible (`npm ci`), reinicia el servicio y comprueba que la aplicación vuelve a responder. Las bases de datos permanecen fuera del árbol de código.

Este informe describe una incidencia observada durante la actualización de esa aplicación en Ubuntu. El foco es el diagnóstico operativo, la integridad de los datos y los límites del procedimiento automático.

## 2. Síntoma observado

Durante la actualización, la instalación de dependencias no terminó de forma correcta:

* se observó un **timeout de red** mientras se ejecutaba `npm ci`;
* el árbol de dependencias quedó **incompleto**;
* al arrancar, Node.js falló con **`MODULE_NOT_FOUND`**;
* systemd entró en un **bucle de reinicios**: el proceso no llegaba a un estado estable.

El servicio dejó de estar disponible de forma continua. El síntoma visible (reinicios) no identificaba por sí solo la causa. La causa concreta del timeout de red **sigue sin demostrarse**.

## 3. Impacto

* Interrupción temporal del servicio en el entorno Ubuntu documentado.
* Riesgo de interpretar el fallo como un defecto de la release o de las bases SQLite.
* Riesgo de un rollback o de una restauración de datos innecesarios.
* Necesidad de separar el estado del código, el de las dependencias instaladas y el de los ficheros SQLite antes de decidir una recuperación.

No se publican aquí duraciones, recuentos de reinicio ni volúmenes de datos del entorno real.

## 4. Hipótesis iniciales

| # | Hipótesis | Resultado |
| - | --------- | --------- |
| 1 | La release publicada era incorrecta o incompleta | Descartada: el código de la versión no explicaba un módulo de dependencia ausente en cada arranque |
| 2 | Las bases SQLite estaban corruptas o eran incompatibles | Descartada como causa del bucle: `MODULE_NOT_FOUND` y la recuperación satisfactoria tras reinstalar dependencias apuntan a la instalación, no a SQLite. `PRAGMA integrity_check` comprueba la integridad estructural de los ficheros; no acredita por sí solo la compatibilidad del esquema con la aplicación ni demuestra igualdad completa de los datos |
| 3 | Faltaba una variable de entorno o un secreto de arranque | Descartada: el fallo apuntaba a un módulo de dependencia, no a configuración |
| 4 | `npm ci` no completó la instalación tras un timeout de red observado | Confirmada la instalación incompleta; la causa concreta del timeout sigue sin demostrarse |
| 5 | systemd reiniciaba porque el proceso moría al importar dependencias | Confirmada |
| 6 | El helper de despliegue comunicó un falso PASS | Confirmada la identificación del defecto; en el momento del incidente la corrección aún no estaba publicada |

## 5. Estrategia de diagnóstico

El diagnóstico siguió un orden conservador: primero el servicio, después las dependencias y solo al final las bases de datos.

1. Consultar el estado de la unidad systemd y el diario reciente con `journalctl`.
2. Relacionar cada reinicio con el mismo error de arranque de Node.js.
3. Comprobar si el fallo era `MODULE_NOT_FOUND` y si el módulo pertenecía al conjunto de dependencias, no al código de negocio.
4. Revisar si `npm ci` había podido terminar o si el timeout de red había dejado la instalación a medias.
5. Evaluar de forma independiente la necesidad de revertir la versión de la aplicación y la de restaurar los datos. Ante la evidencia de una instalación incompleta de dependencias, priorizar su recuperación sin modificar las bases SQLite.

`journalctl` permitió ver la secuencia operativa sin exponer, en este repositorio, las líneas originales del entorno de producción: arranque, error de módulo ausente, salida del proceso y nuevo intento de systemd.

## 6. Causa raíz

La causa raíz operativa fue una **instalación incompleta de dependencias**. Durante `npm ci` se observó un timeout de red; la causa concreta de ese timeout sigue sin demostrarse. El árbol de dependencias quedó incompleto. El proceso Node.js intentó cargar un módulo que no estaba disponible y terminó con `MODULE_NOT_FOUND`. systemd reintentó el arranque y reprodujo el mismo fallo en cada intento.

Las bases SQLite no eran el origen del bucle. El código de la versión tampoco requería un cambio funcional para recuperar el servicio: hacía falta completar una instalación limpia de dependencias.

## 7. Recuperación aplicada

La recuperación **manual** se completó correctamente. El orden real fue el siguiente:

1. Detener el servicio y el bucle de reinicios.
2. Reinstalación limpia mediante `npm ci`. El segundo `npm ci` terminó correctamente; no se afirma aquí el estado de la red durante esa ejecución.
3. Validar la carga de módulos críticos.
4. Validar el motor SQLite en memoria (`:memory:`), sin escribir sobre los ficheros persistentes.
5. Arrancar el servicio.
6. Comprobar health, bind y estabilidad.
7. Comprobar la integridad de las bases reales con `PRAGMA integrity_check` y revisar recuentos, sin publicar cifras.
8. Validación funcional humana.

**No se ejecutó rollback ni restauración de las bases de datos.** `PRAGMA integrity_check` informa de la integridad estructural del fichero; **no** demuestra igualdad completa de los datos. Tampoco se afirma una comparación exhaustiva de registros.

## 8. Distinción entre pruebas SQLite

Conviene no mezclar dos comprobaciones distintas:

* La prueba del motor en `:memory:` verifica que SQLite carga y responde en un entorno temporal, sin sustituir ni reescribir los ficheros de producción.
* `PRAGMA integrity_check` se ejecutó después sobre las bases reales persistentes para detectar corrupción estructural atribuible al incidente.

Ninguna de las dos equivale a una auditoría fila a fila ni a una comparación completa con un backup.

## 9. Falso PASS en el helper de despliegue

Durante el análisis posterior se identificó el defecto de un **falso PASS**: el helper podía comunicar éxito aunque `npm ci` y las comprobaciones de salud hubieran fallado.

La explicación conceptual, sin publicar el código privado, es un comportamiento de Bash. Una función invocada como condición de `if !` puede ejecutar sus comandos con `errexit` desactivado. Si los errores no se propagan de forma explícita, un comando posterior satisfactorio puede ocultar un fallo anterior. En ese escenario, `npm ci` o una comprobación de salud podían fallar y, aun así, la función devolver éxito porque un paso posterior terminaba bien. El helper comunicaba entonces PASS.

Ese hallazgo explica por qué el fallo llegó al arranque del servicio en lugar de detenerse en la fase de instalación. En el momento del incidente, la corrección del helper **aún no estaba publicada**. El criterio operativo de entonces seguía siendo humano: no dar por actualizado un entorno si la instalación de dependencias no había terminado de forma explícita y el servicio no había arrancado de manera estable.

Posteriormente, el helper se corrigió y esa corrección se publicó y desplegó en **v3.3.1**. El seguimiento se describe al final de este documento. Los hechos de las secciones anteriores no se reescriben.

## 10. Por qué no se hizo rollback ni restore

El rollback de código y la restauración de SQLite son procedimientos distintos. Un rollback revierte versión o servicio. Una restauración de datos exige autorización explícita y no se ejecuta de forma automática ante un fallo de instalación o de código.

En este caso **no se ejecutó rollback ni restauración de bases de datos**:

* el código de la versión no era la causa;
* el motor respondió en `:memory:` y `PRAGMA integrity_check` no indicó corrupción estructural, sin demostrar igualdad completa de los datos;
* el único artefacto inconsistente era el árbol de dependencias.

Restaurar las bases habría añadido riesgo sin corregir `MODULE_NOT_FOUND`. La recuperación correcta era reinstalar dependencias y verificar los ficheros persistentes, no sustituir los datos.

## 11. Riesgos residuales

* En v3.3.0, un nuevo corte de red durante `npm ci` podía repetir el patrón mientras el helper no fallara de forma inequívoca ante una instalación incompleta.
* La causa concreta del timeout de red observado sigue sin demostrarse.
* `MODULE_NOT_FOUND` también puede deberse a un empaquetado incorrecto; hay que confirmar que el módulo ausente pertenece a dependencias y que un `npm ci` limpio lo resuelve.
* systemd oculta la causa si solo se observa el bucle de reinicios y no el diario.
* Windows permanece pendiente de validación; este caso describe únicamente el entorno Ubuntu con systemd.

## 12. Lecciones aprendidas

* En un despliegue Node.js, un bucle de reinicios es un síntoma; la causa se busca en el diario del servicio.
* Un timeout de red en `npm ci` no es un aviso menor: puede dejar un árbol a medias y un proceso que no arranca.
* Conviene separar tres estados: código de la release, dependencias instaladas y ficheros SQLite.
* La prueba `:memory:` y `PRAGMA integrity_check` responden a preguntas distintas; ninguna demuestra igualdad completa de los datos.
* Si las bases están íntegras, reinstalar dependencias es preferible a un restore.
* En Bash, `if !` sobre una función exige propagar errores de forma explícita; un comando final correcto no debe convertir un fallo previo en PASS.
* Un helper de despliegue debe tratar una instalación incompleta o una salud fallida como error, no como PASS.

## 13. Medidas preventivas y mejoras previstas

* Mantener `npm ci` como instalación reproducible y no continuar el despliegue si no termina con éxito.
* Consultar `journalctl` ante cualquier reinicio repetido antes de tocar las bases de datos.
* Conservar backup SQLite validado y restore como red de seguridad, usándolos solo cuando la integridad lo exija y con autorización explícita.
* Conservar la corrección del falso PASS publicada y desplegada en v3.3.1, sin reescribir este incidente como si hubiera ocurrido en esa versión.
* Seguir documentando Windows como pendiente de validación, sin extrapolar este caso a ese entorno.
* No publicar en el caso de estudio rutas, unidades, usuarios ni extractos originales del entorno real.

## 14. Seguimiento posterior — v3.3.1

Tras el incidente histórico de v3.3.0, la corrección del helper se publicó y desplegó en **v3.3.1**. Esa release de mantenimiento no cambia la funcionalidad empresarial, la API, el esquema SQLite ni las dependencias respecto a v3.3.0.

El helper publicado propaga los fallos de las fases obligatorias y no comunica un falso PASS ni éxito de metadata cuando una de esas fases falla. Incorpora reintentos limitados ante errores transitorios de npm dentro de un presupuesto compartido. Un timeout se supervisa sobre el grupo de procesos y termina con salida 124. La validación comprueba la estabilidad del servicio. Los diagnósticos de fallo se redactan. El rollback de código no restaura SQLite automáticamente.

El despliegue documentado de v3.3.1, según evidencia del operador, comenzó con el helper instalado de v3.3.0. La instalación, el build y el arranque finalizaron correctamente; después se validó el helper nuevo. Ese despliegue satisfactorio no reprodujo un fallo real de npm. El camino de fallo se validó solo en un entorno aislado con datos sintéticos. No se afirma QA humana de interfaz para v3.3.1. Windows permanece pendiente de validación.

Este seguimiento no convierte el incidente de v3.3.0 en un hecho de v3.3.1.
