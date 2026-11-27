"""Reference cooking style (config/estilo_referencia.yaml, summarized from
docs/dishingitout.pdf) rendered as a compact prompt block. Goes in the system
prompt of menu_generator and recipe_finder, so it's cached across calls."""
from functools import lru_cache
from pathlib import Path

import yaml

STYLE_PATH = Path("config/estilo_referencia.yaml")


@lru_cache(maxsize=1)
def prompt_block() -> str:
    """"" if the catalog is missing or unreadable — callers just skip it."""
    try:
        data = yaml.safe_load(STYLE_PATH.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return ""
    dishes = data.get("platillos") or []
    if not dishes:
        return ""
    lines = [f"ESTILO DE REFERENCIA — {data.get('fuente', 'recetario de referencia')}:"]
    lines += [f"- {p}" for p in data.get("principios") or []]
    lines.append("Platillos ejemplo (idea → cómo hacerlo fit):")
    lines += [
        f"- {d['nombre']} ({d.get('cocina', '')}): {d.get('idea', '')} → {d.get('ajuste_fit', '')}"
        for d in dishes
    ]
    sauces = data.get("salsas") or []
    if sauces:
        lines.append("Salsas: " + " · ".join(f"{s['nombre']} ({s.get('ajuste_fit', '')})" for s in sauces))
    return "\n".join(lines)
