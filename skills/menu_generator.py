from .base_skill import BaseSkill
from pathlib import Path
from datetime import date, timedelta
import re
import yaml

from . import recipe_refs, recipe_scout, recipe_style, weather_scraper


class MenuGeneratorSkill(BaseSkill):

    SYSTEM_PROMPT = """Creas el menú semanal de ATM e IOB: platillos caseros SENCILLOS, RÁPIDOS y SABROSOS, porciones por persona.

COCINA:
- Máx. 30 min activos y 8 ingredientes por platillo (sin sal, pimienta, aceite); sartén, horno, olla de presión, licuadora, vaporera, sous vide.
- Sabor con básicos: dorar, ajo/cebolla, cítricos, chiles, hierbas, especias, salsas caseras.
- Mexicana primero; luego japonesa, thai, italiana, mediterránea, peruana.
- Nombres cortos (≤6 palabras, sin "—").
- Temporada de CDMX del mes y clima del bloque "PRONÓSTICO DEL CLIMA" (caldos en frío/lluvia, frescos en calor).
- Ingredientes de Costco CDMX, City Market Santa Fe o mercado; nada premium mar/mié/vie (3er comensal).

REGLAS:
- 7 días completos. Un platillo para ambos; solo cambian porciones.
- Kcal y macros de cada persona ±5 % de sus metas (peso COCIDO). Los alimentos del plan son solo referencia.
- No repetir (ni aproximadamente: misma proteína + técnica + sabor) los "PLATILLOS DE SEMANAS ANTERIORES".
- Proteína principal de comida/cena: máx. 2 veces por semana.
- Cumple las indicaciones del cocinero de la semana.
- Estilo del bloque "ESTILO DE REFERENCIA"; cualquier ejemplo se puede adaptar (proteína magra, integral, yogur por crema, horno por fritura).
- "RECETAS NUEVAS ENCONTRADAS EN LA WEB": basa en ellas 3–5 platillos únicos, adaptados a las metas.
- "RECETAS DE REFERENCIA DEL COCINERO": puedes basar 1–2 platillos en las más sencillas.
- Platillo basado en una receta web o de referencia: debajo del nombre `📌 *Inspirado en: [nombre] (ref: <id exacto>)*`. Nunca inventes ids.

ESTRUCTURA (≈6 recetas únicas):
- Desayuno, colación AM, colación PM: 1 platillo idéntico toda la semana.
- Comida: A lun+jue · B mar+vie · C mié+sáb+dom.
- Cena: 1 platillo idéntico; sábado = comida trampa 🎉.
- Sous vide para proteínas entre semana: bolsa sellada el domingo, cocción 45–90 min el día (🌊).

FORMATO (días `## LUNES DD DE MES`; 🏪 = prep domingo, 🌊 = sous vide entre semana, bandera = gastronomía):
### 🌅 Desayuno 🏪 [bandera]
**[Nombre]**
| | 🧔 ATM | 👤 IOB |
|---|---|---|
| kcal · P · C · G | XXX · XXg · XXg · XXg | XXX · XXg · XXg · XXg |
| [ingrediente que difiere] | XXg | XXg |
- Igual para ### 🍎 Colación AM · ### 🍽️ Comida *(mar/mié/vie: 3er comensal — porción IOB)* · ### 🌿 Colación PM · ### 🌙 Cena.
- Pesos cocidos. Al final: tabla resumen de totales diarios por persona y promedios semanales. Sin lista de compras."""

    def generate(
        self, diet_plan_path: str, week_start: date = None,
        ratings_context: str = "", week_notes: str = "", use_history: bool = True,
    ) -> Path:
        if week_start is None:
            today = date.today()
            days_until_monday = (7 - today.weekday()) % 7 or 7
            week_start = today + timedelta(days=days_until_monday)

        with open(diet_plan_path, encoding="utf-8") as f:
            diet_plan = yaml.safe_load(f)

        # menu_history.txt is written every run (see bottom of this method) and,
        # by default, always read back — this is the anti-repetition mechanism
        # (the model drifts back to the same handful of favorite dishes without
        # an explicit "don't repeat this" list). use_history=False exists only
        # for one-off testing/exploration, never for real weekly runs.
        history = ""
        history_path = Path("data/menu_history.txt")
        if use_history and history_path.exists():
            text = history_path.read_text(encoding="utf-8").strip()
            if text:
                history = (
                    "\n\nPLATILLOS DE SEMANAS ANTERIORES (REGLA DURA — ver arriba, "
                    f"prohibido repetir exacta o aproximadamente):\n{self._recent_history_weeks(text, weeks=4)}"
                )

        gym_days = self.user_profile.get("activity", {}).get("gym", {}).get("days", [])
        salsa_days = self.user_profile.get("activity", {}).get("salsa_dancing", {}).get("days", [])
        gym_bonus = diet_plan.get("context", {}).get("gym_calorie_bonus", 150)
        salsa_bonus = diet_plan.get("context", {}).get("salsa_calorie_bonus", 100)
        # Convention already fixed by the system prompt: the gym bonus applies to
        # ATM (who does gym), the salsa bonus to IOB (who does salsa dancing).
        colacion_pm_base = self._colacion_pm_base(diet_plan)
        day_names = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
        days_info = []
        for i, day_name in enumerate(day_names):
            d = week_start + timedelta(days=i)
            notes = []
            if day_name in gym_days:
                notes.append(f"+{gym_bonus} kcal (gym, ATM)")
            if day_name in salsa_days:
                notes.append(f"+{salsa_bonus} kcal (salsa, IOB)")
            line = f"- {day_name.capitalize()} {d.strftime('%d/%m')}: {', '.join(notes) if notes else 'día normal'}"

            # Compute the EXACT Colación PM target per person for this day —
            # don't leave the addition to the model, that's exactly what was
            # landing wrong (validator kept rejecting gym/salsa days for under-
            # shooting calories because the bonus wasn't reliably applied).
            if colacion_pm_base:
                exact = []
                for person, base in colacion_pm_base.items():
                    bonus = 0
                    if person == "ATM" and day_name in gym_days:
                        bonus = gym_bonus
                    elif person == "IOB" and day_name in salsa_days:
                        bonus = salsa_bonus
                    total = base + bonus
                    detail = f"{base:.0f}+{bonus} bono" if bonus else f"{base:.0f}, sin bono"
                    exact.append(f"{person}={total:.0f} kcal ({detail})")
                line += f"\n    → Colación PM OBJETIVO EXACTO (usa este número, no recalcules): {' · '.join(exact)}"
            days_info.append(line)

        is_parsed = self._is_parsed_diet(diet_plan)
        plan_context = self._build_plan_context(diet_plan, is_parsed)

        cheat_day = (
            diet_plan.get("cheat_meal", {}).get("preferred_day")
            or diet_plan.get("context", {}).get("cheat_meal", {}).get("preferred_day", "sábado")
        )
        cheat_time = (
            diet_plan.get("cheat_meal", {}).get("preferred_time")
            or diet_plan.get("context", {}).get("cheat_meal", {}).get("preferred_time", "cena")
        )

        notes_block = ""
        if week_notes:
            notes_block = (
                f"\n\n📋 INDICACIONES ESPECIALES DEL COCINERO PARA ESTA SEMANA:\n{week_notes}\n"
                "Adapta el menú teniendo en cuenta estas indicaciones — tienen prioridad sobre las preferencias generales."
            )

        ratings_block = f"\n\n{ratings_context}" if ratings_context else ""

        refs = recipe_refs.menu_context()
        refs_block = f"\n\n{refs}" if refs else ""

        # Forecast for the menu week's own dates (Open-Meteo, SMN fallback).
        # Fails soft to "" — the model then falls back to the season-only
        # climate rule in SYSTEM_PROMPT.
        weather_block = ""
        formatted_forecast = weather_scraper.forecast_block_for_week(week_start)
        if formatted_forecast:
            weather_block = f"\n\n{formatted_forecast}"
            print(f"  🌦️  Pronóstico incluido ({formatted_forecast.count(chr(10))} días)")
        else:
            print("  ⚠️  Sin pronóstico del clima para la semana del menú — se usa solo la temporada")

        # Live web search for new recipes in the reference style (cached per week,
        # fails soft to "").
        recent = self._recent_history_weeks(history_path.read_text(encoding="utf-8"), weeks=4) \
            if history_path.exists() else ""
        web_block = recipe_scout.menu_block(
            recipe_scout.get_or_find(week_start, formatted_forecast, recent)
        )
        web_block = f"\n\n{web_block}" if web_block else ""

        user_message = (
            f"Genera el menú completo para la semana del {week_start.strftime('%d de %B de %Y')} (lunes a domingo).\n\n"
            f"{plan_context}\n\n"
            f"ACTIVIDAD DE LA SEMANA:\n{chr(10).join(days_info)}\n\n"
            f"Comida trampa: {cheat_day.capitalize()} en la {cheat_time}"
            f"{weather_block}"
            f"{history}"
            f"{refs_block}"
            f"{web_block}"
            f"{ratings_block}"
            f"{notes_block}\n\n"
            "Genera los 7 días completos con todos los tiempos de comida según el formato indicado."
        )

        # ~25k output tokens on average — a 24k cap made it truncate and re-run the whole call.
        system = "\n\n".join(b for b in (self.SYSTEM_PROMPT, recipe_style.prompt_block()) if b)
        content = self._call_claude(system, user_message, max_tokens=48000)

        header = f"# 🍽️ Menú Semanal\n## Semana del {week_start.strftime('%d de %B de %Y')}\n\n"
        filename = f"menu_{week_start.strftime('%Y-%m-%d')}.md"
        output_path = self._save_output(header + content, "outputs/menus", filename)

        history_path.parent.mkdir(parents=True, exist_ok=True)
        # Only genuine dish-title lines: exactly one bold span covering the whole
        # line, AND not a nutrition-summary line. The bold-span check alone isn't
        # enough — some generations wrap an entire "Totales ... kcal" line in a
        # single bold span too, which would otherwise pass and crowd out real
        # dish names in the history the next generation sees.
        # `:` at the end (outside the bold markers) means it's a section label like
        # "**Proteínas:**" or "**Preparar el domingo:**", not a dish title — those
        # slipped into menu_history.txt and polluted the "don't repeat" list with
        # junk that isn't a repeatable dish.
        _SUMMARY_RE = re.compile(r'(?i)totales?\b|\bkcal\b')
        dish_lines = [
            line.strip()
            for line in content.split("\n")
            if (s := line.strip()).startswith("**") and s.endswith("**") and s.count("**") == 2
            and not s[2:-2].strip().endswith(":")
            and not _SUMMARY_RE.search(s)
        ]
        # De-dupe: the same dish legitimately appears on 2-4 days within one week
        # by design (meal-prep variant reuse) — write each unique dish once, not
        # once per day, so a week's own repeats don't crowd out older weeks.
        unique_dishes = list(dict.fromkeys(dish_lines))
        with open(history_path, "a", encoding="utf-8") as f:
            f.write(f"\n=== Semana {week_start.strftime('%Y-%m-%d')} ===\n")
            f.write("\n".join(unique_dishes) + "\n")

        return output_path

    FIX_SYSTEM_PROMPT = """Corriges SOLO los días que el auditor marcó fuera de metas, con ediciones mínimas de porciones. No cambies platillos, nombres ni estructura.

Responde SOLO un arreglo JSON: [{"buscar": "<línea EXACTA del menú>", "reemplazar": "<línea corregida>"}]
- Un "buscar" repetido se reemplaza en todas sus apariciones; para un solo día usa texto único de ese día.
- Ajusta gramos y la fila "kcal · P · C · G" de forma coherente (P y C 4 kcal/g, G 9 kcal/g).
- Actualiza la tabla resumen final de los días que cambies.
- Nunca subas carbohidrato o grasa que estén por debajo de la meta."""

    def fix(self, diet_plan_path: str, menu_path: str, feedback: str) -> tuple[list[str], list[str]]:
        """Apply the nutrition auditor's corrections as targeted edits instead of
        regenerating the whole menu. Returns (applied, missed)."""
        with open(diet_plan_path, encoding="utf-8") as f:
            diet_plan = yaml.safe_load(f)
        path = Path(menu_path)
        menu = path.read_text(encoding="utf-8")
        user_message = (
            f"{self._build_plan_context(diet_plan, self._is_parsed_diet(diet_plan))}\n\n"
            f"MENÚ:\n{menu}\n\n"
            f"ERRORES ENCONTRADOS POR EL AUDITOR (corrige solo estos):\n{feedback}\n\n"
            "Devuelve el arreglo JSON de ediciones."
        )
        raw = self._call_claude(self.FIX_SYSTEM_PROMPT, user_message, max_tokens=16000)
        menu, applied, missed = self._apply_edits(menu, raw, replace_all=True)
        path.write_text(menu, encoding="utf-8")
        return applied, missed

    @staticmethod
    def _recent_history_weeks(history_text: str, weeks: int = 3) -> str:
        """Return the last N *distinct* week-blocks (marked by '=== Semana
        YYYY-MM-DD ==='), not a raw character-count tail.

        A fixed character tail silently starves this once the file grows: one
        week's own intentionally-repeated dishes (same recipe reused 2-4x across
        days, by design, for meal-prep efficiency) alone can fill a few thousand
        characters, pushing genuinely older weeks out of view — which is exactly
        why specific dishes kept recurring for months (some appeared 15-20+
        times across the accumulated history without ever being visible to the
        model as "already used").

        Also collapses repeated blocks for the *same* week (retries within one
        run, or re-running the script for a week already generated, each append
        another block) down to the latest one, so "last 3 weeks" means 3
        distinct calendar weeks — not 3 duplicate attempts at the same week.
        """
        matches = list(re.finditer(r'^=== Semana (\S+) ===\s*\n', history_text, re.MULTILINE))
        if not matches:
            return history_text
        blocks: dict[str, str] = {}
        for i, m in enumerate(matches):
            start = m.start()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(history_text)
            blocks.pop(m.group(1), None)  # drop earlier attempt's position, if any
            blocks[m.group(1)] = history_text[start:end].strip()
        return "\n\n".join(list(blocks.values())[-weeks:])

    @staticmethod
    def _colacion_pm_base(diet_plan: dict) -> dict:
        """Return {person: base_colacion_pm_kcal} straight from the parsed diet
        plan, for both combined (two-person) and single-person plan formats.
        Empty dict if the plan doesn't carry a parsed meal_structure (e.g. the
        template plan) — callers must treat that as "can't compute, skip"."""
        out = {}
        if diet_plan.get("document_type") == "combined_diet_plan" and "persons" in diet_plan:
            for person, data in diet_plan.get("persons", {}).items():
                cal = data.get("meal_structure", {}).get("colacion_pm", {}).get("calories")
                if cal:
                    out[person] = cal
        else:
            person = diet_plan.get("person", "")
            cal = diet_plan.get("meal_structure", {}).get("colacion_pm", {}).get("calories")
            if person and cal:
                out[person] = cal
        return out

    @staticmethod
    def _is_parsed_diet(diet_plan: dict) -> bool:
        if diet_plan.get("document_type") in ("combined_diet_plan", "diet_plan"):
            return True
        meal_structure = diet_plan.get("meal_structure", {})
        for meal in meal_structure.values():
            if isinstance(meal, dict) and "foods" in meal:
                return True
        return False

    def _build_plan_context(self, diet_plan: dict, is_parsed: bool) -> str:
        """Build the diet plan section of the user message based on plan type."""
        if not is_parsed:
            return (
                "PLAN NUTRICIONAL (template):\n"
                + yaml.dump(diet_plan, allow_unicode=True, default_flow_style=False, indent=2)
            )

        doc_type = diet_plan.get("document_type", "diet_plan")

        # ── Combined plan: two people with individual targets ─────────────────
        if doc_type == "combined_diet_plan" and "persons" in diet_plan:
            return self._build_combined_context(diet_plan)

        # ── Single parsed plan ────────────────────────────────────────────────
        return self._build_single_context(diet_plan)

    @staticmethod
    def _fmt_meal(meal: dict, label: str) -> list:
        """Format one meal block: macro targets first, foods as brief reference."""
        if not meal:
            return []
        lines = [f"\n  {label} → OBJETIVO: {meal.get('calories','?')} kcal · "
                 f"P {meal.get('protein_g','?')}g · "
                 f"C {meal.get('carbs_g','?')}g · "
                 f"G {meal.get('fat_g','?')}g"]
        foods = meal.get("foods", [])
        if foods:
            ref = ", ".join(f.get('name','') for f in foods if f.get('name'))
            if ref:
                lines.append(f"    (referencia nutric. del médico: {ref} — diseñar platillo DIFERENTE)")
        return lines

    def _build_single_context(self, diet_plan: dict) -> str:
        person = diet_plan.get("person", "")
        goal = diet_plan.get("goal", "")
        nutritionist = diet_plan.get("nutritionist", "")
        targets = diet_plan.get("daily_targets", {})
        meal_structure = diet_plan.get("meal_structure", {})

        lines = [f"PLAN NUTRICIONAL DEL NUTRIÓLOGO — {person}"]
        if nutritionist:
            lines.append(f"Nutriólogo: {nutritionist}")
        if goal:
            lines.append(f"Objetivo: {goal}")
        lines.append(
            f"\nMETAS DIARIAS: {targets.get('calories','?')} kcal · "
            f"P {targets.get('protein_g','?')}g · "
            f"C {targets.get('carbs_g','?')}g · "
            f"G {targets.get('fat_g','?')}g"
        )
        lines.append("\nOBJETIVOS DE MACROS POR TIEMPO (diseñar platillos originales que alcancen estos valores):")
        meal_labels = {
            "desayuno": "Desayuno", "colacion_am": "Colación AM",
            "comida": "Comida", "colacion_pm": "Colación PM", "cena": "Cena",
        }
        for key, label in meal_labels.items():
            lines += self._fmt_meal(meal_structure.get(key), label)

        for s in diet_plan.get("supplements", []):
            lines.append(f"\n  Suplemento: {s.get('name','')} {s.get('dose','')} — {s.get('timing','')}")
        for inst in diet_plan.get("special_instructions", []):
            lines.append(f"  Instrucción: {inst}")
        return "\n".join(lines)

    def _build_combined_context(self, diet_plan: dict) -> str:
        persons = diet_plan.get("persons", {})
        household = diet_plan.get("household", {})
        shopping = household.get("shopping_daily_totals", {})

        lines = [
            "PLAN NUTRICIONAL COMBINADO — dos personas con PORCIONES INDIVIDUALES",
            "Se cocina UN SOLO PLATILLO para ambas; las cantidades de ingredientes varían por persona.",
            "",
        ]

        meal_labels = {
            "desayuno": "Desayuno", "colacion_am": "Colación AM",
            "comida": "Comida", "colacion_pm": "Colación PM", "cena": "Cena",
        }

        for person, data in persons.items():
            targets = data.get("daily_targets", {})
            meal_structure = data.get("meal_structure", {})
            goal = data.get("goal", "")
            lines.append(f"── {person} {'(objetivo: ' + goal + ')' if goal else ''}")
            lines.append(
                f"  META DIARIA: {targets.get('calories','?')} kcal · "
                f"P {targets.get('protein_g','?')}g · "
                f"C {targets.get('carbs_g','?')}g · "
                f"G {targets.get('fat_g','?')}g"
            )
            lines.append("  Objetivos por tiempo de comida (crear platillos creativos que alcancen estos macros):")
            for key, label in meal_labels.items():
                lines += self._fmt_meal(meal_structure.get(key), label)
            for s in data.get("supplements", []):
                lines.append(f"  Suplemento: {s.get('name','')} {s.get('dose','')} — {s.get('timing','')}")
            for inst in data.get("special_instructions", []):
                lines.append(f"  Instrucción: {inst}")
            lines.append("")

        if shopping:
            lines.append(
                f"TOTALES PARA COMPRAS (ATM+IOB): {shopping.get('calories','?')} kcal · "
                f"P {shopping.get('protein_g','?')}g · "
                f"C {shopping.get('carbs_g','?')}g · "
                f"G {shopping.get('fat_g','?')}g"
            )

        lines.append(
            "\nREGLAS DE PORCIONES:"
            "\n• Diseñar platillos ORIGINALES para cada tiempo. Los alimentos del nutriólogo son referencia nutricional, no recetas a reproducir."
            "\n• Para AMBAS personas: elegir los ingredientes que quieras, pero calcular los gramos para que los macros del tiempo de comida coincidan con sus OBJETIVOS individuales (±3%)."
            "\nEjemplo de escala: si ATM necesita 520 kcal en comida y IOB necesita 400 kcal, y el platillo elegido es salmón (208 kcal/100g) → ATM 250g, IOB 192g."
            "\n• Cada tiempo de comida DEBE mostrar la tabla con macros y porciones de cada persona por separado."
        )
        return "\n".join(lines)
