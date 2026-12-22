# Flujo de trabajo con Git

Cashflow Control (repositorio privado de producción) y este caso de estudio público comparten la misma disciplina de ramas, aunque este repositorio solo documenta el producto.

## Propósito de las ramas

| Rama | Propósito |
| ---- | --------- |
| `main` | Versiones estables listas para publicación o, en el privado, para despliegue |
| `development` | Integración y validación antes de promover a `main` |
| `feature/*` | Nuevas funcionalidades acotadas |
| `fix/*` | Correcciones de errores (ejemplo: incidencia CSV de tarjeta) |
| `docs/*` | Mejoras documentales sin cambiar comportamiento de producción |

## Ciclo habitual

```text
issue
  ↓
docs/*   (o feature/* / fix/*)
  ↓
pull request hacia development
  ↓
revisión y validación
  ↓
merge en development
  ↓
promoción controlada a main
  ↓
(en el privado) release/tag y despliegue controlado
```

## Buenas prácticas aplicadas

1. No trabajar directamente sobre `main`.
2. Revisar el diff completo antes de abrir la PR.
3. Ejecutar pruebas relevantes (Vitest / scripts / checklist manual) antes del merge.
4. En el privado: versionado SemVer y despliegue solo desde un tag publicado a partir de `main`.
5. Rollback de código: revertir la versión o el servicio de forma independiente de la base de datos. Un fallo de instalación o de código no dispara una restauración automática de datos.
6. Restauración de SQLite: procedimiento separado, solo con autorización humana explícita. Desde v3.3.0 las copias pasan una validación previa de integridad y compatibilidad mínima del esquema antes de considerarse utilizables; v3.3.1 conserva esa validación. Esa comprobación no identifica de forma infalible cualquier backup. El helper de despliegue corregido está publicado y desplegado en v3.3.1. El incidente de dependencias incompletas de v3.3.0 se resolvió sin rollback ni restore porque las bases permanecieron íntegras; ver [docs/incidents/deployment-dependency-recovery.md](incidents/deployment-dependency-recovery.md). Un fallo de instalación no dispara un restore automático.
7. Proteger producción: sin cambios de versión, tags, rollback o restore sin decisión humana explícita.

## Evidencia histórica (ejemplo)

Ejemplo **histórico** de una ampliación documental temprana de este repositorio público (no es la rama activa actual):

| Paso | Evidencia |
| ---- | --------- |
| Issue pública | Document SQL knowledge and technical decision-making |
| Rama | `docs/sql-and-technical-evidence` (desde `development`) |
| Commits pequeños | Reorganización README, modelo, SQL, incidencia CSV, API/ADR, PostgreSQL |
| Pull request | Hacia `development`, sin merge automático |
| Checklist | Validación de secretos, enlaces, Mermaid y afirmaciones verificadas |

## Protección de producción

* El código de Cashflow Control no se modifica desde este repositorio.
* No se crean tags ni releases de la aplicación privada desde el caso de estudio.
* Los agentes de IA no autorizan despliegues ni cambios de versión por sí solos.
