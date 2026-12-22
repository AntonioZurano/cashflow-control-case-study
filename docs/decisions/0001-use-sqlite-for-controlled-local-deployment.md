# ADR 0001 — Usar SQLite para un despliegue local controlado

* Estado: Aceptado
* Fecha: 2026

## Contexto

Cashflow Control es una herramienta interna de tesorería que se ejecuta en una red local, con un volumen de datos controlado y un número limitado de usuarios concurrentes. Se necesitaba una base relacional fiable, sencilla de respaldar y sin operar un servidor de base de datos adicional.

## Decisión

Utilizar SQLite como motor de persistencia principal, con el archivo de datos fuera del repositorio y copias de seguridad basadas en el propio fichero. En la versión documentada **v3.3.1**, esas copias se someten a una validación previa de integridad y compatibilidad mínima del esquema antes de tratarlas como restore utilizable. Esa garantía se incorporó en **v3.3.0** y se conserva en **v3.3.1**. La validación reduce el riesgo, pero no identifica de forma infalible cualquier backup; `PRAGMA integrity_check` informa de integridad estructural y no demuestra igualdad completa de los datos. La restauración de datos es un procedimiento separado del rollback de código y requiere autorización humana explícita; no se ejecuta de forma automática ante un fallo de instalación o de código.

## Consecuencias positivas

* Despliegue con un único proceso Node.js.
* Copias y restauraciones operativamente simples, con validación previa del fichero de backup.
* SQL relacional real (joins, agregaciones, índices, restricciones CHECK).
* Menor superficie operativa frente a un PostgreSQL autoalojado en la fase inicial.

## Consecuencias negativas

* Concurrencia de escritura más limitada que en un servidor cliente/servidor.
* Escalado horizontal y multiempresa no son el foco del diseño actual.
* Observabilidad y migraciones exigen disciplina propia (esquema aplicado al arranque).

## Alternativas consideradas

* PostgreSQL desde el inicio: más capacidad, más operaciones.
* Solo hojas de cálculo: insuficiente para RBAC, importaciones y auditoría operativa.
* SaaS externo: incompatible con el requisito de datos en infraestructura controlada.
