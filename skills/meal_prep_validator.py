from .base_skill import BaseSkill, ValidationResult
from pathlib import Path
import re


class MealPrepValidatorSkill(BaseSkill):

    SYSTEM_PROMPT = """Auditas un plan de meal prep contra el menú y las recetas de la semana.

FALLA AUTOMÁTICA (→ RECHAZADO):
- Falta una proteína, grano, salsa/caldo/aderezo o cualquier elemento del menú sin paso de prep.
- Total de un ingrediente fuera de ±10 % de: tabla TOTALES SEMANALES CALCULADOS (ATM+IOB) + porción IOB por cada comida mar/mié/vie con 3er comensal. Ese excedente por 3er comensal es correcto.
- Ingrediente de la tabla que requiere prep (proteína, grano, salsa) sin total en el plan.
- Más de 4 h totales (Sábado ≤45 min + Domingo ≤3.5 h según el tiempo calculado por código), turnos sin minutos, o tareas de atención activa simultáneas.
ADVERTENCIA (no rechaza): trabajo duplicado evitable, conservación, prioridades.
- Lo que la nota de la semana dice que ya está preparado no necesita paso.

FORMATO EXACTO:
VEREDICTO: APROBADO | VEREDICTO: RECHAZADO

FEEDBACK_GENERADOR:
ninguno | un punto por problema, concreto y accionable (dato del plan vs. esperado)

REPORTE_HUMANO:
## ✅ Correcto
## ⚠️ Advertencias
## ❌ Problemas Críticos   (cita ambos números en cada discrepancia; "ninguno" si no hay)
## 📝 Veredicto
Calificación 1–10 y una línea con el motivo principal."""

    def validate(self, menu_path: str, meal_prep_path: str, recipes_path: str = None,
                 week_notes: str = "") -> ValidationResult:
        menu_content = Path(menu_path).read_text(encoding="utf-8")
        prep_content = Path(meal_prep_path).read_text(encoding="utf-8")

        recipes_section = ""
        totals_section = ""
        if recipes_path and Path(recipes_path).exists():
            # Pass the whole file — truncating here blinds the audit to exactly the
            # back half of the week whose quantities most need checking.
            recipes_content = Path(recipes_path).read_text(encoding="utf-8")
            recipes_section = f"\n\nRECETAS (ingredientes y técnicas de referencia):\n{recipes_content}"
            totals_section = self._build_totals_reference(recipes_content)

        notes_section = (
            "\nNOTA DE LA SEMANA DEL COCINERO (sobrantes / inventario — lo que ya está preparado no "
            f"necesita paso de prep; respeta lo que la nota indica):\n{week_notes}\n"
        ) if week_notes else ""

        user_message = f"""Audita el siguiente plan de meal prep comparándolo con el menú de la semana.

MENÚ DE LA SEMANA:
{menu_content}
{recipes_section}
{totals_section}
{self._time_check(prep_content)}
{notes_section}

PLAN DE MEAL PREP A AUDITAR:
{prep_content}

Genera el reporte de auditoría completo siguiendo el formato indicado."""

        raw = self._call_claude(self.SYSTEM_PROMPT, user_message, max_tokens=16000)
        return self._parse_verdict_result(raw)

    _CLOCK_RE = re.compile(r"(\d{1,2}):(\d{2})\s*(?:–|-|a)\s*(\d{1,2}):(\d{2})")
    _MIN_RE = re.compile(r"\((\d+)\s*min")

    @classmethod
    def _heading_minutes(cls, heading: str) -> int | None:
        """Minutes for one heading: clock range if present (harder to fudge),
        otherwise the "(NN min)" it declares."""
        m = cls._CLOCK_RE.search(heading)
        if m:
            h1, m1, h2, m2 = map(int, m.groups())
            return (h2 * 60 + m2) - (h1 * 60 + m1)
        m = cls._MIN_RE.search(heading) or re.search(r"(\d+)\s*min", heading)
        return int(m.group(1)) if m else None

    @classmethod
    def compute_weekend_minutes(cls, prep_content: str) -> tuple[int | None, int | None]:
        """(saturday_min, sunday_min) summed by code from the plan's own headings —
        the planner's self-reported TIEMPO TOTAL has been wrong in both directions."""
        sat = None
        turnos = []
        for line in prep_content.splitlines():
            s = line.strip()
            if sat is None and re.match(r"^#{1,2} .*s[áa]bado", s, re.IGNORECASE):
                sat = cls._heading_minutes(s)
            elif re.match(r"^#{2,4}\s*TURNO", s, re.IGNORECASE):
                mins = cls._heading_minutes(s)
                if mins is not None:
                    turnos.append(mins)
        return sat, (sum(turnos) if turnos else None)

    @classmethod
    def _time_check(cls, prep_content: str) -> str:
        sat, sun = cls.compute_weekend_minutes(prep_content)
        if sun is None:
            return ""
        total = (sat or 0) + sun
        return (
            "\nTIEMPO CALCULADO POR CÓDIGO (suma de los encabezados del propio plan — autoritativo para el "
            "punto 9; si el TIEMPO TOTAL que declara el plan no coincide, es un error del plan): "
            f"Sábado {sat if sat is not None else '?'} min + Domingo {sun} min (suma de TURNOS) = "
            f"{total // 60} h {total % 60:02d} min. Límite: 4 h 00 min.\n"
        )

    @classmethod
    def _build_totals_reference(cls, recipes_content: str) -> str:
        """Format the shared code-computed ingredient totals as an authoritative
        reference block for the audit prompt (see BaseSkill._ingredient_totals_table)."""
        table = cls._ingredient_totals_table(recipes_content)
        if not table:
            return ""
        return (
            "\n\nTOTALES SEMANALES CALCULADOS (crudo, suma exacta por código a partir de "
            "las recetas — usa esta tabla como referencia autoritativa para el punto 5, "
            "no la recalcules; es solo ATM+IOB, ver punto 5 para cómo sumar el 3er comensal "
            "cuando aplique):\n"
            f"{table}"
        )
