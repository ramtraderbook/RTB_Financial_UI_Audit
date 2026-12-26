# RTB_Financial_UI_Audit

Evidence-based visual, technical and financial UI audits for Codex, Claude Code, Pi and Gentle Shell.

[English](#english) · [Español](#español)

---

## English

### What it is

An Agent Skill that audits financial dashboards with real evidence: screenshots, browser inspection, code and tests. It is read-only by default and never runs real trades or changes financial logic.

It works with Codex, Claude Code, Pi and Gentle Shell. Audit modes (`audit`, `quick`, `deep`, `design-system`) only report findings; application code changes require explicit approval through `fix`.

### Requirements

- Python 3
- Git
- Node / `npx` only when dependency updates or Skills CLI checks are used (`--policy check-only` avoids `npx`)

### Install

Clone the repository and install from its root:

```bash
git clone https://github.com/ramtraderbook/RTB_Financial_UI_Audit.git
cd RTB_Financial_UI_Audit
python rtb-financial-ui-audit/scripts/rtb_ui_update.py install
rtb-ui-update doctor
```

- The installer creates command shims in `~/bin` by default. That directory must be on `PATH` for `rtb-ui-update` to work; otherwise call `python rtb-financial-ui-audit/scripts/rtb_ui_update.py doctor`.
- Restart your agent or refresh its skill registry if the skill does not appear. In Pi / Gentle Shell use `/reload` and `/skill-registry:refresh`; start a new Claude Code or Codex session.

### How to use it

Ask your agent in plain language from the project you want to audit:

```text
use rtb-financial-ui-audit: audit http://localhost:5173 --profile rtb-mt5
```

The skill accepts `<mode> [target] [--profile <profile>] [--policy auto-safe|check-only] [--apply]`. Example targets are a URL, a screen or a module path.

| Mode | What it does |
|---|---|
| `audit` (default) | Full read-only application audit |
| `quick` | One screen or component (always a partial pass, never a final score) |
| `deep` | Multiple modules and states |
| `fix` | Only the corrections you explicitly approve |
| `verify` | Checks corrections, data fidelity and regressions |
| `design-system` | Documents and assesses the design system; proposes, never modifies |
| `maintenance` | Checks dependency sources, updates and compatibility |
| `maintenance --apply` | Applies permitted managed-dependency updates |
| `doctor` | Diagnoses configuration, paths and dependencies |

Profiles adapt the audit to the product:

| Profile | Intended for |
|---|---|
| `rtb-mt5` | RTB-MT5 strategy development, evaluation and validation |
| `rtb-flow` | RTB-Flow market analysis, order flow and microstructure |
| `rtb-flow-public` | RTB-Flow for a general public audience |
| `generic-financial-dashboard` | Any other financial application |

Notes:

- Every `audit` and `deep` report starts with a coverage block listing all nine scorecard dimensions and each required methodology check as `verified`, `partial`, `not checked` or `not applicable`.
- If coverage is incomplete, the score is labeled **provisional** with its coverage percentage, and the report lists the missing checks instead of presenting itself as complete.

### Terminal maintenance

Use the installed `rtb-ui-update` command, or replace it with `python rtb-financial-ui-audit/scripts/rtb_ui_update.py`.

| Command | Purpose |
|---|---|
| `rtb-ui-update doctor` | Diagnose configuration and dependencies; exits 1 on issues |
| `rtb-ui-update status` | Inventory dependency sources, resolved paths and availability |
| `rtb-ui-update check` | Compare recorded hashes with upstream (`--policy check-only` avoids `npx`) |
| `rtb-ui-update update` | Update eligible managed dependencies with backups and validation |
| `rtb-ui-update update-all` | Explicitly update global Skills CLI skills |
| `rtb-ui-update rollback [<dep>] [--to <timestamp>]` | List backups or restore one |
| `rtb-ui-update install` | Install skill links and command shims |
| `rtb-ui-update uninstall` | Remove the managed installation |

Shared options: `--dry-run` previews changes, `--json` prints machine-readable output, `--offline` works without network access. Run `<command> --help` for command-specific flags.

### Uninstall

```bash
rtb-ui-update uninstall
```

Add `--dry-run` first if you want to preview what will be removed. Runtime state and backups live outside the repository, in `~/.rtb-financial-ui-audit/`.

### Development

From the repository root:

```bash
python -B -m unittest discover -s tests
```

### License

MIT — see [LICENSE](LICENSE).

Full details: [skill README](rtb-financial-ui-audit/README.md) and [SKILL.md](rtb-financial-ui-audit/SKILL.md).

---

## Español

### Qué es

Una Agent Skill que audita dashboards financieros con evidencia real: capturas, inspección en navegador, código y pruebas. Es de solo lectura por defecto y nunca ejecuta operaciones reales ni cambia la lógica financiera.

Funciona con Codex, Claude Code, Pi y Gentle Shell. Los modos de auditoría (`audit`, `quick`, `deep`, `design-system`) solo informan hallazgos; los cambios en el código de la aplicación requieren aprobación explícita mediante `fix`.

### Requisitos

- Python 3
- Git
- Node / `npx` solo cuando se usan actualizaciones de dependencias o comprobaciones con Skills CLI (`--policy check-only` evita `npx`)

### Instalación

Clona el repositorio e instala desde su raíz:

```bash
git clone https://github.com/ramtraderbook/RTB_Financial_UI_Audit.git
cd RTB_Financial_UI_Audit
python rtb-financial-ui-audit/scripts/rtb_ui_update.py install
rtb-ui-update doctor
```

- El instalador crea los comandos auxiliares en `~/bin` por defecto. Ese directorio debe estar en `PATH` para usar `rtb-ui-update`; si no lo está, ejecuta `python rtb-financial-ui-audit/scripts/rtb_ui_update.py doctor`.
- Reinicia tu agente o actualiza su registro de skills si la skill no aparece. En Pi / Gentle Shell usa `/reload` y `/skill-registry:refresh`; inicia una sesión nueva de Claude Code o Codex.

### Cómo se usa

Pide la auditoría a tu agente en lenguaje natural, desde el proyecto que quieres auditar:

```text
use rtb-financial-ui-audit: audit http://localhost:5173 --profile rtb-mt5
```

La skill acepta `<mode> [target] [--profile <profile>] [--policy auto-safe|check-only] [--apply]`. Un objetivo puede ser una URL, una pantalla o la ruta de un módulo.

| Modo | Qué hace |
|---|---|
| `audit` (predeterminado) | Auditoría completa de la aplicación, solo lectura |
| `quick` | Una pantalla o componente (siempre parcial, nunca con puntaje final) |
| `deep` | Varios módulos y estados |
| `fix` | Solo las correcciones que apruebas explícitamente |
| `verify` | Verifica correcciones, fidelidad de datos y regresiones |
| `design-system` | Documenta y evalúa el sistema de diseño; propone, nunca modifica |
| `maintenance` | Revisa fuentes de dependencias, actualizaciones y compatibilidad |
| `maintenance --apply` | Aplica actualizaciones permitidas de dependencias gestionadas |
| `doctor` | Diagnostica configuración, rutas y dependencias |

Los perfiles adaptan la auditoría al producto:

| Perfil | Pensado para |
|---|---|
| `rtb-mt5` | Desarrollo, evaluación y validación de estrategias en RTB-MT5 |
| `rtb-flow` | Análisis de mercado, order flow y microestructura en RTB-Flow |
| `rtb-flow-public` | RTB-Flow orientado al público general |
| `generic-financial-dashboard` | Cualquier otra aplicación financiera |

Notas:

- Todo informe `audit` y `deep` comienza con un bloque de cobertura que lista las nueve dimensiones del scorecard y cada verificación metodológica requerida como `verified`, `partial`, `not checked` o `not applicable`.
- Si la cobertura está incompleta, el puntaje se marca como **provisional** con su porcentaje de cobertura y el informe enumera las verificaciones faltantes en lugar de presentarse como completo.

### Mantenimiento desde la terminal

Usa el comando instalado `rtb-ui-update` o reemplázalo por `python rtb-financial-ui-audit/scripts/rtb_ui_update.py`.

| Comando | Propósito |
|---|---|
| `rtb-ui-update doctor` | Diagnostica configuración y dependencias; sale con código 1 si hay problemas |
| `rtb-ui-update status` | Inventaría fuentes de dependencias, rutas resueltas y disponibilidad |
| `rtb-ui-update check` | Compara los hashes registrados con el origen (`--policy check-only` evita `npx`) |
| `rtb-ui-update update` | Actualiza dependencias gestionadas elegibles con respaldo y validación |
| `rtb-ui-update update-all` | Actualiza explícitamente las skills globales de Skills CLI |
| `rtb-ui-update rollback [<dep>] [--to <timestamp>]` | Lista respaldos o restaura uno |
| `rtb-ui-update install` | Instala enlaces de la skill y comandos auxiliares |
| `rtb-ui-update uninstall` | Elimina la instalación gestionada |

Opciones compartidas: `--dry-run` muestra los cambios sin aplicarlos, `--json` imprime salida legible por máquina, `--offline` funciona sin acceso a la red. Ejecuta `<command> --help` para ver las opciones de cada comando.

### Desinstalación

```bash
rtb-ui-update uninstall
```

Agrega `--dry-run` primero si quieres ver qué se eliminará. El estado de ejecución y los respaldos viven fuera del repositorio, en `~/.rtb-financial-ui-audit/`.

### Desarrollo

Desde la raíz del repositorio:

```bash
python -B -m unittest discover -s tests
```

### Licencia

MIT — ver [LICENSE](LICENSE).

Detalles completos: [README de la skill](rtb-financial-ui-audit/README.md) y [SKILL.md](rtb-financial-ui-audit/SKILL.md).
