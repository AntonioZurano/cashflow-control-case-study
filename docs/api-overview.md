# Visión general de la API (anonimizada)

Descripción **conceptual** de capacidades, métodos HTTP y permisos de Cashflow Control, contrastada con la versión publicada de referencia (**v3.3.1**, publicada el 22/12/2026). **No** es un contrato de API ni un mapa de rutas ejecutables: el código de producción permanece privado y las rutas reales no se publican aquí. La API no cambió respecto a **v3.3.0**. Las capacidades de **v3.3.0** y de **v3.2.0** se conservan.

Autenticación: sesión por cookie tras un `POST` de inicio de sesión bajo el grupo de autenticación. Roles verificados en backend: `user` y `admin`.

## Matriz de permisos

| Acción | Usuario (`user`) | Administrador (`admin`) |
| ------ | ----------------: | ----------------------: |
| Iniciar / cerrar sesión | Sí | Sí |
| Consultar movimientos y resúmenes | Sí | Sí |
| Crear, editar o eliminar movimientos | Sí | Sí |
| Recategorizar movimientos y aplicar reglas a movimientos | Sí | Sí |
| Consultar dashboard y tendencias | Sí | Sí |
| Consultar subcategorías | Sí | Sí |
| Crear / editar / desactivar subcategorías | No | Sí |
| Gestionar el catálogo de reglas de clasificación (CRUD) | No | Sí |
| Gestionar cuentas bancarias (Norma 43) | No | Sí |
| Importar CSV tarjeta / XLS-XLSX / Norma 43 | No | Sí |
| Exportar CSV o Norma 43 | No | Sí |
| Gestionar lotes de importación (listar / eliminar) | No | Sí |
| Gestionar usuarios | No | Sí |
| Descargar copia de seguridad o restaurar una copia | No | Sí |

La protección no depende de ocultar botones en el frontend: el middleware comprueba sesión y rol antes de ejecutar la operación.

En **v3.3.0**, la gestión de usuarios incorporó una **protección concurrente del último administrador activo**: cubre operaciones administrativas concurrentes sobre la misma base SQLite y rechaza las que, de forma aislada o simultánea, dejarían el sistema sin ningún administrador activo. La descarga o restauración de una copia SQLite permanece restringida a administradores. Antes del reemplazo se aplica una **validación previa** de integridad y compatibilidad mínima del esquema; esa comprobación no identifica de forma infalible cualquier backup. Estas garantías se conservan en **v3.3.1**.

## Flujo de una petición protegida

1. El frontend envía una solicitud autenticada (cookie de sesión).
2. El middleware valida la sesión.
3. El backend determina usuario y rol.
4. La ruta o servicio comprueba el permiso (`requireAuth` / `requireRole`).
5. Se validan y normalizan los parámetros.
6. Se ejecuta una consulta parametrizada.
7. Se devuelve la información autorizada para esa operación.
8. Las operaciones sensibles (backup, restore, import) usan límites de tasa en las subidas y en el login.

## Capacidades por grupo funcional

Las tablas siguientes describen **operaciones**, no URLs de producción. Los métodos HTTP y el nivel de autenticación se indican solo cuando están verificados en la release de referencia.

### Salud

| Operación | Método | Auth | Notas |
| --------- | ------ | ---- | ----- |
| Comprobar disponibilidad del servicio | GET | Pública | Respuesta de estado sin autenticación |

### Autenticación

| Operación | Método | Auth | Notas |
| --------- | ------ | ---- | ----- |
| Iniciar sesión | POST | Pública + rate limit | Credenciales obligatorias; usuarios inactivos rechazados |
| Cerrar sesión | POST | Autenticado | Invalida la sesión actual |
| Consultar el usuario de la sesión (si existe) | GET | Sesión opcional | Sin cookie válida no exige 401; no sustituye a las rutas protegidas |

Códigos habituales en este grupo (verificados): `200`, `400` (entrada inválida), `401`, `429`, y `500` ante fallo interno de sesión.

### Movimientos

| Operación | Método | Auth | Notas |
| --------- | ------ | ---- | ----- |
| Listar movimientos filtrados, ordenados y paginados | GET | Autenticado | Filtros típicos: fechas, canal/origen, subcategoría, tipo, texto libre, página y ordenación |
| Crear movimiento | POST | Autenticado | Validación de tipo, importe positivo y demás reglas de negocio |
| Actualizar movimiento | PUT | Autenticado | |
| Eliminar movimiento | DELETE | Autenticado | |
| Obtener resumen de ingresos y gastos | GET | Autenticado | Totales coherentes con los filtros aplicables |
| Recategorizar movimientos en bloque | POST | Autenticado | Distinto del CRUD del catálogo de reglas |
| Aplicar reglas de clasificación a movimientos | POST | Autenticado | Usuarios autenticados pueden **aplicar**; no gestiona el catálogo |

### Dashboard

| Operación | Método | Auth | Notas |
| --------- | ------ | ---- | ----- |
| Agregaciones del periodo | GET | Autenticado | |
| Series temporales mensuales | GET | Autenticado | |

### Subcategorías

| Operación | Método | Auth | Notas |
| --------- | ------ | ---- | ----- |
| Consultar el catálogo | GET | Autenticado | |
| Crear, editar o desactivar entradas del catálogo | POST / PUT / DELETE | Admin | |

### Reglas de clasificación

| Operación | Método | Auth | Notas |
| --------- | ------ | ---- | ----- |
| Gestionar el catálogo de patrones (listar, crear, editar, eliminar) | GET / POST / PUT / DELETE | Admin | Solo administración del catálogo |
| Aplicar esas reglas a movimientos | POST | Autenticado | Ver grupo Movimientos |

### Cuentas bancarias

| Operación | Método | Auth | Notas |
| --------- | ------ | ---- | ----- |
| Consultar, crear, editar, eliminar y marcar cuenta por defecto | GET / POST / PUT / DELETE (+ operación de default) | Admin | Metadatos para exportación Norma 43 |

### Importación y exportación

| Operación | Método | Auth | Notas |
| --------- | ------ | ---- | ----- |
| Importar CSV de tarjeta | POST | Admin + rate limit en subida | Persistencia fila a fila (sin transacción global del lote) |
| Importar extracto XLS/XLSX bancario | POST | Admin + rate limit en subida | Deduplicación bancaria aplicable |
| Importar Norma 43 | POST | Admin + rate limit en subida | |
| Exportar movimientos a CSV | GET | Admin | Respeta filtros; sin paginación |
| Exportar Norma 43 | GET | Admin | |
| Listar lotes de importación | GET | Admin | Resumen por identificador de lote |
| Eliminar un lote de importación | DELETE | Admin | Capacidad administrativa de limpieza |
| Descargar registro (log) de una importación | GET | Admin | Diagnóstico operativo; sin publicar nombres de fichero reales |

Efectos secundarios típicos: creación de movimientos, posible alta automática de subcategorías, contadores de importados / omitidos / errores.

### Administración de usuarios y copias

| Operación | Método | Auth | Notas |
| --------- | ------ | ---- | ----- |
| Gestionar usuarios | GET / POST / PUT / DELETE | Admin | Incluye la protección concurrente del último administrador activo sobre la misma base SQLite |
| Descargar copia de la base SQLite | GET | Admin | Genera/sirve la descarga; no implica un endpoint genérico de «crear backup» separado |
| Subir una copia para restaurar | POST | Admin + rate limit en subida | Confirmación en interfaz; límite de tamaño de fichero; validación previa de integridad y esquema mínimo |
| Ejecutar la restauración | GET | Admin | Progreso comunicado por SSE |

## Códigos de respuesta habituales

| Código | Significado (verificado a nivel de uso) |
| ------ | --------------------------------------- |
| 200 / 201 | Operación correcta |
| 400 | Validación de entrada |
| 401 | Sesión ausente o inválida |
| 403 | Rol insuficiente |
| 404 | Recurso inexistente |
| 409 | Conflicto (por ejemplo, unicidad) |
| 429 | Rate limit (login y subidas) |
| 500 | Error no controlado. La respuesta puede incluir información procedente del error; **revisar y endurecer** lo que se expone al cliente es una mejora pendiente. Este documento no reproduce campos ni mensajes internos. |

## Pruebas relevantes

* Login / logout y restricción por rol (`403` sin permiso).
* Protección del último administrador activo, incluidas operaciones administrativas concurrentes sobre la misma base SQLite (Vitest 4).
* Filtros y paginación coherentes entre listado y `COUNT`.
* Importación CSV con importes y fechas límite (Vitest 4).
* Exportación sin `LIMIT`/`OFFSET`.
* Backup y restore, incluida la validación previa de copias SQLite por integridad y compatibilidad mínima del esquema: contemplados en la estrategia de pruebas automatizadas y en un ensayo de restauración en entorno aislado con datos sintéticos. El restore es un procedimiento separado del rollback de código y requiere autorización explícita. No se atribuyen a producción ensayos de restore, pruebas de concurrencia, pruebas destructivas, QA humana de interfaz ni una comparación completa de los datos. No se afirma aquí el estado actual del servidor ni se publican resultados de una ejecución concreta del despliegue histórico de v3.3.0 en Ubuntu (20/12/2026) ni del despliegue documentado de v3.3.1 en Ubuntu (22/12/2026).
