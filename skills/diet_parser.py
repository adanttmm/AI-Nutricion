import re
import base64
import yaml
from pathlib import Path
from datetime import date

from .base_skill import BaseSkill


class DietParserSkill(BaseSkill):

    PARSER_SYSTEM_PROMPT = """Extraes un plan alimentario escaneado (imágenes) a YAML.

- Extrae alimentos y cantidades por tiempo de comida y calcula kcal + macros.
- Sin gramaje exacto → porción estándar mexicana en gramos.
- Suplementos (vitaminas, L-carnitina) no cuentan en las kcal.
- Claves: DESAYUNO→desayuno · ALMUERZO/COLACIÓN AM→colacion_am · COMIDA→comida · MERIENDA/COLACIÓN PM→colacion_pm · CENA→cena.

Referencia por porción (kcal P C G):
proteína polvo 30g 120/24/3/1.5 · pechuga pollo/pavo cocida 100g 165/31/0/3.6 · res magra cocida 100g 215/26/0/12 · salmón cocido 100g 208/20/0/13 · huevo 50g 77/6/0.6/5.3 · avena 10g 38/1.7/6.6/0.7 · arroz cocido 200g 260/5.4/56/0.6 · tortilla maíz 30g 65/1.5/13/0.8 · pan integral 30g 80/3/14/1.2 · chapata 80g 210/7/40/2.5 · pasta cocida 150g 220/8/43/1.3 · fresas 150g 50/1/12/0.5 · manzana 180g 95/0.5/25/0.3 · aguacate 45g 72/0.9/3.9/6.5 · nueces 20g 130/3/2.7/13 · crema cacahuate 16g 96/4/3.4/8 · miel agave 7g 21/0/5.8/0 · jícama 130g 50/1/12/0.1 · espárragos 134g 27/3/5/0.2 · espinaca 30g 7/0.9/1.1/0.1 · gelatina light 240ml 10/1/1/0

Responde SOLO YAML válido, sin fences:
document_type: "diet_plan"
person: "[iniciales]"
document_date: "[YYYY-MM-DD o null]"
plan_number: "[número o null]"
daily_targets: {calories: float, protein_g: float, carbs_g: float, fat_g: float}
meal_structure:
  desayuno:            # igual para colacion_am, comida, colacion_pm, cena (omitir las que no existan)
    calories: float
    protein_g: float
    carbs_g: float
    fat_g: float
    foods:
      - {name: "...", quantity: "[como en el documento]", quantity_g: float, calories: float, protein_g: float, carbs_g: float, fat_g: float}
supplements:
  - {name: "...", dose: "...", timing: "..."}
special_instructions:
  - "..."
"""

    COMBINER_SYSTEM_PROMPT = """Combinas los planes de dos personas que comen los MISMOS platillos con porciones distintas.

- Conserva las metas de cada persona exactamente — no promediar.
- Si una persona no tiene foods: reparte sus metas en los mismos tiempos de comida que la otra, foods: [].
- household.shopping_daily_totals = suma de ambas personas.

Responde SOLO YAML:
document_type: combined_diet_plan
persons:
  [INICIALES]:
    goal: string
    derived_from_body_composition: bool
    daily_targets: {calories: float, protein_g: float, carbs_g: float, fat_g: float}
    meal_structure:
      desayuno:        # igual para colacion_am, comida, colacion_pm, cena (omitir las que no existan)
        {calories: float, protein_g: float, carbs_g: float, fat_g: float, foods: [{name: string, quantity: string, quantity_g: float}]}
    supplements: []
    special_instructions: []
  [INICIALES_2]: [misma estructura]
household:
  shopping_daily_totals: {calories: float, protein_g: float, carbs_g: float, fat_g: float}
"""

    def _render_pdf_to_images(self, pdf_path: Path) -> list:
        import fitz
        doc = fitz.open(str(pdf_path))
        images = []
        for page in doc:
            pix = page.get_pixmap(matrix=fitz.Matrix(2, 2))
            img_b64 = base64.standard_b64encode(pix.tobytes("png")).decode()
            images.append({
                "type": "image",
                "source": {"type": "base64", "media_type": "image/png", "data": img_b64},
            })
        doc.close()
        return images

    @staticmethod
    def _clean_yaml_response(text: str) -> str:
        text = text.strip()
        # Strip markdown code fences
        text = re.sub(r"^```[a-z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text)
        text = text.strip()
        # If Claude added explanatory prose before the YAML, strip it.
        # YAML root keys always start at column 0 with a known key name.
        yaml_start = re.search(
            r'^(document_type|person|persons|meal_structure|daily_targets)\s*:',
            text, re.MULTILINE,
        )
        if yaml_start and yaml_start.start() > 0:
            text = text[yaml_start.start():]
        return text.strip()

    def _apply_profile_overrides(self, yaml_path: Path) -> None:
        """Apply target_overrides from user_profile.yaml to a parsed plan, in-place."""
        profile_path = Path("config/user_profile.yaml")
        if not profile_path.exists():
            return
        with open(profile_path, encoding="utf-8") as f:
            profile = yaml.safe_load(f) or {}
        persons_cfg = profile.get("persons", {})
        if not persons_cfg:
            return

        with open(yaml_path, encoding="utf-8") as f:
            plan = yaml.safe_load(f) or {}

        meal_pct = {"desayuno": 0.20, "colacion_am": 0.10, "comida": 0.30,
                    "colacion_pm": 0.10, "cena": 0.25}
        changed = False

        def _override_person(person_data: dict, overrides: dict):
            person_data["goal"] = overrides.get("goal", person_data.get("goal", ""))
            t = person_data.setdefault("daily_targets", {})
            for key in ("calories", "protein_g", "carbs_g", "fat_g"):
                if key in overrides:
                    t[key] = overrides[key]
            meals = person_data.get("meal_structure", {})
            for key in ("calories", "protein_g", "carbs_g", "fat_g"):
                # Keep the plan's own split across meals (e.g. a carb-only merienda);
                # the fixed meal_pct fallback is only for plans without per-meal numbers.
                plan_total = sum((m.get(key) or 0) for m in meals.values())
                for meal_name, meal_info in meals.items():
                    share = ((meal_info.get(key) or 0) / plan_total if plan_total
                             else meal_pct.get(meal_name, 0.20))
                    meal_info[key] = round(t[key] * share, 1)

        if plan.get("document_type") == "combined_diet_plan":
            for person_key, person_data in plan.get("persons", {}).items():
                cfg = persons_cfg.get(person_key, {})
                ov = cfg.get("target_overrides")
                if ov:
                    _override_person(person_data, ov)
                    changed = True
            if changed:
                totals = {"calories": 0.0, "protein_g": 0.0, "carbs_g": 0.0, "fat_g": 0.0}
                for person_data in plan["persons"].values():
                    for k in totals:
                        totals[k] += person_data["daily_targets"].get(k, 0)
                plan.setdefault("household", {})["shopping_daily_totals"] = {
                    k: round(v, 1) for k, v in totals.items()
                }
        else:
            person_key = (plan.get("person") or "").split()[0].upper()
            if not person_key:
                for k in persons_cfg:
                    if k in str(yaml_path).upper():
                        person_key = k
                        break
            cfg = persons_cfg.get(person_key, {})
            ov = cfg.get("target_overrides")
            if ov:
                _override_person(plan, ov)
                changed = True

        if changed:
            yaml_path.write_text(
                yaml.dump(plan, allow_unicode=True, default_flow_style=False, indent=2),
                encoding="utf-8",
            )

    def _safe_load_with_retry(self, yaml_text: str, source_name: str) -> tuple:
        """Return (parsed_dict, final_yaml_text). Retries once via text call if YAML is invalid."""
        try:
            parsed = yaml.safe_load(yaml_text)
            if isinstance(parsed, dict):
                return parsed, yaml_text
            raise ValueError("not a dict")
        except (yaml.YAMLError, ValueError) as first_err:
            fix_text = self._call_claude(
                system="Eres un experto en YAML. Corriges texto que debería ser YAML puro "
                       "pero contiene errores de sintaxis o texto adicional.",
                user_message=(
                    f"El siguiente texto debería ser YAML puro pero contiene texto adicional "
                    f"o errores de sintaxis: {first_err}\n\n"
                    f"Texto a corregir:\n{yaml_text}\n\n"
                    "Extrae y devuelve ÚNICAMENTE el bloque YAML válido con los datos nutricionales. "
                    "Sin explicaciones, sin markdown fences, sin texto adicional."
                ),
                max_tokens=4096,
            )
            fixed = self._clean_yaml_response(fix_text)
            parsed = yaml.safe_load(fixed)
            if not isinstance(parsed, dict):
                raise ValueError(f"El parser no devolvió YAML válido para {source_name}")
            return parsed, fixed

    def parse_pdf(self, pdf_path: str) -> Path:
        """Parse a nutritionist's scanned PDF via Claude Vision. Returns path to saved YAML."""
        pdf_path = Path(pdf_path)
        if not pdf_path.exists():
            raise FileNotFoundError(f"Archivo no encontrado: {pdf_path}")

        parts = pdf_path.stem.split("_", 1)
        person = parts[1].upper() if len(parts) >= 2 else "UNKNOWN"
        file_date = parts[0] if len(parts[0]) == 8 and parts[0].isdigit() else date.today().strftime("%Y%m%d")

        images = self._render_pdf_to_images(pdf_path)
        content = images + [{
            "type": "text",
            "text": (
                f"Documento del nutriólogo para: {person}. "
                f"Fecha del archivo: {file_date[:4]}-{file_date[4:6]}-{file_date[6:]}. "
                "Extrae toda la información nutricional y genera el YAML."
            ),
        }]

        raw = self._call_claude(self.PARSER_SYSTEM_PROMPT, content, max_tokens=8192)
        yaml_text = self._clean_yaml_response(raw)
        _, clean_yaml = self._safe_load_with_retry(yaml_text, pdf_path.name)

        output_dir = Path("config/parsed_diets")
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{file_date}_{person}.yaml"
        output_path.write_text(clean_yaml, encoding="utf-8")
        self._apply_profile_overrides(output_path)
        return output_path

    def create_combined_plan(self, parsed_paths: dict) -> Path:
        """Merge per-person parsed YAMLs into one combined household plan."""
        plans = {}
        for person, path in parsed_paths.items():
            with open(path, encoding="utf-8") as f:
                plans[person] = yaml.safe_load(f)

        output_dir = Path("config/parsed_diets")
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"combined_{date.today().strftime('%Y%m%d')}.yaml"

        if len(plans) == 1:
            person, plan = next(iter(plans.items()))
            output_path.write_text(
                yaml.dump(plan, allow_unicode=True, default_flow_style=False, indent=2),
                encoding="utf-8",
            )
            return output_path

        plans_yaml = "\n\n".join(
            f"# PLAN {person}:\n{yaml.dump(plan, allow_unicode=True, indent=2)}"
            for person, plan in plans.items()
        )

        raw = self._call_claude(self.COMBINER_SYSTEM_PROMPT, plans_yaml, max_tokens=6000)
        combined_yaml = self._clean_yaml_response(raw)
        _, combined_yaml = self._safe_load_with_retry(combined_yaml, "combined plan")
        output_path.write_text(combined_yaml, encoding="utf-8")
        self._apply_profile_overrides(output_path)
        return output_path

    @staticmethod
    def find_latest_diets(dietas_dir: str = "Dietas") -> dict:
        """Return {PERSON: Path} for the most recent PDF per person in dietas_dir."""
        dietas_path = Path(dietas_dir)
        if not dietas_path.exists():
            raise FileNotFoundError(
                f"Carpeta '{dietas_dir}' no encontrada. "
                "Créala y coloca los PDFs del nutriólogo con el nombre YYYYMMDD_INICIALES.pdf"
            )

        pattern = re.compile(r"^(\d{8})_([A-Za-z]+)$", re.IGNORECASE)
        latest: dict = {}

        for f in sorted(dietas_path.iterdir()):
            if not f.is_file() or f.suffix.lower() not in (".pdf", ""):
                continue
            match = pattern.match(f.stem)
            if not match:
                continue
            file_date, person = match.group(1), match.group(2).upper()
            if person not in latest or file_date > latest[person]["date"]:
                latest[person] = {"date": file_date, "path": f}

        return {person: info["path"] for person, info in latest.items()}
