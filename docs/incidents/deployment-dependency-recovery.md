# Caso tecnico: recuperacion de un despliegue tras dependencias incompletas

Documento anonimizado. No incluye direcciones, nombres de host, usuarios, rutas internas, credenciales, logs originales de produccion, datos financieros ni identificadores de issues privadas.

## 1. Contexto

CashFlow Control es una aplicacion Node.js con API Express, frontend estatico generado con Astro y persistencia SQLite. El despliegue documentado se ejecuta en Ubuntu y el proceso queda gestionado por systemd.

Una actualizacion controlada instala dependencias de forma reproducible (`npm ci`), reinicia el servicio y comprueba que la aplicacion vuelve a responder. La base de datos permanece fuera del arbol de codigo y no forma parte del paquete de dependencias.

Este informe describe una incidencia observada durante la actualizacion de esa aplicacion en Ubuntu. El relato esta orientado a responsables tecnicos y a evaluacion de perfil backend / Full Stack: diagnostico operativo, integridad de datos y limites del procedimiento automatico.

## 2. Sintoma observado

Durante la actualizacion, la instalacion de dependencias no termino de forma correcta:

* se produjo un **timeout de red** mientras se ejecutaba `npm ci`;
* el arbol de dependencias quedo **incompleto**;
* al arrancar, Node.js fallo con **`MODULE_NOT_FOUND`**;
* systemd entro en un **bucle de reinicios**: el proceso no llegaba a un estado estable.

El servicio dejo de estar disponible de forma continua. El sintoma visible (reinicios) no identificaba por si solo la causa.

## 3. Impacto

* Interrupcion temporal del servicio en el entorno Ubuntu documentado.
* Riesgo de interpretar el fallo como un defecto de la release o de la base SQLite.
* Riesgo de un rollback o de una restauracion de base de datos innecesarios, con interrupcion adicional y posible perdida de trabajo reciente.
* Necesidad de separar el estado del codigo, el de `node_modules` y el de los ficheros SQLite antes de decidir una recuperacion.

No se publican aqui duraciones, recuentos de reinicio ni volumenes de datos del entorno real.

## 4. Hipotesis iniciales

| # | Hipotesis | Resultado |
| - | --------- | --------- |
| 1 | La release publicada era incorrecta o incompleta | Descartada: el codigo de la version no explicaba un modulo ausente de forma intermitente |
| 2 | La base SQLite estaba corrupta o era incompatible | Descartada tras las comprobaciones de integridad posteriores |
| 3 | Faltaba una variable de entorno o un secreto de arranque | Descartada: el fallo apuntaba a un modulo de dependencia, no a configuracion |
| 4 | `npm ci` no completo la instalacion tras un timeout de red observado | Confirmada la instalacion incompleta; la causa concreta del timeout sigue sin demostrarse |
| 5 | systemd reiniciaba porque el proceso moria al importar dependencias | Confirmada |
| 6 | El helper de despliegue habia dado un falso PASS ante una instalacion incompleta | Confirmada la identificacion del defecto; la correccion del helper esta en desarrollo |

## 5. Estrategia de diagnostico

El diagnostico siguio un orden conservador: primero el servicio, despues las dependencias, y solo al final la base de datos.

1. Consultar el estado de la unidad systemd y el diario reciente con `journalctl`.
2. Relacionar cada reinicio con el mismo error de arranque de Node.js.
3. Comprobar si el fallo era `MODULE_NOT_FOUND` y si el modulo pertenecia al conjunto de dependencias, no al codigo de negocio.
4. Revisar si `npm ci` habia podido terminar o si el timeout de red habia dejado la instalacion a medias.
5. No restaurar la base ni revertir la version mientras no hubiera evidencia de dano en SQLite.

`journalctl` permitio ver la secuencia operativa sin exponer, en este repositorio, las lineas originales del entorno de produccion: arranque, error de modulo ausente, salida del proceso y nuevo intento de systemd.

## 6. Causa raiz (confirmada)

La causa raiz operativa fue una **instalacion incompleta de dependencias**. Durante `npm ci` se observo un **timeout de red**; la causa concreta de ese timeout **sigue sin demostrarse**. El arbol de dependencias quedo incompleto. El proceso Node.js intento cargar un modulo que no estaba disponible y termino con `MODULE_NOT_FOUND`. systemd, configurado para mantener el servicio, reintento el arranque y reprodujo el mismo fallo.

La base SQLite no era el origen del bucle. El codigo de la version tampoco requeria un cambio funcional para recuperar el servicio: hacia falta completar una instalacion limpia de dependencias.

## 7. Recuperacion aplicada

La recuperacion **manual** se completo correctamente, sin rollback de version y sin restaurar la base de datos:

1. Detener el ciclo de reinicios para no seguir arrancando un proceso condenado a fallar.
2. Descartar el arbol de dependencias incompleto.
3. Ejecutar de nuevo un `npm ci` limpio, con red estable, hasta completar la instalacion.
4. Arrancar el servicio y comprobar que systemd lo mantenia estable.
5. Validar el acceso a SQLite **en memoria**, de modo que la comprobacion de lectura no escribiera sobre el fichero de produccion.
6. Ejecutar una **comprobacion de integridad** posterior sobre la base, para confirmar que el incidente de dependencias no habia danado los datos.

Tras esa secuencia el servicio volvio a operar. **No se ejecuto rollback ni restauracion de la base de datos.** No se afirma una comparacion exhaustiva de registros.

## 8. Validacion posterior

La validacion se limito a hechos operativos, sin publicar metricas ni recuentos:

* el proceso permanecia activo bajo systemd, sin repetir `MODULE_NOT_FOUND`;
* la comprobacion de SQLite en memoria respondia;
* la comprobacion de integridad posterior no indico corrupcion atribuible al incidente;
* las operaciones basicas del servicio documentado podian reanudarse.

La validacion fue operativa y de integridad del fichero. **No se afirma una comparacion exhaustiva de registros** ni una bateria completa de pruebas humanas sobre produccion.

## 9. Falso PASS en el helper de despliegue

Durante el analisis posterior se identifico el defecto de un **falso PASS** en el helper de despliegue: el procedimiento podia dar por buena una actualizacion aunque `npm ci` no hubiera dejado las dependencias completas.

Ese hallazgo explica por que el fallo llego al arranque del servicio en lugar de detenerse en la fase de instalacion. La **correccion del helper esta en desarrollo**. Este documento **no** afirma que esa correccion este implementada, fusionada ni publicada.

Hasta que esa mejora se publique y se valide, el criterio operativo sigue siendo humano: no dar por actualizado un entorno si la instalacion de dependencias no ha terminado de forma explicita y el servicio no ha arrancado de manera estable.

## 10. Por que no se hizo rollback ni restore

El rollback de codigo y la restauracion de SQLite son procedimientos distintos. Un rollback revierte version o servicio; una restauracion de datos exige autorizacion explicita y no se ejecuta de forma automatica ante un fallo de instalacion o de codigo.

En este caso **no se ejecuto rollback ni restauracion de BD**:

* el codigo de la version no era la causa;
* la base supero la validacion en memoria y la comprobacion de integridad, sin comparacion exhaustiva de registros;
* el unico artefacto inconsistente era el arbol de dependencias.

Restaurar la base habria anadido riesgo sin corregir `MODULE_NOT_FOUND`. La recuperacion correcta era reinstalar dependencias y verificar el fichero, no sustituir los datos.

## 11. Riesgos residuales

* Un nuevo corte de red durante `npm ci` puede repetir el patron mientras el helper no falle de forma inequivoca ante una instalacion incompleta.
* La causa concreta del timeout de red observado sigue sin demostrarse.
* `MODULE_NOT_FOUND` tambien puede deberse a un empaquetado incorrecto; hay que confirmar que el modulo ausente pertenece a dependencias y que un `npm ci` limpio lo resuelve.
* systemd oculta la causa si solo se observa el bucle de reinicios y no el diario.
* Windows permanece pendiente de validacion; este caso describe unicamente el entorno Ubuntu con systemd.

## 12. Lecciones aprendidas

* En un despliegue Node.js, un bucle de reinicios es un sintoma; la causa se busca en el diario del servicio.
* Un timeout de red en `npm ci` no es un aviso menor: puede dejar un arbol a medias y un proceso que no arranca.
* Conviene separar tres estados: codigo de la release, dependencias instaladas y ficheros SQLite.
* Si la base esta integra, reinstalar dependencias es preferible a un restore.
* Un helper de despliegue debe tratar una instalacion incompleta como fallo, no como PASS.
* Los casos operativos se pueden documentar para portfolio sin publicar logs, hosts ni datos reales.

## 13. Medidas preventivas y mejoras previstas

* Mantener `npm ci` como instalacion reproducible y no continuar el despliegue si no termina con exito.
* Consultar `journalctl` ante cualquier reinicio repetido antes de tocar la base de datos.
* Conservar backup SQLite validado y restore como red de seguridad, usandolos solo cuando la integridad lo exija.
* Completar y revisar la correccion **en desarrollo** del falso PASS del helper de despliegue.
* Seguir documentando Windows como pendiente de validacion, sin extrapolar este caso a ese entorno.
* No publicar en el caso de estudio rutas, unidades, usuarios ni extractos originales del entorno real.
