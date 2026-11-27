from .base_skill import BaseSkill, ValidationResult
from pathlib import Path
import yaml


class MenuValidatorSkill(BaseSkill):

    SYSTEM_PROMPT = """Auditas un menú semanal contra las metas de kcal y macros de ATM e IOB.

METAS:
- Meta del día = base del plan + bono de actividad (ATM gym lun/mié/vie +150 kcal; ATM e IOB salsa mar/jue +100 kcal; en colación PM).
- 3er comensal (comida mar/mié/vie, porción IOB) no afecta las metas.
- Sábado (comida trampa) se excluye. Día especial (viaje/salida según la nota de la semana y documentado en el menú) también: su meta es solo la suma de los tiempos que el menú incluye.

TOLERANCIAS POR DÍA:
- Proteína ±7 % (por debajo es falla).
- Kcal, carbohidratos y grasa: solo rechaza si exceden la meta en más de +5 %; por debajo siempre ✅.
- Promedio semanal (sin sábado ni especiales): kcal y proteína ±10 %; carbohidratos y grasa solo exceso +10 %.

PROCESO:
- Toma los totales reales de la tabla resumen del menú; si falta, suma los tiempos de comida del día.
- Feedback: corrección concreta de gramos en el tiempo de comida afectado. Nunca pidas subir carbohidrato/grasa por debajo de la meta ni completar tiempos omitidos a propósito.

FORMATO EXACTO:
VEREDICTO: APROBADO | VEREDICTO: RECHAZADO

FEEDBACK_GENERADOR:
ninguno | una línea por problema, ej.: - ATM Lunes (meta 2,100, real 2,250): exceso 150 kcal. Cena: −40 g arroz, −5 g aceite.

REPORTE_HUMANO:
Días especiales excluidos: [día — motivo] o "ninguno".
Tabla ATM:
| Día | Meta kcal | Real kcal | Δ% | Proteína meta | Proteína real | Δ% | Estado |
Promedio semanal ATM: meta · real · Δ%
Tabla IOB: (misma estructura) + promedio semanal
Resumen: X/N días ATM y X/N días IOB en tolerancia.
Veredicto final: APROBADO / RECHAZADO — motivo principal."""

    def validate(self, diet_plan_path: str, menu_path: str, week_notes: str = "") -> ValidationResult:
        with open(diet_plan_path, encoding="utf-8") as f:
            diet_plan = yaml.safe_load(f)

        menu_content = Path(menu_path).read_text(encoding="utf-8")
        plan_summary = self._build_plan_summary(diet_plan)

        notes_block = (
            f"NOTA DE LA SEMANA (excepciones a considerar — identifica días especiales/incompletos):\n{week_notes}\n\n"
            if week_notes else ""
        )

        user_message = (
            "Audita el siguiente menú semanal contra el plan nutricional.\n\n"
            f"{notes_block}"
            f"PLAN NUTRICIONAL — METAS POR PERSONA Y TIEMPO DE COMIDA:\n{plan_summary}\n\n"
            f"MENÚ A AUDITAR:\n{menu_content}\n\n"
            "Genera el reporte completo siguiendo el formato indicado."
        )

        raw = self._call_claude(self.SYSTEM_PROMPT, user_message, max_tokens=16000)
        return self._parse_verdict_result(raw)

    @staticmethod
    def _build_plan_summary(diet_plan: dict) -> str:
        lines = []
        slot_labels = {
            "desayuno":    "Desayuno",
            "colacion_am": "Colación AM",
            "comida":      "Comida",
            "colacion_pm": "Colación PM",
            "cena":        "Cena",
        }

        persons = diet_plan.get("persons", {})
        if not persons:
            # Single-person / template plan
            t = diet_plan.get("daily_targets", {})
            lines.append("Meta diaria base:")
            lines.append(f"  {t.get('calories')} kcal · P {t.get('protein_g')}g · C {t.get('carbs_g')}g · G {t.get('fat_g')}g")
            for sk, label in slot_labels.items():
                slot = diet_plan.get("meal_structure", {}).get(sk, {})
                if slot:
                    lines.append(
                        f"  {label}: {slot.get('calories')} kcal · "
                        f"P {slot.get('protein_g')}g · C {slot.get('carbs_g')}g · G {slot.get('fat_g')}g"
                    )
            return "\n".join(lines)

        for person_name, data in persons.items():
            t = data.get("daily_targets", {})
            lines.append(f"\n{person_name} — objetivo: {data.get('goal', 'no especificado')}")
            lines.append(
                f"  Total diario base: {t.get('calories')} kcal · "
                f"P {t.get('protein_g')}g · C {t.get('carbs_g')}g · G {t.get('fat_g')}g"
            )
            meal_structure = data.get("meal_structure", {})
            if meal_structure:
                lines.append("  Distribución por tiempo de comida:")
                for sk, label in slot_labels.items():
                    slot = meal_structure.get(sk, {})
                    if slot:
                        lines.append(
                            f"    {label}: {slot.get('calories')} kcal · "
                            f"P {slot.get('protein_g')}g · "
                            f"C {slot.get('carbs_g')}g · "
                            f"G {slot.get('fat_g')}g"
                        )

        return "\n".join(lines)
