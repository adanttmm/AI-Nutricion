"""Live web search for NEW recipes in the reference style (config/estilo_referencia.yaml)
— easy, quick, tasty, with CDMX seasonal ingredients. Model knowledge alone kept
producing the same convoluted dishes, so each week we search real recipe pages.

One call per week (Sonnet 5 + server-side web search), cached in
data/recetas_web/semana_YYYY-MM-DD.json so reruns / --desde never pay twice.
URLs are kept only if they actually came back from the search (no invented links).
The menu bases 3–5 dishes on these and tags them `(ref: web-N)`; the recipe
finder gets the full entry for just those ids and cites the source page.
"""
import json
import re
from datetime import date
from pathlib import Path

from .base_skill import BaseSkill
from . import recipe_style
from .token_tracker import BudgetExceeded

CACHE_DIR = Path("data/recetas_web")
WEB_TAG_RE = re.compile(r"\(ref:\s*(web-\d+)\)")
_MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
           "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


class RecipeScoutSkill(BaseSkill):

    MODEL = "claude-sonnet-5"
    MAX_SEARCHES = 15

    SYSTEM_PROMPT = """Buscas en la web recetas REALES y NUEVAS para el menú semanal de una casa en CDMX.

- Estilo del bloque "ESTILO DE REFERENCIA": caseras, antojables, pocos pasos.
- Máx. ~30 min activos y ~8 ingredientes; de temporada en CDMX para el mes; fáciles de conseguir.
- Adaptables a pérdida de grasa con proteína alta.
- Distintas de "PLATILLOS RECIENTES" y de los ejemplos del libro.
- Páginas con ingredientes y pasos completos (español o inglés).
- 6–10 búsquedas bastan. No inventes recetas ni URLs: cada URL debe venir de tus resultados.
- Termina SIEMPRE con el JSON; si llegas al límite de búsquedas, usa lo que ya encontraste.

Responde SOLO un arreglo JSON:
[{"nombre": "...", "url": "https://...", "tiempo_comida": "desayuno|colacion|comida|cena", "cocina": "...", "minutos": 25, "ingredientes": ["..."], "idea": "técnica + sabor en 1 línea", "ajuste_fit": "cómo adaptarla a los macros en 1 línea"}]"""

    def find(self, week_start: date, forecast_block: str = "", recent_dishes: str = "",
             count: int = 8) -> list[dict]:
        style = recipe_style.prompt_block()
        system = f"{self.SYSTEM_PROMPT}\n\n{style}" if style else self.SYSTEM_PROMPT
        parts = [
            f"Semana del {week_start.isoformat()} — mes: {_MONTHS[week_start.month - 1]}.",
            f"Encuentra {count} recetas: ~3 para comida, ~2 para cena, ~2 para desayuno, ~1 para colación.",
        ]
        if forecast_block:
            parts.append(forecast_block)
        if recent_dishes:
            parts.append(f"PLATILLOS RECIENTES (no repetir):\n{recent_dishes}")
        raw = self._call_claude(
            system, "\n\n".join(parts), max_tokens=8000,
            tools=[self._web_search_tool(max_uses=self.MAX_SEARCHES)],
        )
        blocks = getattr(self, "last_response_content", [])
        found_urls = _urls_in(blocks)
        self.last_debug = {
            "raw": raw, "found_urls": sorted(found_urls),
            "blocks": [b.model_dump() if hasattr(b, "model_dump") else str(b) for b in blocks],
        }
        recipes = []
        for r in _parse_json_array(raw):
            url = (r.get("url") or "").strip()
            if not r.get("nombre") or _norm_url(url) not in found_urls:
                continue  # drop anything whose link didn't come from the search
            recipes.append(r)
        for i, r in enumerate(recipes, 1):
            r["id"] = f"web-{i}"
        return recipes


def get_or_find(week_start: date, forecast_block: str = "", recent_dishes: str = "",
                log=print) -> list[dict]:
    """Cached weekly search. Fails soft: any error → [] and the menu goes on
    with the style examples only."""
    cached = load_week(week_start)
    if cached is not None:
        log(f"  🔎 Recetas web: {len(cached)} en caché ({_cache_path(week_start).name})")
        return cached
    try:
        scout = RecipeScoutSkill()
        recipes = scout.find(week_start, forecast_block, recent_dishes)
    except BudgetExceeded:
        raise
    except Exception as e:  # noqa: BLE001 — never block the week on a search
        log(f"  ⚠️  Búsqueda web de recetas falló ({e.__class__.__name__}: {e}) — se sigue sin ellas")
        return []
    if recipes:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _cache_path(week_start).write_text(json.dumps(recipes, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"  🔎 Recetas web nuevas: {len(recipes)} — " + " · ".join(r["nombre"] for r in recipes))
    else:
        log("  ⚠️  La búsqueda web no devolvió recetas con URL verificable — se sigue sin ellas")
        _dump_debug(week_start, scout)
    return recipes


def _dump_debug(week_start: date, scout) -> None:
    debug = getattr(scout, "last_debug", None)
    if debug:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path = CACHE_DIR / f"debug_{week_start.isoformat()}.json"
        path.write_text(json.dumps(debug, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(f"     (respuesta guardada para diagnóstico en {path})")


def load_week(week_start: date) -> list[dict] | None:
    path = _cache_path(week_start)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def menu_block(recipes: list[dict]) -> str:
    if not recipes:
        return ""
    lines = ["RECETAS NUEVAS ENCONTRADAS EN LA WEB ESTA SEMANA:"]
    for r in recipes:
        lines.append(
            f"- (ref: {r['id']}) {r['nombre']} — {r.get('tiempo_comida', '')} · {r.get('cocina', '')} · "
            f"{r.get('minutos', '?')} min · {r.get('idea', '')} · fit: {r.get('ajuste_fit', '')} · "
            f"ingredientes: {', '.join(r.get('ingredientes', [])[:10])}"
        )
    return "\n".join(lines)


def recipe_block(menu_text: str, week_start: date) -> str:
    """Full entries for just the web recipes the menu actually used."""
    used = list(dict.fromkeys(WEB_TAG_RE.findall(menu_text)))
    recipes = {r["id"]: r for r in (load_week(week_start) or [])}
    picked = [recipes[i] for i in used if i in recipes]
    if not picked:
        return ""
    lines = ["RECETAS WEB USADAS EN ESTE MENÚ (platillos marcados con (ref: web-N)): úsalas como base, "
             "adáptalas a las porciones/macros del menú y agrega debajo del título "
             "'📌 Basado en: [nombre](url)'."]
    for r in picked:
        lines.append(
            f"(ref: {r['id']}) {r['nombre']} — {r['url']}\n"
            f"  idea: {r.get('idea', '')} · fit: {r.get('ajuste_fit', '')}\n"
            f"  ingredientes: {', '.join(r.get('ingredientes', []))}"
        )
    return "\n".join(lines)


def _cache_path(week_start: date) -> Path:
    return CACHE_DIR / f"semana_{week_start.isoformat()}.json"


def _norm_url(url: str) -> str:
    return url.split("#")[0].rstrip("/").lower()


def _urls_in(blocks) -> set:
    """Every URL anywhere in the response blocks (search results, citations)."""
    urls: set = set()

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "url" and isinstance(v, str):
                    urls.add(_norm_url(v))
                else:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    for b in blocks:
        walk(b.model_dump() if hasattr(b, "model_dump") else b)
    return urls


def _parse_json_array(raw: str) -> list[dict]:
    m = re.search(r"\[.*\]", raw, re.DOTALL)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    return [d for d in data if isinstance(d, dict)]
