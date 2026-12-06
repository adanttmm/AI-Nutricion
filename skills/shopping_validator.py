from .shopping_list import STORE_CRITERIA
from .base_skill import BaseSkill, ValidationResult
from pathlib import Path
import os
import re


class ShoppingValidatorSkill(BaseSkill):

    SYSTEM_PROMPT = """Auditas una lista de compras contra menú, recetas y meal prep. La tabla TOTALES SEMANALES CALCULADOS es autoritativa (no la recalcules).
- La tabla solo suma GRAMOS. Usos de las recetas en piezas, tazas o cucharadas (ej. "Naranja (jugo) 1 pz") no están en ella: súmalos aparte y nunca los quites de la lista.

CRÍTICO (→ RECHAZADO):
- Ingrediente usado que falta en la lista.
- Ingrediente inventado (no se usa) — elimínalo.
- "Necesario" fuera de ±10 % de ATM+IOB de la tabla (+ porción IOB por comida mar/mié/vie con 3er comensal).
ADVERTENCIA (no rechaza, corrígela en la tabla):
- Perecedero con "Comprar" >15 % sobre "Necesario" sin nota en "Posibles sobras".
- Tienda: bloque "COSTCO — VERIFICADO POR SCRIPT" positivo → ✅ Costco (si la presentación es >~5× lo necesario y es perecedero → City Market); negativo no es concluyente. Sin verificación: ✅ (criterio) si encaja en el criterio, si no ❔ Confirmar en tienda. Perecedero en cantidad chica → City Market. "Amazon-MercadoLibre" (🌐 Online) solo para nicho.

FORMATO EXACTO:
VEREDICTO: APROBADO | VEREDICTO: RECHAZADO

FEEDBACK_GENERADOR:
ninguno | un punto por problema (ej.: - "Pechuga de pollo" Necesario 1200g vs. 1450g en la tabla — corregir a 1450g)

REPORTE_HUMANO:
## 🛒 Tabla Corregida
Lista FINAL con todas las correcciones aplicadas + columna "Estado"; conserva "📋 Posibles sobras" si existía:
| Ingrediente | Tipo | Necesario | Comprar | Uso | Tienda | Estado |
## ✅ Correcto
## ⚠️ Advertencias
## ❌ Problemas Críticos   (cita ambos números; "ninguno" si no hay)
## 📝 Veredicto
Una línea con el motivo principal.

""" + STORE_CRITERIA + """
AMAZON/MERCADO LIBRE: especialidades de nicho importadas (galanga, pandan, pimienta szechuan, asafétida, ají amarillo, gochujang, miso importado, vinagres especiales)."""

    def validate(self, shopping_path: str, menu_path: str = None,
                  recipes_path: str = None, prep_path: str = None, week_notes: str = "") -> ValidationResult:
        shopping_content = Path(shopping_path).read_text(encoding="utf-8")

        sections = [f"LISTA DE COMPRAS A AUDITAR:\n{shopping_content}"]

        if menu_path and Path(menu_path).exists():
            sections.append(f"MENÚ DE LA SEMANA:\n{Path(menu_path).read_text(encoding='utf-8')}")

        totals_section = ""
        if recipes_path and Path(recipes_path).exists():
            recipes_content = Path(recipes_path).read_text(encoding="utf-8")
            sections.append(f"RECETAS (ingredientes y cantidades de referencia):\n{recipes_content}")
            totals_section = self._build_totals_reference(recipes_content)

        if prep_path and Path(prep_path).exists():
            sections.append(
                f"PLAN DE MEAL PREP (puede añadir ingredientes de salsas/preparaciones no listados en el menú):\n"
                f"{Path(prep_path).read_text(encoding='utf-8')}"
            )

        if week_notes:
            sections.append(
                "NOTA DE LA SEMANA DEL COCINERO (inventario en casa / sobrantes):\n" + week_notes + "\n"
                "Lo que ya hay en casa se descuenta de \"Comprar\" (no de \"Necesario\") — un Comprar menor que "
                "Necesario por esa razón es CORRECTO. Si la lista compra algo que la nota dice que ya hay en "
                "cantidad suficiente, corrígelo en la tabla (Comprar = \"0 — en casa\")."
            )

        costco_section = self._build_costco_verification(shopping_content)
        if costco_section:
            sections.append(costco_section)

        user_message = (
            "Audita la siguiente lista de compras contra el menú, las recetas y el meal prep de la semana.\n\n"
            + "\n\n---\n\n".join(sections)
            + (f"\n\n---\n\n{totals_section}" if totals_section else "")
            + "\n\n---\n\nGenera el reporte completo siguiendo el formato indicado."
        )

        raw = self._call_claude(self.SYSTEM_PROMPT, user_message, max_tokens=16000)
        return self._parse_verdict_result(raw)

    _ROW_RE = re.compile(
        r"^\|\s*(?P<ingrediente>[^|]+?)\s*\|\s*(?P<tipo>[^|]+?)\s*\|"
        r"\s*[^|]*\|\s*[^|]*\|\s*[^|]*\|\s*(?P<tienda>[^|]+?)\s*\|"
    )

    @classmethod
    def _parse_costco_despensa_rows(cls, shopping_content: str) -> list[str]:
        """Extract ingredient names claimed as Despensa + Costco in the
        shopping-list table — the only rows the Costco scraper is reliable
        for (see costco_scraper.py: it can't see fresh warehouse perishables,
        only items with their own online SKU)."""
        names = []
        for line in shopping_content.splitlines():
            m = cls._ROW_RE.match(line.strip())
            if not m:
                continue
            tipo = m.group("tipo").strip().lower()
            tienda = m.group("tienda").strip().lower()
            ingrediente = m.group("ingrediente").strip()
            if tipo == "despensa" and tienda == "costco" and ingrediente.lower() != "ingrediente":
                names.append(ingrediente)
        return names

    @classmethod
    def _build_costco_verification(cls, shopping_content: str) -> str:
        """Pre-verify Despensa/Costco rows against costco.com.mx via a free,
        local headless-browser search (costco_scraper.py, cached). Fails soft:
        if Chromium/Selenium isn't available or the lookup errors out, this
        returns "" and those rows fall back to the store criterion — never
        blocks the audit.

        SKIP_COSTCO_SCRAPER=1 forces that same fallback path — an escape
        hatch to isolate the scraper as a variable when debugging."""
        if os.environ.get("SKIP_COSTCO_SCRAPER"):
            return ""
        names = cls._parse_costco_despensa_rows(shopping_content)
        if not names:
            return ""

        try:
            from . import costco_scraper
            results = costco_scraper.lookup_many(names)
        except Exception:
            return ""

        lines = [
            "COSTCO — VERIFICADO POR SCRIPT (búsqueda real en costco.com.mx, no adivinado). "
            "IMPORTANTE — confianza asimétrica: un resultado POSITIVO es evidencia fuerte y es "
            "autoritativo para esa fila (márcala ✅ Costco). Un resultado "
            "NEGATIVO NO significa 'Costco no lo vende' — el catálogo en línea de Costco no "
            "representa bien su surtido completo. Para una fila NEGATIVA sigue el criterio del punto 5. "
            "Los títulos de los positivos muestran la presentación real a la venta:"
        ]
        for name, r in results.items():
            if r.get("found") is None:
                lines.append(f"- {name}: no se pudo verificar ({r.get('error', 'error desconocido')}) — trátalo como no verificado, sigue las reglas normales.")
            elif r.get("found"):
                sample = "; ".join(r.get("top_matches", [])[:3])
                lines.append(f"- {name}: POSITIVO, sí aparece en costco.com.mx ({sample})" if sample else f"- {name}: POSITIVO, sí aparece en costco.com.mx")
            else:
                lines.append(f"- {name}: negativo en la búsqueda del sitio — no concluyente, sigue el criterio del punto 5.")
        return "\n".join(lines)

    @classmethod
    def _build_totals_reference(cls, recipes_content: str) -> str:
        """Format the shared code-computed ingredient totals as an authoritative
        reference block for the audit prompt (see BaseSkill._ingredient_totals_table)."""
        table = cls._ingredient_totals_table(recipes_content)
        if not table:
            return ""
        return (
            "TOTALES SEMANALES CALCULADOS (crudo, suma exacta por código a partir de "
            "las recetas — referencia autoritativa para el punto 3, no la recalcules):\n"
            f"{table}"
        )
