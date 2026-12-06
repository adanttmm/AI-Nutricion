from .base_skill import BaseSkill
from . import recipe_refs, recipe_scout, recipe_style
from pathlib import Path
from datetime import date
import re
import time
import unicodedata
from urllib.parse import quote_plus


class RecipeFinderSkill(BaseSkill):

    # Sonnet 5 ($2/$10 vs Opus $5/$25): long output that expands dishes and
    # portions the Opus-validated menu already fixed.
    MODEL = "claude-sonnet-5"

    SYSTEM_PROMPT = """Escribes tarjetas de receta FÁCILES, RÁPIDAS y SABROSAS para cocina casera en CDMX.

- Máx. 30 min activos y 8 ingredientes (sin sal, pimienta, aceite, agua); técnicas básicas (sartén, horno, olla de presión, licuadora, vaporera, sous vide).
- Platillo 🌊: indica temperatura y tiempo de sous vide.
- Sabor con básicos: dorar, ajo/cebolla, cítricos, chiles, hierbas, especias, salsas caseras.
- Frutas y verduras de "PRODUCTOS DE TEMPORADA" (guarniciones, salsas, toppings); ingredientes de Costco, City Market o mercado. Excluir Tajín y coco seco.
- Porciones y gramajes EXACTOS del menú (los macros ya están calculados).
- Estilo del bloque "ESTILO DE REFERENCIA": si el platillo se parece a un ejemplo, úsalo como base.
- Platillo con 📌 (ref: …): usa la referencia recibida como plantilla y adáptala al menú.
- Mismo nombre para cada ingrediente en todas las tarjetas; sin condimentos "al gusto" en la tabla.

FORMATO de cada tarjeta, sin otras secciones:
### N. [Nombre exacto del platillo]
**Tiempo:** prep XX min · cocción XX min
📌 Basado en: [nombre](URL)   ← solo si el platillo tiene 📌
| Porción | 🧔 ATM | 👤 IOB |
|---|---|---|
| [componente que se sirve: proteína, guarnición, salsa, tortilla…] | [peso cocido o piezas] | [peso cocido o piezas] |
(una fila por componente del plato, con cantidades exactas para servir — nunca un total del platillo ni "+ extras")

| Ingrediente | 🧔 ATM | 👤 IOB |
|---|---|---|
| [ingrediente] | [cantidad CRUDA] | [cantidad CRUDA] |

**Preparación**
1. Pasos cortos con cantidades. Paso del prep de fin de semana → anteponer *🏪 Prep fin de semana — hecho el domingo, guardar refrigerado.*

**Tip:** una línea."""

    _DAY_RE = re.compile(
        r'^#{1,2} [^a-zA-Z\n]{0,10}((?:LUNES|MARTES|MI[ÉE]RCOLES|JUEVES|VIERNES|S[ÁA]BADO|DOMINGO)[^*\n]*)',
        re.MULTILINE | re.IGNORECASE,
    )

    def generate_for_menu(
        self, menu_path: str, week_date: date = None, week_notes: str = "", on_progress=None,
    ) -> Path:
        """Writes each UNIQUE dish once (one API call) and copies its card into
        every day it appears. The output keeps the per-day layout that the site,
        shopping list and meal prep parse (they sum ingredients across days)."""
        if week_date is None:
            week_date = date.today()

        menu_content = Path(menu_path).read_text(encoding="utf-8")
        days = self._parse_menu(menu_content)
        dishes: dict = {}  # name -> menu block of its first occurrence
        for _, slots in days:
            for _, name, block in slots:
                dishes.setdefault(name, block)
        if not dishes:
            raise ValueError(f"No se encontraron platillos en {menu_path}")
        names = list(dishes)

        refs = recipe_refs.recipe_context(menu_content)
        m = re.search(r'menu_(\d{4}-\d{2}-\d{2})', Path(menu_path).name)
        web = recipe_scout.recipe_block(menu_content, date.fromisoformat(m.group(1))) if m else ""
        system = "\n\n".join(b for b in (self.SYSTEM_PROMPT, recipe_style.prompt_block(), refs, web) if b)
        listing = "\n\n".join(f"## {i}. {n}\n{dishes[n]}" for i, n in enumerate(names, 1))
        notes_block = f"\n\nINDICACIONES DEL COCINERO ESTA SEMANA (mandan; usa lo que ya hay):\n{week_notes}" if week_notes else ""
        season = recipe_scout.season_block(recipe_scout.get_or_find_season(date.fromisoformat(m.group(1)))) if m else ""
        if season:
            notes_block += f"\n\n{season}"
        user_message = (
            f"Escribe una tarjeta por platillo, en este orden, numerada igual ({len(names)} en total). "
            "Debajo de cada uno va su bloque del menú con porciones por persona."
            f"{notes_block}\n\n{listing}\n\n"
            "Al final, solo si alguna base del domingo se comparte entre platillos, agrega "
            "'## Preparaciones Base Compartidas' (breve)."
        )

        if on_progress:
            on_progress(1, 1)
        t0 = time.monotonic()
        raw = self._call_claude(system, user_message, max_tokens=12000)
        if on_progress:
            on_progress(1, 1, time.monotonic() - t0)

        cards, shared = self._split_cards(raw, len(names))
        missing = [names[i - 1] for i in range(1, len(names) + 1) if i not in cards]
        if missing:
            print(f"  ⚠️  Sin tarjeta para: {', '.join(missing)}")

        # Web-sourced dishes get their source link from code (verified URL), never from the model.
        week = date.fromisoformat(m.group(1)) if m else None
        for i, n in enumerate(names, 1):
            line = recipe_scout.source_line(dishes[n], week) if week else ""
            if line and i in cards:
                body = "\n".join(l for l in cards[i].split("\n") if not l.startswith("📌 Basado en"))
                head, sep, rest = body.partition("\n")
                cards[i] = f"{head}\n{line}{sep}{rest}" if head.startswith("**Tiempo") else f"{line}\n{body}"

        out = []
        for day_title, slots in days:
            out.append(f"# 🗓️ {day_title}\n")
            for meal_hdr, name, _ in slots:
                body = cards.get(names.index(name) + 1, "*(tarjeta no generada)*")
                out.append(f"### {meal_hdr} — {name}\n{body}\n\n{self._video_links(name)}\n\n---\n")
        if shared:
            out.append(shared)

        header = (
            f"# 📖 Recetario Semanal\n"
            f"## Semana del {week_date.strftime('%d de %B de %Y')}\n\n"
            f"> **Para:** 2 personas (3 en comidas con 3er comensal — porción IOB)\n\n---\n\n"
        )
        filename = f"recetas_{week_date.strftime('%Y-%m-%d')}.md"
        return self._save_output(header + "\n".join(out), "outputs/recipes", filename)

    @classmethod
    def _parse_menu(cls, menu: str) -> list:
        """[(day_title, [(meal_header, dish_name, menu_block), ...]), ...] in menu
        order. Skips the cheat meal (🎉) and anything without a bold dish name."""
        days = []
        matches = list(cls._DAY_RE.finditer(menu))
        for k, m in enumerate(matches):
            end = matches[k + 1].start() if k + 1 < len(matches) else len(menu)
            day_md = menu[m.end():end]
            day_title = re.split(r'\s[·(]', m.group(1))[0].strip().upper()
            slots = []
            for sec in re.split(r'^(?=### )', day_md, flags=re.MULTILINE):
                if not sec.startswith('### '):
                    continue
                hdr, _, block = sec.partition('\n')
                if '🎉' in hdr or 'trampa' in hdr.lower():
                    continue
                dm = re.search(r'^\*\*([^*\n]+)\*\*', block, re.MULTILINE)
                if not dm:
                    continue
                # Meal label (+ annotation) without the prep/flag emojis; "—" is
                # reserved as the meal/dish separator the site splits on.
                meal = re.sub(r'[🏪🌊🍝\U0001F1E6-\U0001F1FF]', '', hdr[4:])
                meal = re.sub(r'\s+', ' ', meal).strip().replace('—', '-')
                block = block.split('\n---')[0].strip()
                slots.append((meal, dm.group(1).strip(), block))
            if slots:
                days.append((day_title, slots))
        return days

    @staticmethod
    def _split_cards(raw: str, n: int) -> tuple[dict, str]:
        """{number: card body without its '### N. name' header}, plus the optional
        shared-prep section."""
        shared = ""
        sm = re.search(r'^## Preparaciones Base Compartidas.*', raw, re.MULTILINE | re.DOTALL)
        if sm:
            shared, raw = sm.group(0).strip(), raw[:sm.start()]
        cards = {}
        parts = re.split(r'^### (\d+)\.[^\n]*\n', raw, flags=re.MULTILINE)
        for i in range(1, len(parts) - 1, 2):
            num = int(parts[i])
            if 1 <= num <= n:
                cards[num] = parts[i + 1].strip().rstrip('-').strip()
        return cards, shared

    @staticmethod
    def _video_links(name: str) -> str:
        ascii_name = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode()
        q = lambda t: quote_plus(t)
        return (
            f"🎥 [YouTube ES](https://www.youtube.com/results?search_query={q('receta ' + ascii_name)}) · "
            f"[YouTube EN](https://www.youtube.com/results?search_query={q(ascii_name + ' recipe')}) · "
            f"[Google](https://www.google.com/search?q={q('receta facil ' + ascii_name)})"
        )

    def find_single(self, dish_name: str) -> str:
        user_message = f"Escribe la tarjeta (número 1) para: **{dish_name}**"
        catalog = recipe_refs.catalog_compact()
        if catalog:
            user_message += (
                "\n\nCATÁLOGO DE RECETAS DE REFERENCIA DEL COCINERO:\n"
                f"{catalog}\n\n"
                "Si alguna referencia es el mismo platillo o uno muy afín (misma proteína y técnica, "
                "o mismo perfil de sabor), úsala como plantilla, adáptala a las reglas de arriba y "
                "agrega la línea '📌 Basado en: [nombre](URL)' con la URL de esa referencia. "
                "Si ninguna es afín, créala desde cero sin esa línea."
            )
        system = "\n\n".join(b for b in (self.SYSTEM_PROMPT, recipe_style.prompt_block()) if b)
        raw = self._call_claude(system, user_message, max_tokens=2000)
        return f"{raw.strip()}\n\n{self._video_links(dish_name)}"
