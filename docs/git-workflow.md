# Flujo de trabajo con Git

CashFlow Control (repositorio privado de produccion) y este caso de estudio publico comparten la misma disciplina de ramas, aunque este repositorio solo documenta el producto.

## Proposito de las ramas

| Rama | Proposito |
| ---- | --------- |
| `main` | Versiones estables listas para publicacion o, en el privado, para despliegue |
| `development` | Integracion y validacion antes de promover a `main` |
| `feature/*` | Nuevas funcionalidades acotadas |
| `fix/*` | Correcciones de errores (ejemplo: incidencia CSV de tarjeta) |
| `docs/*` | Mejoras documentales sin cambiar comportamiento de produccion |

## Ciclo habitual

```text
issue
  ↓
docs/*   (o feature/* / fix/*)
  ↓
pull request hacia development
  ↓
revision y validacion
  ↓
merge en development
  ↓
promocion controlada a main
  ↓
(en el privado) release/tag y despliegue controlado
```

## Buenas practicas aplicadas

1. No trabajar directamente sobre `main`.
2. Revisar el diff completo antes de abrir la PR.
3. Ejecutar pruebas relevantes (Vitest / scripts / checklist manual) antes del merge.
4. En el privado: versionado SemVer y despliegue solo desde un tag publicado a partir de `main`.
5. Rollback de codigo: revertir la version o el servicio de forma independiente de la base de datos. Un fallo de instalacion o de codigo no dispara una restauracion automatica de datos.
6. Restauracion de SQLite: procedimiento separado, solo con autorizacion humana explicita. En v3.3.0 las copias pasan una validacion previa antes de considerarse utilizables. Un incidente de dependencias incompletas puede resolverse sin rollback ni restore si la base permanece integra; ver [docs/incidents/deployment-dependency-recovery.md](incidents/deployment-dependency-recovery.md).
7. Proteger produccion: sin cambios de version, tags, rollback o restore sin decision humana explicita.

## Evidencia historica (ejemplo)

Ejemplo **historico** de una ampliacion documental temprana de este repositorio publico (no es la rama activa actual):

| Paso | Evidencia |
| ---- | --------- |
| Issue publica | Document SQL knowledge and technical decision-making |
| Rama | `docs/sql-and-technical-evidence` (desde `development`) |
| Commits pequenos | Reorganizacion README, modelo, SQL, incidencia CSV, API/ADR, PostgreSQL |
| Pull request | Hacia `development`, sin merge automatico |
| Checklist | Validacion de secretos, enlaces, Mermaid y afirmaciones verificadas |

## Proteccion de produccion

* El codigo de CashFlow Control no se modifica desde este repositorio.
* No se crean tags ni releases de la aplicacion privada desde el caso de estudio.
* Los agentes de IA no autorizan despliegues ni cambios de version por si solos.
