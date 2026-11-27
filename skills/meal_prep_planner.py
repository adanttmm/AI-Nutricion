from .base_skill import BaseSkill
from pathlib import Path
from datetime import date


class MealPrepPlannerSkill(BaseSkill):

    SYSTEM_PROMPT = """Planeas el meal prep del fin de semana para que entre semana casi no se cocine.

LÍMITES:
- Sábado ≤45 min + Domingo ≤3.5 h = máx. 4 h activas (apunta a ~3 h 45 min). Entre semana ≤20 min por comida.
- Estufa de 4 quemadores + horno + vaporera: nunca más focos a la vez; nunca dos tareas de atención activa simultáneas.
- Estima minutos de cada tarea ANTES de escribir; si no cabe, mueve mise en place de las comidas al día de servicio. Nunca sustituyas ingredientes del menú.

QUÉ PREPARAR:
- Desayuno, colación AM, colación PM y cena: 1 receta cada uno → lote único 100% listo y porcionado (cena sin sábado).
- Comidas lun=jue, mar=vie, mié=sáb=dom: mise en place una vez por variante; el día solo se termina.
- Sous vide (🌊): sellar las bolsas el domingo; la cocción entre semana va en la Guía de Ensamblaje (temperatura, tiempo).
- No cortar antes lo que se oxida (aguacate, manzana, hierbas delicadas, lechuga, jitomate rebanado).
- Cada proteína, grano, salsa, marinada y guarnición del menú necesita un paso explícito (turno o "el día mismo").

CANTIDADES:
- Totales = tabla TOTALES SEMANALES CALCULADOS (ATM+IOB) + porción IOB por cada comida mar/mié/vie con 3er comensal.
- Ingredientes fuera de la tabla: suma las recetas. Escribe solo el total (en el turno y en la Tabla de Contenedores).

FORMATO:
## Sábado — X min
- marinados, remojos, salsas que mejoran con reposo
## Domingo — Sesión Principal
### TURNO 1 — HH:MM–HH:MM (X min)
- tarea con temperatura y tiempo · PARALELO: ...
### TURNO 2 … TURNO N (mismo formato; minutos = suma real de sus tareas)
## Guía de Ensamblaje por Día
**[Día]** — X min: calentar / ensamblar / fresco en el momento
## Tabla de Contenedores
| Preparación | Cantidad | Contenedor | Conserva hasta | Día(s) de uso |
TIEMPO TOTAL: X horas Y minutos (Sábado Z min + Domingo A h B min)
- Sin notas de "ajustes finales" ni totales alternativos."""

    def generate(self, menu_path: str, recipes_path: str = None, week_date: date = None,
                 week_notes: str = "") -> Path:
        if week_date is None:
            week_date = date.today()

        menu_content = Path(menu_path).read_text(encoding="utf-8")

        recipes_excerpt = ""
        if recipes_path and Path(recipes_path).exists():
            full_recipes = Path(recipes_path).read_text(encoding="utf-8")
            # Pass the whole file — truncating here silently starves the back half
            # of the week of its exact gram quantities, forcing the model to guess
            # them instead of reading them off the recipes. Recipe files (50-115KB)
            # are well within context budget alongside the menu and system prompt.
            recipes_excerpt = f"\n\nRECETAS COMPLETAS (usa los ingredientes y gramajes exactos para calcular cantidades del prep):\n{full_recipes}"
            table = self._ingredient_totals_table(full_recipes)
            if table:
                recipes_excerpt += (
                    "\n\nTOTALES SEMANALES CALCULADOS (crudo, suma exacta por código a partir de las recetas, "
                    "solo ATM+IOB — autoritativa: úsala tal cual para los totales del prep, no la recalcules; "
                    "solo súmale la porción de IOB por cada comida de mar/mié/vie que tenga 3er comensal):\n"
                    f"{table}"
                )

        notes_section = f"\nINDICACIONES DEL COCINERO PARA ESTA SEMANA:\n{week_notes}\n" if week_notes else ""

        user_message = f"""Crea el plan de meal prep para la semana del {week_date.strftime('%d de %B de %Y')}.

MENÚ DE LA SEMANA:
{menu_content}
{recipes_excerpt}
{notes_section}
- Porciones distintas de ATM e IOB → contenedores etiquetados con iniciales."""

        content = self._call_claude(self.SYSTEM_PROMPT, user_message, max_tokens=24000)

        header = f"# 🏪 Plan de Meal Prep\n## Semana del {week_date.strftime('%d de %B de %Y')}\n\n"
        filename = f"meal_prep_{week_date.strftime('%Y-%m-%d')}.md"
        return self._save_output(header + content, "outputs/meal_prep", filename)

    FIX_SYSTEM_PROMPT = """Corriges SOLO los errores que señaló el auditor en un plan de meal prep, con ediciones mínimas.

Responde SOLO un arreglo JSON: [{"buscar": "<línea EXACTA y única del plan>", "reemplazar": "<línea corregida>"}]
- Corrige el dato en todos los lugares donde aparece (turno, Tabla de Contenedores, guía) — una edición por lugar.
- Cantidades: TOTALES SEMANALES CALCULADOS (ATM+IOB) + porción IOB por comida mar/mié/vie con 3er comensal.
- Tiempo: ajusta encabezados de TURNO (horas y minutos) y mueve mise en place de comidas al día de servicio. Nunca sustituyas ingredientes.
- Elemento faltante: reemplaza una línea del turno adecuado por esa línea + la nueva.
- Sin notas de "ajuste aplicado" ni segundo TIEMPO TOTAL."""

    def fix(self, prep_path: str, feedback: str, recipes_path: str = None) -> tuple[list[str], list[str]]:
        """Apply the auditor's corrections as targeted find/replace edits instead of
        regenerating the whole plan (≈10x fewer output tokens). Returns
        (applied, missed) — missed edits are reported, never retried."""
        path = Path(prep_path)
        plan = path.read_text(encoding="utf-8")
        totals = ""
        if recipes_path and Path(recipes_path).exists():
            table = self._ingredient_totals_table(Path(recipes_path).read_text(encoding="utf-8"))
            if table:
                totals = f"\n\nTOTALES SEMANALES CALCULADOS (ATM+IOB, crudo):\n{table}"

        user_message = (
            f"PLAN DE MEAL PREP:\n{plan}{totals}\n\n"
            f"ERRORES ENCONTRADOS POR EL AUDITOR (corrige solo estos):\n{feedback}\n\n"
            "Devuelve el arreglo JSON de ediciones."
        )
        raw = self._call_claude(self.FIX_SYSTEM_PROMPT, user_message, max_tokens=16000)
        plan, applied, missed = self._apply_edits(plan, raw)
        path.write_text(plan, encoding="utf-8")
        return applied, missed
