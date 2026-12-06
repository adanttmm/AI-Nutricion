from .base_skill import BaseSkill
from pathlib import Path
from datetime import date


STORE_CRITERIA = """CRITERIO DE TIENDA (en duda → City Market):
- COSTCO: pollo, salmón, camarón congelado, atún en agua, res molida, huevo, leche, yogur griego, mantequilla, quesos comunes, jitomate, cebolla, ajo, limón, aguacate, espinaca, zanahoria, pimiento, plátano, fresas, arroz, pasta, avena, aceites, vinagre balsámico, soya, mostaza Dijon, leguminosas en lata, leche de coco, caldo, almendras, nueces, proteína whey, especias comunes.
- CITY MARKET: carnes y pescados especiales, quesos finos (burrata, cabra, ricotta), hierbas frescas, miso, mirin, vinagre de arroz, pasta de curry, aceite de ajonjolí, hongos frescos, chiles secos especiales, ingredientes de especialidad."""


class ShoppingListSkill(BaseSkill):

    # Sonnet 5 ($2/$10 vs Opus $5/$25): long, mostly-formatting output where the
    # quantities come from code-computed totals and the next audit runs on Opus.
    MODEL = "claude-sonnet-5"

    SYSTEM_PROMPT = """Generas la lista de compras semanal: una sola tabla Markdown, A→Z por ingrediente, ajustada a lo que se necesita.

COLUMNAS: | Ingrediente | Tipo | Necesario | Comprar | Uso | Tienda |
- Una fila por ingrediente con todos sus usos (menú, recetas, meal prep). Nada faltante, nada inventado.
- Tipo: "Perecedero" o "Despensa".
- Necesario: si está en TOTALES SEMANALES CALCULADOS, exactamente ATM+IOB (+ porción IOB por comida mar/mié/vie con 3er comensal); si no, suma los usos reales (cantidad seca del meal prep cuando aplique). Sin márgenes.
- La tabla solo suma gramos: agrega aparte los usos en piezas/tazas/cdas de las recetas (ej. "1190g + 7 pz").
- Comprar: Despensa → presentación comercial; Perecedero → unidad mínima de venta, excedente ≤15 % salvo que la unidad lo obligue (entonces va en "Posibles sobras").
- Uso: receta(s) corta(s) + días (Lun+Jue).
- Tienda: "Costco" o "City Market".
- 2 personas en todos los tiempos; 3 en la comida mar/mié/vie.

Al final, solo si aplica:
## 📋 Posibles sobras esta semana
- **[Ingrediente]**: sobran ~[cantidad] — sugerencia de 1 línea

""" + STORE_CRITERIA

    def generate(self, menu_path: str, recipes_path: str = None,
                 meal_prep_path: str = None, week_date: date = None, week_notes: str = "") -> Path:
        if week_date is None:
            week_date = date.today()

        sections = [Path(menu_path).read_text(encoding="utf-8")]

        totals_section = ""
        if recipes_path and Path(recipes_path).exists():
            recipes_content = Path(recipes_path).read_text(encoding="utf-8")
            sections.append("RECETAS:\n" + recipes_content)
            table = self._ingredient_totals_table(recipes_content)
            if table:
                totals_section = (
                    "\n\n---\n\nTOTALES SEMANALES CALCULADOS (crudo, suma exacta por código a partir "
                    "de las recetas — autoritativa para Necesario, "
                    "no la recalcules):\n" + table
                )
        if meal_prep_path and Path(meal_prep_path).exists():
            sections.append(
                "PLAN DE MEAL PREP (contiene ingredientes de salsas y preparaciones componente):\n"
                + Path(meal_prep_path).read_text(encoding="utf-8")
            )

        if week_notes:
            sections.append(
                "NOTA DE LA SEMANA DEL COCINERO (inventario en casa / sobrantes):\n" + week_notes + "\n\n"
                "Lo que la nota dice que YA HAY EN CASA se descuenta de \"Comprar\": \"Necesario\" sigue siendo el total de la "
                "semana, y \"Comprar\" = Necesario − lo que hay (0 si alcanza; en ese caso Comprar = \"0 — en casa\"). "
                "Lo que la nota dice que FALTA se compra."
            )

        user_message = (
            "Genera la lista de compras completa para esta semana.\n\n"
            + "\n\n---\n\n".join(sections)
            + totals_section
        )

        content = self._call_claude(self.SYSTEM_PROMPT, user_message, max_tokens=16000)

        header = (
            f"# 🛒 Lista de Compras\n"
            f"## Semana del {week_date.strftime('%d de %B de %Y')}\n\n"
        )
        filename = f"compras_{week_date.strftime('%Y-%m-%d')}.md"
        return self._save_output(header + content, "outputs/shopping", filename)
