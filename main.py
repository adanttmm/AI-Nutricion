#!/usr/bin/env python3
"""
Asistente Nutricional — CLI principal
Uso: python main.py --help
"""
import atexit
import click
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from pathlib import Path
from datetime import date

console = Console()

# Print token/cost summary whenever this process used the API
def _print_token_summary():
    from skills import token_tracker
    token_tracker.print_summary()

atexit.register(_print_token_summary)


@click.group()
def cli():
    """🥗 Asistente Nutricional · Menús · Compras · Recetas · Meal Prep · Seguimiento"""
    pass


@cli.command("parsear-dietas")
@click.option("--dietas-dir", "-d", default="Dietas",
              help="Carpeta con los PDFs del nutriólogo (default: Dietas/)")
@click.option("--persona", "-p", default=None,
              help="Parsear solo a una persona (ej: ATM). Default: todas.")
@click.option("--forzar", is_flag=True, default=False,
              help="Vuelve a parsear aunque el PDF ya tenga su YAML en config/parsed_diets/.")
def parsear_dietas(dietas_dir, persona, forzar):
    """Lee los PDFs del nutriólogo en ./Dietas/ y genera YAMLs estructurados con calorías calculadas."""
    from skills.diet_parser import DietParserSkill
    from rich.table import Table as RTable

    parser = DietParserSkill()

    with console.status("[bold]Buscando archivos en la carpeta Dietas/...", spinner="dots"):
        diets = parser.find_latest_diets(dietas_dir)

    if not diets:
        console.print("[yellow]No se encontraron archivos con el formato YYYYMMDD_INICIALES.pdf[/yellow]")
        return

    if persona:
        persona = persona.upper()
        if persona not in diets:
            console.print(f"[red]No se encontró archivo para '{persona}'. Disponibles: {list(diets.keys())}[/red]")
            return
        diets = {persona: diets[persona]}

    table = RTable(title="Archivos encontrados", show_lines=True)
    table.add_column("Persona", style="cyan")
    table.add_column("Archivo", style="white")
    for p, path in diets.items():
        table.add_row(p, str(path))
    console.print(table)

    parsed_paths, combined = _parse_diets(parser, diets, force=forzar)
    if not parsed_paths:
        console.print("[red]No se pudo parsear ningún archivo.[/red]")
        return

    console.print(Panel(
        "\n".join(f"• {p}: {path}" for p, path in parsed_paths.items())
        + (f"\n• Combined: [bold]{combined}[/bold]" if combined else ""),
        title="[bold green]✅ Dietas parseadas[/bold green]",
        border_style="green",
    ))
    console.print(
        "\n💡 Siguiente paso:\n"
        f"   [yellow]python main.py semana-completa --plan {combined or list(parsed_paths.values())[0]}[/yellow]"
    )


def _parse_diets(parser, diets: dict, force: bool = False) -> tuple[dict, str | None]:
    """Parse only PDFs without a YAML yet (Claude Vision is the expensive step),
    reuse existing YAMLs for the rest, and rebuild the combined plan only when a
    person YAML is newer than the latest combined one. Returns
    ({person: yaml_path}, combined_path_or_None)."""
    parsed_paths: dict = {}
    any_new = False
    for person, pdf_path in diets.items():
        existing = Path("config/parsed_diets") / f"{pdf_path.stem.split('_', 1)[0]}_{person}.yaml"
        if existing.exists() and not force:
            parsed_paths[person] = existing
            console.print(f"  [dim]⏭  {person}: {pdf_path.name} ya parseado → {existing}[/dim]")
            continue
        with console.status(f"[bold green]Parseando {person} ({pdf_path.name}) con Claude Vision...", spinner="dots"):
            try:
                parsed_paths[person] = parser.parse_pdf(str(pdf_path))
                any_new = True
                console.print(f"  [green]✅[/green] {person}: {parsed_paths[person]}")
            except Exception as e:
                console.print(f"  [red]❌ Error parseando {person}: {e}[/red]")

    if not parsed_paths:
        return parsed_paths, None

    latest = _find_latest_combined_plan()
    newest_person = max(Path(p).stat().st_mtime for p in parsed_paths.values())
    if (not any_new and not force and latest and Path(latest).name.startswith("combined_")
            and Path(latest).stat().st_mtime >= newest_person):
        console.print(f"  [dim]⏭  Sin dietas nuevas — se usa el plan combinado existente: {latest}[/dim]")
        return parsed_paths, latest

    with console.status("[bold blue]Creando plan combinado...", spinner="dots"):
        try:
            combined = str(parser.create_combined_plan(parsed_paths))
            console.print(f"\n[green]✅ Plan combinado:[/green] [bold]{combined}[/bold]")
        except ValueError as e:
            console.print(f"[yellow]⚠️  Plan combinado no generado: {e}[/yellow]")
            combined = None
    return parsed_paths, combined


def _new_diet_pdfs(dietas_dir: str = "Dietas") -> dict:
    """{person: pdf} for each person's latest PDF that has no parsed YAML yet."""
    from skills.diet_parser import DietParserSkill
    try:
        diets = DietParserSkill.find_latest_diets(dietas_dir)
    except FileNotFoundError:
        return {}
    return {
        person: pdf for person, pdf in diets.items()
        if not (Path("config/parsed_diets") / f"{pdf.stem.split('_', 1)[0]}_{person}.yaml").exists()
    }


def _find_latest_combined_plan() -> str | None:
    """Return path to the most recently generated combined plan, or None."""
    parsed_dir = Path("config/parsed_diets")
    if not parsed_dir.exists():
        return None
    candidates = sorted(parsed_dir.glob("combined_*.yaml"), reverse=True)
    if candidates:
        return str(candidates[0])
    candidates = sorted(parsed_dir.glob("*.yaml"), reverse=True)
    return str(candidates[0]) if candidates else None


def _resolve_nota(nota: str) -> str:
    """--nota wins; otherwise the weekly note file (nota_semana.txt), so runs like
    `semana-completa --desde recetas` never silently lose the week's instructions."""
    if nota:
        return nota
    path = Path("nota_semana.txt")
    text = path.read_text(encoding="utf-8").strip() if path.exists() else ""
    if text:
        console.print(f"  [cyan]📋[/cyan] Usando nota_semana.txt: [dim]{text[:100]}{'…' if len(text) > 100 else ''}[/dim]")
    return text


def _find_latest_output(subdir: str, pattern: str) -> str | None:
    """Return the most recent file matching pattern in outputs/<subdir>/."""
    p = Path("outputs") / subdir
    candidates = sorted(p.glob(pattern), reverse=True) if p.exists() else []
    return str(candidates[0]) if candidates else None


@cli.command("generar-menu")
@click.option("--plan", "-p", default="config/diet_plan_example.yaml",
              help="Ruta al plan nutricional (YAML)")
@click.option("--semana", "-s", default=None,
              help="Lunes de la semana a generar (YYYY-MM-DD). Default: próximo lunes.")
@click.option("--nota", "-n", default="",
              help="Indicaciones especiales para esta semana (sobras, tiempo disponible, equipos, etc.)")
@click.option("--sin-historial", is_flag=True, default=False,
              help="Omite el historial de menús anteriores (data/menu_history.txt). "
                   "Por default SÍ se usa — es lo que evita repetir los mismos platillos semana tras semana.")
def generar_menu(plan, semana, nota, sin_historial):
    """Genera el menú de la semana a partir del plan nutricional."""
    nota = _resolve_nota(nota)
    from skills.menu_generator import MenuGeneratorSkill

    week_start = date.fromisoformat(semana) if semana else None
    with console.status("[bold green]Generando menú con IA...", spinner="dots"):
        output = MenuGeneratorSkill().generate(plan, week_start, week_notes=nota, use_history=not sin_historial)
    _mark_refs_used(output)
    console.print(Panel(
        f"[green]✅ Menú generado[/green]\n\n"
        f"📄 [bold]{output}[/bold]\n\n"
        f"Siguiente: [yellow]python main.py generar-compras --menu {output}[/yellow]",
        title="Menú Semanal", border_style="green",
    ))


@cli.command("generar-compras")
@click.option("--menu", "-m", default=None, help="Ruta al menú (default: el más reciente en outputs/menus/)")
@click.option("--recetas", "-r", default=None, help="Ruta al recetario (default: el más reciente en outputs/recipes/)")
@click.option("--prep", "-p", default=None, help="Ruta al plan de meal prep (default: el más reciente en outputs/meal_prep/)")
def generar_compras(menu, recetas, prep):
    """Genera la lista de compras semanal ordenada alfabéticamente."""
    from skills.shopping_list import ShoppingListSkill

    menu    = menu    or _find_latest_output("menus",     "menu_*.md")
    recetas = recetas or _find_latest_output("recipes",   "recetas_*.md")
    prep    = prep    or _find_latest_output("meal_prep", "meal_prep_*.md")
    if not menu:
        console.print("[red]No se encontró ningún menú. Genera uno primero con 'generar-menu'.[/red]")
        raise SystemExit(1)
    console.print(f"[dim]Usando menú: {menu}[/dim]")
    if recetas:
        console.print(f"[dim]Usando recetas: {recetas}[/dim]")
    if prep:
        console.print(f"[dim]Usando meal prep: {prep}[/dim]")

    with console.status("[bold blue]Generando lista de compras...", spinner="dots"):
        output = ShoppingListSkill().generate(menu, recetas, prep, week_notes=_resolve_nota(""))
    console.print(Panel(
        f"[green]✅ Lista de compras generada[/green]\n\n📄 [bold]{output}[/bold]",
        title="Lista de Compras", border_style="blue",
    ))


@cli.command("verificar-compras")
@click.option("--compras", "-c", default=None, help="Ruta a la lista de compras (default: la más reciente)")
@click.option("--menu", "-m", default=None, help="Ruta al menú (default: el más reciente en outputs/menus/)")
@click.option("--recetas", "-r", default=None, help="Ruta al recetario (default: el más reciente en outputs/recipes/)")
@click.option("--prep", "-p", default=None, help="Ruta al plan de meal prep (default: el más reciente en outputs/meal_prep/)")
def verificar_compras(compras, menu, recetas, prep):
    """Audita la lista de compras contra el menú/recetas/prep: completitud, cantidades exactas y tienda."""
    from skills.shopping_validator import ShoppingValidatorSkill

    compras = compras or _find_latest_output("shopping", "compras_*.md")
    menu    = menu    or _find_latest_output("menus",     "menu_*.md")
    recetas = recetas or _find_latest_output("recipes",   "recetas_*.md")
    prep    = prep    or _find_latest_output("meal_prep", "meal_prep_*.md")
    if not compras:
        console.print("[red]No se encontró ninguna lista. Genera una primero con 'generar-compras'.[/red]")
        raise SystemExit(1)
    console.print(f"[dim]Verificando: {compras}[/dim]")

    with console.status("[bold cyan]Auditando completitud, cantidades y tienda...", spinner="dots"):
        result = ShoppingValidatorSkill().validate(compras, menu, recetas, prep, week_notes=_resolve_nota(""))

    original_header = "\n".join(
        line for line in Path(compras).read_text(encoding="utf-8").split("\n")[:3]
        if line.startswith("#")
    )
    validated_header = original_header + "\n\n> ✅ Validado por agente de verificación de compras\n\n"
    Path(compras).write_text(validated_header + result.report, encoding="utf-8")

    color = "green" if result.passed else "red"
    icon  = "✅" if result.passed else "❌"
    console.print(Panel(
        result.report,
        title=f"[{color}]{icon} Auditoría de Compras[/{color}]",
        border_style=color,
    ))
    if not result.passed and result.feedback:
        console.print(Panel(
            result.feedback,
            title="[yellow]Correcciones aplicadas[/yellow]",
            border_style="yellow",
        ))


@cli.command("generar-recetas")
@click.option("--menu", "-m", default=None, help="Ruta al menú (default: el más reciente en outputs/menus/)")
@click.option("--nota", "-n", default="",
              help="Indicaciones especiales para esta semana (sobras, tiempo disponible, equipos, etc.)")
def generar_recetas(menu, nota):
    """Genera el recetario completo con instrucciones y links de video."""
    nota = _resolve_nota(nota)
    from skills.recipe_finder import RecipeFinderSkill

    menu = menu or _find_latest_output("menus", "menu_*.md")
    if not menu:
        console.print("[red]No se encontró ningún menú. Genera uno primero con 'generar-menu'.[/red]")
        raise SystemExit(1)
    console.print(f"[dim]Usando menú: {menu}[/dim]")

    with console.status("[bold yellow]Generando recetas...", spinner="dots") as status:
        def _progress(i, total, elapsed=None):
            if elapsed is None:
                status.update(f"[bold yellow]Generando recetas (parte {i}/{total})...[/bold yellow]")
            else:
                console.print(f"  [dim]· parte {i}/{total} lista ({elapsed:.0f}s)[/dim]")
        output = RecipeFinderSkill().generate_for_menu(menu, week_notes=nota, on_progress=_progress)
    console.print(Panel(
        f"[green]✅ Recetario generado[/green]\n\n"
        f"📄 [bold]{output}[/bold]\n\n"
        f"Siguiente: [yellow]python main.py planear-prep --recetas {output}[/yellow]",
        title="Recetario", border_style="yellow",
    ))


@cli.command("planear-prep")
@click.option("--menu", "-m", default=None, help="Ruta al menú (default: el más reciente en outputs/menus/)")
@click.option("--recetas", "-r", default=None, help="Ruta al recetario (default: el más reciente en outputs/recipes/)")
@click.option("--nota", "-n", default="",
              help="Indicaciones especiales para esta semana (sobras, tiempo disponible, etc.)")
def planear_prep(menu, recetas, nota):
    """Crea el cronograma de meal prep para el fin de semana."""
    nota = _resolve_nota(nota)
    from skills.meal_prep_planner import MealPrepPlannerSkill

    menu    = menu    or _find_latest_output("menus",   "menu_*.md")
    recetas = recetas or _find_latest_output("recipes", "recetas_*.md")
    if not menu:
        console.print("[red]No se encontró ningún menú. Genera uno primero con 'generar-menu'.[/red]")
        raise SystemExit(1)
    console.print(f"[dim]Usando menú: {menu}[/dim]")
    if recetas:
        console.print(f"[dim]Usando recetas: {recetas}[/dim]")

    with console.status("[bold magenta]Creando plan de meal prep...", spinner="dots"):
        output = MealPrepPlannerSkill().generate(menu, recetas, week_notes=nota)
    console.print(Panel(
        f"[green]✅ Plan de meal prep listo[/green]\n\n📄 [bold]{output}[/bold]",
        title="Meal Prep", border_style="magenta",
    ))


@cli.command("validar-menu")
@click.option("--plan", "-p", default=None,
              help="Ruta al plan nutricional YAML (default: el más reciente en config/parsed_diets/)")
@click.option("--menu", "-m", default=None,
              help="Ruta al menú (default: el más reciente en outputs/menus/)")
@click.option("--nota", "-n", default="",
              help="Nota de la semana usada al generar el menú (viajes, días especiales, etc.) — evita falsos rechazos en esos días.")
def validar_menu(plan, menu, nota):
    """Audita el menú semanal contra el plan nutricional del nutriólogo. Muestra tabla de cumplimiento."""
    nota = _resolve_nota(nota)
    from skills.menu_validator import MenuValidatorSkill

    plan = plan or _find_latest_combined_plan() or "config/diet_plan_example.yaml"
    menu = menu or _find_latest_output("menus", "menu_*.md")
    if not menu:
        console.print("[red]No se encontró ningún menú. Genera uno primero con 'generar-menu'.[/red]")
        raise SystemExit(1)

    console.print(f"[dim]Plan: {plan}[/dim]")
    console.print(f"[dim]Menú: {menu}[/dim]")

    with console.status("[yellow]Auditando calorías y macronutrientes...", spinner="dots"):
        result = MenuValidatorSkill().validate(plan, menu, week_notes=nota)

    color = "green" if result.passed else "red"
    icon  = "✅" if result.passed else "❌"
    console.print(Panel(
        result.report,
        title=f"[{color}]{icon} Auditoría Nutricional[/{color}]",
        border_style=color,
    ))
    if not result.passed and result.feedback:
        console.print(Panel(
            result.feedback,
            title="[yellow]Correcciones para el generador[/yellow]",
            border_style="yellow",
        ))


_STAGES = ["menu", "recetas", "prep", "compras", "sitio"]
_STAGE_OUTPUTS = {
    "menu":    ("menus", "menu_*.md"),
    "recetas": ("recipes", "recetas_*.md"),
    "prep":    ("meal_prep", "meal_prep_*.md"),
    "compras": ("shopping", "compras_*.md"),
}
MAX_MENU_FIX_ROUNDS = 2


def _run_menu(outputs: dict, plan: str, week_start, nota: str, sin_historial: bool, sin_refs: bool) -> None:
    """Generate once, then audit → targeted fixes (≤2 rounds) instead of regenerating."""
    from skills.menu_generator import MenuGeneratorSkill
    from skills.menu_validator import MenuValidatorSkill
    from skills.ratings_loader import RatingsLoader

    ratings_loader = RatingsLoader()
    n_new = ratings_loader.ingest_pending()
    ratings_context = ratings_loader.build_menu_context()
    if ratings_context:
        s = ratings_loader.summary()
        console.print(
            f"  [cyan]⭐[/cyan] Valoraciones cargadas — "
            f"{s['favorites']} favoritos · {s['avoid']} a evitar "
            f"({s['weeks_ingested']} semanas)"
        )
    elif n_new == 0:
        console.print("  [dim]⭐ Sin valoraciones previas — omitiendo contexto[/dim]")

    if not sin_refs:
        _refresh_recipe_refs_soft()

    if nota:
        console.print(f"  [cyan]📋[/cyan] Nota de semana: [dim]{nota[:120]}{'…' if len(nota) > 120 else ''}[/dim]")

    with console.status("[green]1/5 · Menú semanal...", spinner="dots"):
        outputs["menu"] = MenuGeneratorSkill().generate(
            plan, week_start, ratings_context=ratings_context, week_notes=nota,
            use_history=not sin_historial,
        )
    console.print(f"  [green]✅[/green] Menú generado: {outputs['menu']}")

    for round_ in range(MAX_MENU_FIX_ROUNDS + 1):
        with console.status("[yellow]  Validando calorías y macros...", spinner="dots"):
            val = MenuValidatorSkill().validate(plan, str(outputs["menu"]), week_notes=nota)
        if val.passed:
            console.print("  [green]✅[/green] Menú validado — calorías y macros dentro de tolerancia")
            break
        console.print(Panel(val.report, title="[yellow]Auditoría nutricional[/yellow]", border_style="yellow"))
        if round_ == MAX_MENU_FIX_ROUNDS:
            console.print(
                f"[red]❌ El menú sigue fuera de tolerancia tras {MAX_MENU_FIX_ROUNDS} correcciones. "
                "Se usará así — revisa los días marcados en la auditoría.[/red]"
            )
            break
        with console.status(f"[green]  ↺ Corrección #{round_ + 1} · solo los días señalados...", spinner="dots"):
            applied, missed = MenuGeneratorSkill().fix(plan, str(outputs["menu"]), val.feedback)
        console.print(f"  [green]✅[/green] {len(applied)} corrección(es) aplicadas"
                      + (f" · [yellow]{len(missed)} sin aplicar[/yellow]" if missed else ""))
    _mark_refs_used(outputs["menu"])


def _run_recipes(outputs: dict, week_start, nota: str) -> None:
    from skills.recipe_finder import RecipeFinderSkill

    with console.status("[yellow]2/5 · Recetario...", spinner="dots") as status:
        def _recetas_progress(i, total, elapsed=None):
            if elapsed is None:
                status.update(f"[yellow]2/5 · Recetario (parte {i}/{total})...[/yellow]")
            else:
                console.print(f"  [dim]· parte {i}/{total} lista ({elapsed:.0f}s)[/dim]")
        outputs["recetas"] = RecipeFinderSkill().generate_for_menu(
            str(outputs["menu"]), week_start, week_notes=nota, on_progress=_recetas_progress
        )
    console.print(f"  [green]✅[/green] Recetas: {outputs['recetas']}")


def _run_meal_prep(outputs: dict, nota: str) -> None:
    """Plan → one audit → targeted fixes; outputs needs 'menu' and 'recetas'."""
    from skills.meal_prep_planner import MealPrepPlannerSkill
    from skills.meal_prep_validator import MealPrepValidatorSkill

    with console.status("[magenta]3/5 · Plan de meal prep...", spinner="dots"):
        outputs["prep"] = MealPrepPlannerSkill().generate(
            str(outputs["menu"]), str(outputs["recetas"]), week_notes=nota
        )
    console.print(f"  [green]✅[/green] Meal prep generado: {outputs['prep']}")

    with console.status("[yellow]  Auditando cobertura, cantidades y tiempo...", spinner="dots"):
        prep_val = MealPrepValidatorSkill().validate(
            str(outputs["menu"]), str(outputs["prep"]), str(outputs["recetas"]), week_notes=nota
        )

    # One audit, then targeted edits for just the errors it found — no full
    # regeneration and no second audit (storage issues are warnings only).
    fix_note = ""
    if prep_val.passed:
        console.print("  [green]✅[/green] Meal prep validado — cobertura, cantidades y tiempo correctos")
    else:
        console.print(Panel(prep_val.report, title="[yellow]Auditoría de meal prep[/yellow]", border_style="yellow"))
        with console.status("[magenta]  Corrigiendo solo los errores encontrados...", spinner="dots"):
            applied, missed = MealPrepPlannerSkill().fix(
                str(outputs["prep"]), prep_val.feedback, str(outputs["recetas"])
            )
        console.print(f"  [green]✅[/green] {len(applied)} corrección(es) aplicadas"
                      + (f" · [yellow]{len(missed)} sin aplicar (ver final del archivo)[/yellow]" if missed else ""))
        fix_note = "\n\n## 🛠️ Correcciones aplicadas tras la auditoría\n" + "\n".join(f"- {x}" for x in applied)
        if missed:
            fix_note += "\n\n**⚠️ No se pudieron aplicar automáticamente — revisar a mano:**\n" + "\n".join(f"- {x}" for x in missed)

    prep_text = Path(outputs["prep"]).read_text(encoding="utf-8")
    sat, sun = MealPrepValidatorSkill.compute_weekend_minutes(prep_text)
    if sun is not None:
        # The model's own TIEMPO TOTAL lines have been wrong; replace them with the code sum.
        prep_text = "\n".join(l for l in prep_text.splitlines() if "TIEMPO TOTAL" not in l.upper())
        total = (sat or 0) + sun
        color = "green" if total <= 240 else "red"
        console.print(f"  [{color}]⏱  Tiempo de prep (calculado): {total // 60} h {total % 60:02d} min "
                      f"(Sábado {sat or 0} + Domingo {sun})[/{color}]")
        fix_note += f"\n\n**⏱ Tiempo calculado por código (suma de turnos):** {total // 60} h {total % 60:02d} min" \
                    + ("" if total <= 240 else " — ⚠️ excede el límite de 4 h")
    Path(outputs["prep"]).write_text(
        prep_text.rstrip() + "\n\n---\n\n# 🔎 Auditoría del meal prep\n\n" + prep_val.report.strip()
        + fix_note + "\n",
        encoding="utf-8",
    )



def _run_shopping(outputs: dict, nota: str) -> None:
    """List → one audit whose corrected table is saved as final."""
    from skills.shopping_list import ShoppingListSkill
    from skills.shopping_validator import ShoppingValidatorSkill

    with console.status("[blue]4/5 · Lista de compras...", spinner="dots"):
        outputs["compras"] = ShoppingListSkill().generate(
            str(outputs["menu"]), str(outputs["recetas"]), str(outputs["prep"]), week_notes=nota
        )
    console.print(f"  [green]✅[/green] Compras generadas: {outputs['compras']}")

    # One audit; its corrected table is the final list — no regeneration.
    with console.status("[blue]  Auditando y corrigiendo completitud, cantidades y tienda...", spinner="dots"):
        compras_val = ShoppingValidatorSkill().validate(
            str(outputs["compras"]), str(outputs["menu"]), str(outputs["recetas"]), str(outputs["prep"]),
            week_notes=nota,
        )
    if compras_val.passed:
        console.print("  [green]✅[/green] Compras validadas — completas, cantidades y tiendas correctas")
    else:
        console.print("  [yellow]⚠️[/yellow]  Auditoría encontró errores — se guardó la tabla ya corregida por el auditor")
        console.print(Panel(compras_val.report, title="[yellow]Auditoría de compras[/yellow]", border_style="yellow"))

    original_header = "\n".join(
        line for line in Path(outputs["compras"]).read_text(encoding="utf-8").split("\n")[:3]
        if line.startswith("#")
    )
    validated_header = original_header + "\n\n> ✅ Validado por agente de verificación de compras\n\n"
    Path(outputs["compras"]).write_text(validated_header + compras_val.report, encoding="utf-8")


@cli.command("semana-completa")
@click.option("--plan", "-p", default=None,
              help="Ruta al plan nutricional YAML. Si se omite, usa el plan más reciente parseado del nutriólogo.")
@click.option("--semana", "-s", default=None, help="Lunes de la semana (YYYY-MM-DD)")
@click.option("--sin-sitio", is_flag=True, default=False, help="Omite la generación del sitio web.")
@click.option("--nota", "-n", default="",
              help="Indicaciones especiales para esta semana (sobras, tiempo disponible, ingredientes extra, etc.)")
@click.option("--sin-historial", is_flag=True, default=False,
              help="Omite el historial de menús anteriores (data/menu_history.txt). "
                   "Por default SÍ se usa — es lo que evita repetir los mismos platillos semana tras semana.")
@click.option("--sin-refs", is_flag=True, default=False,
              help="No actualiza el catálogo de recetas de referencia (TikTok/Pinterest) antes de generar. "
                   "El catálogo existente se usa igual.")
@click.option("--desde", type=click.Choice(_STAGES), default="menu",
              help="Reanuda desde este paso reutilizando los archivos más recientes de los pasos anteriores "
                   "(ej. --desde prep no vuelve a pagar menú ni recetas).")
def semana_completa(plan, semana, sin_sitio, nota, sin_historial, sin_refs, desde):
    """Genera TODO de una vez: menú · compras · recetas · plan de prep.

    Si no se especifica --plan, busca automáticamente el último plan parseado en
    config/parsed_diets/. Si no hay ninguno, usa config/diet_plan_example.yaml.
    """
    nota = _resolve_nota(nota)
    # Auto-detect plan — parse diets only when a new PDF is in Dietas/ (and only
    # when the menu is being generated; later stages don't use the plan)
    if plan is None and desde == "menu":
        new_pdfs = _new_diet_pdfs()
        if new_pdfs:
            from skills.diet_parser import DietParserSkill
            console.print(f"[cyan]📄 Dietas nuevas detectadas: {', '.join(p.name for p in new_pdfs.values())}[/cyan]")
            parser = DietParserSkill()
            _, plan = _parse_diets(parser, parser.find_latest_diets("Dietas"))
        plan = plan or _find_latest_combined_plan() or "config/diet_plan_example.yaml"
        console.print(f"[dim]Usando plan: {plan}{'' if new_pdfs else ' (sin dietas nuevas)'}[/dim]")

    week_start = date.fromisoformat(semana) if semana else None
    outputs = {}
    first = _STAGES.index(desde)

    if first > 0:
        # Reuse what an earlier run already produced instead of paying for it again.
        for stage, (subdir, pattern) in _STAGE_OUTPUTS.items():
            if _STAGES.index(stage) < first:
                found = _find_latest_output(subdir, pattern)
                if not found:
                    console.print(f"[red]No hay {subdir} previo para reutilizar — corre sin --desde.[/red]")
                    raise SystemExit(1)
                outputs[stage] = found
        console.print(Panel(
            f"⏭  Reanudando desde [bold]{desde}[/bold] — se reutiliza: "
            + ", ".join(f"{k} ({Path(v).name})" for k, v in outputs.items()),
            border_style="bold green",
        ))
    else:
        console.print(Panel("🚀 Generando paquete completo para la semana...", border_style="bold green"))

    if first <= _STAGES.index("menu"):
        _run_menu(outputs, plan, week_start, nota, sin_historial, sin_refs)
    if first <= _STAGES.index("recetas"):
        _run_recipes(outputs, week_start, nota)
    # Meal prep before shopping so all sauce/marinade ingredients are captured
    if first <= _STAGES.index("prep"):
        _run_meal_prep(outputs, nota)
    if first <= _STAGES.index("compras"):
        _run_shopping(outputs, nota)

    if not sin_sitio:
        with console.status("[cyan]5/5 · Sitio web...", spinner="dots"):
            from skills.site_builder import SiteBuilderSkill
            site_output = SiteBuilderSkill().build(week_start)
        console.print(f"  [green]✅[/green] Sitio: {site_output}")
        site_line = f"\n• Sitio: [bold]{site_output}[/bold]"
    else:
        console.print("  [dim]⏭  Sitio omitido (--sin-sitio)[/dim]")
        site_line = ""

    console.print(Panel(
        "\n".join(f"• {k.capitalize()}: [bold]{v}[/bold]" for k, v in outputs.items())
        + site_line,
        title="[bold green]¡Semana lista! 🎉[/bold green]",
        border_style="green",
    ))


@cli.command("verificar-prep")
@click.option("--menu", "-m", default=None, help="Ruta al menú (default: el más reciente)")
@click.option("--prep", "-p", default=None, help="Ruta al plan de meal prep (default: el más reciente)")
@click.option("--recetas", "-r", default=None, help="Ruta al recetario (default: el más reciente)")
def verificar_prep(menu, prep, recetas):
    """Audita el plan de meal prep y verifica que esté alineado con el menú de la semana."""
    from skills.meal_prep_validator import MealPrepValidatorSkill

    menu    = menu    or _find_latest_output("menus",     "menu_*.md")
    prep    = prep    or _find_latest_output("meal_prep", "meal_prep_*.md")
    recetas = recetas or _find_latest_output("recipes",   "recetas_*.md")

    if not menu or not prep:
        console.print("[red]Se necesita un menú y un plan de prep. Genera ambos primero.[/red]")
        raise SystemExit(1)

    console.print(f"[dim]Menú: {menu}[/dim]")
    console.print(f"[dim]Meal prep: {prep}[/dim]")
    if recetas:
        console.print(f"[dim]Recetas: {recetas}[/dim]")

    with console.status("[bold cyan]Auditando plan de meal prep...", spinner="dots"):
        result = MealPrepValidatorSkill().validate(menu, prep, recetas, week_notes=_resolve_nota(""))

    color = "green" if result.passed else "red"
    icon  = "✅" if result.passed else "❌"
    console.print(Panel(
        result.report,
        title=f"[{color}]{icon} Auditoría del Meal Prep[/{color}]",
        border_style=color,
    ))
    if not result.passed and result.feedback:
        console.print(Panel(
            result.feedback,
            title="[yellow]Correcciones para el generador[/yellow]",
            border_style="yellow",
        ))


@cli.command("importar-ratings")
@click.argument("archivo", required=False, default=None,
                metavar="[ARCHIVO]",
                type=click.Path(exists=False))
def importar_ratings(archivo):
    """Ingresa valoraciones exportadas desde el sitio web.

    Sin argumentos escanea data/ratings/ratings_*.json.
    Con ARCHIVO copia el JSON indicado a data/ratings/ y lo procesa.
    """
    from skills.ratings_loader import RatingsLoader
    from pathlib import Path
    import shutil

    loader = RatingsLoader()

    if archivo:
        src = Path(archivo)
        if not src.exists():
            console.print(f"[red]Archivo no encontrado: {archivo}[/red]")
            raise SystemExit(1)
        dest = Path("data/ratings") / src.name
        shutil.copy2(src, dest)
        console.print(f"[dim]Copiado a {dest}[/dim]")

    with console.status("[cyan]Ingresando valoraciones...", spinner="dots"):
        n = loader.ingest_pending()

    if n == 0:
        console.print("[yellow]Sin archivos nuevos en data/ratings/.[/yellow]")
        console.print("  Exporta las valoraciones desde el sitio web y coloca el JSON en data/ratings/")
    else:
        s = loader.summary()
        console.print(Panel(
            f"[green]✅ {n} archivo(s) procesado(s)[/green]\n\n"
            f"Platos en historial : [bold]{s['total_dishes']}[/bold]\n"
            f"Favoritos / repetir : [bold]{s['favorites']}[/bold]\n"
            f"A evitar            : [bold]{s['avoid']}[/bold]\n"
            f"Semanas registradas : [bold]{s['weeks_ingested']}[/bold]\n"
            f"Última actualización: [bold]{s['last_updated']}[/bold]\n\n"
            "El contexto de valoraciones se aplicará al próximo menú generado.",
            title="[cyan]⭐ Valoraciones importadas[/cyan]",
            border_style="cyan",
        ))


@cli.command("generar-sitio")
@click.option("--semana", "-s", default=None, help="Fecha de referencia YYYY-MM-DD (default: hoy)")
def generar_sitio(semana):
    """Genera el sitio estático en docs/ para publicar en GitHub Pages."""
    from skills.site_builder import SiteBuilderSkill

    week_date = date.fromisoformat(semana) if semana else None
    with console.status("[bold green]Construyendo sitio...", spinner="dots"):
        output = SiteBuilderSkill().build(week_date)

    console.print(Panel(
        f"[green]✅ Sitio generado:[/green] [bold]{output}[/bold]\n\n"
        "Para publicar en [bold]GitHub Pages[/bold]:\n"
        "  1. Crea un repositorio en GitHub (puede ser privado)\n"
        "  2. [yellow]git init && git add docs/ && git commit -m 'site'[/yellow]\n"
        "  3. [yellow]git remote add origin <url> && git push -u origin main[/yellow]\n"
        "  4. En GitHub → Settings → Pages → Source: [bold]docs/[/bold] → branch [bold]main[/bold]\n\n"
        "Vista previa local:\n"
        "  [yellow]python -m http.server --directory docs 8080[/yellow]\n"
        "  Abre: [dim]http://localhost:8080[/dim]",
        title="🌐 GitHub Pages", border_style="cyan",
    ))


def _mark_refs_used(menu_path) -> None:
    from skills import recipe_refs

    used = recipe_refs.mark_used(menu_path)
    if used:
        console.print(f"  [cyan]📌[/cyan] Basado en {len(used)} receta(s) de referencia: [dim]{' · '.join(used)}[/dim]")


def _refresh_recipe_refs_soft() -> None:
    """Incremental catalog refresh inside semana-completa. Never blocks the week:
    a missing login, a site change or a network error just means this week uses
    the catalog as it already is."""
    from skills import recipe_refs
    from skills.recipe_refs_scraper import LoginRequired, SOURCES

    try:
        with console.status("[cyan]📌 Buscando recetas nuevas en TikTok/Pinterest...", spinner="dots"):
            stats = recipe_refs.update(list(SOURCES), log=lambda m: None)
    except LoginRequired as e:
        console.print(f"  [yellow]📌 Catálogo de referencias sin actualizar:[/yellow] [dim]{e}[/dim]")
        return
    except Exception as e:  # noqa: BLE001
        console.print(f"  [yellow]📌 Catálogo de referencias sin actualizar ({e.__class__.__name__}: {e})[/yellow]")
        return
    total = len(recipe_refs.load_catalog()["recetas"])
    console.print(
        f"  [cyan]📌[/cyan] Catálogo de referencias: {stats['nuevas_recetas']} nuevas · {total} en total"
        + (f" [yellow]({len(stats['errores'])} error(es), ver data/recipe_refs_log.txt)[/yellow]" if stats["errores"] else "")
    )


@cli.command("actualizar-recetas-ref")
@click.option("--login", is_flag=True, default=False,
              help="Abre Chromium con el perfil del scraper para iniciar sesión en TikTok y Pinterest "
                   "(solo la primera vez o cuando expire la sesión). Cierra la ventana al terminar.")
@click.option("--fuente", type=click.Choice(["todas", "tiktok", "pinterest"]), default="todas")
@click.option("--completo", is_flag=True, default=False,
              help="Recorre la colección completa en vez de detenerse al llegar a publicaciones ya catalogadas.")
@click.option("--ver-navegador", is_flag=True, default=False,
              help="Muestra el navegador mientras lee (útil si TikTok pide captcha).")
def actualizar_recetas_ref(login, fuente, completo, ver_navegador):
    """Agrega al catálogo (config/recetas_referencia.yaml) solo las recetas NUEVAS
    guardadas en tu colección de TikTok y tu tablero de Pinterest."""
    from skills import recipe_refs
    from skills.recipe_refs_scraper import LoginRequired, SOURCES, open_login_browser

    if login:
        console.print(
            "Se abrirá Chromium con TikTok y Pinterest. Inicia sesión en ambos y [bold]cierra la ventana[/bold] al terminar."
        )
        open_login_browser()
        console.print("[green]✅ Sesión guardada.[/green] Ahora corre: [yellow]python main.py actualizar-recetas-ref[/yellow]")
        return

    sources = list(SOURCES) if fuente == "todas" else [fuente]
    try:
        stats = recipe_refs.update(sources, full=completo, headless=not ver_navegador,
                                   log=lambda m: console.print(f"  [dim]{m}[/dim]"))
    except LoginRequired as e:
        console.print(f"[red]❌ {e}[/red]")
        raise SystemExit(1)

    total = len(recipe_refs.load_catalog()["recetas"])
    console.print(Panel(
        f"Publicaciones leídas: {stats['leidos']}\n"
        f"[green]Recetas nuevas: {stats['nuevas_recetas']}[/green] · descartadas (no son receta): {stats['descartados']}\n"
        f"Total en catálogo: [bold]{total}[/bold] → {recipe_refs.CATALOG_PATH}"
        + ("\n\n[yellow]" + "\n".join(stats["errores"]) + "[/yellow]" if stats["errores"] else ""),
        title="📌 Recetas de referencia", border_style="cyan",
    ))


@cli.command("receta")
@click.argument("platillo")
def receta(platillo):
    """Genera la receta de un platillo específico. Ej: python main.py receta 'Salmón en costra de hierbas'"""
    from skills.recipe_finder import RecipeFinderSkill

    with console.status(f"[yellow]Generando receta: {platillo}...", spinner="dots"):
        content = RecipeFinderSkill().find_single(platillo)
    console.print(content)


@cli.command("registrar")
@click.option("--tiempo", "-t",
              type=click.Choice(["desayuno", "colacion_am", "comida", "colacion_pm", "cena"]),
              prompt="Tiempo de comida")
@click.option("--platillo", "-n", prompt="Nombre del platillo")
@click.option("--kcal", "-k", default=None, type=float, prompt="Calorías (Enter para omitir)", prompt_required=False)
@click.option("--proteina", "-p", default=None, type=float, help="Proteína en gramos")
@click.option("--carbs", "-c", default=None, type=float, help="Carbohidratos en gramos")
@click.option("--grasas", "-g", default=None, type=float, help="Grasas en gramos")
@click.option("--notas", default=None, help="Notas adicionales")
@click.option("--persona", default="ATM",
              type=click.Choice(["ATM", "IOB"], case_sensitive=False),
              help="Persona a quien pertenece el registro (default: ATM)")
def registrar(tiempo, platillo, kcal, proteina, carbs, grasas, notas, persona):
    """Registra una comida del día en el tracker."""
    from tracker.daily_log import DailyLog

    log = DailyLog()
    log.log_meal(tiempo, platillo, kcal, proteina, carbs, grasas, notas, person=persona)
    log.close()
    console.print(f"[green]✅ Registrado ({persona.upper()}):[/green] [bold]{platillo}[/bold]"
                  + (f" — {kcal:.0f} kcal" if kcal else ""))


@cli.command("resumen")
@click.option("--fecha", "-f", default=None, help="Fecha YYYY-MM-DD (default: hoy)")
@click.option("--persona", default="ATM",
              type=click.Choice(["ATM", "IOB"], case_sensitive=False),
              help="Persona a consultar (default: ATM)")
def resumen(fecha, persona):
    """Muestra el resumen nutricional del día."""
    from tracker.daily_log import DailyLog

    log_date = date.fromisoformat(fecha) if fecha else date.today()
    log = DailyLog()
    summary = log.get_daily_summary(log_date, person=persona)
    log.close()

    table = Table(title=f"Resumen {persona.upper()} · {log_date.strftime('%d/%m/%Y')}", show_lines=True)
    table.add_column("Tiempo", style="cyan", min_width=12)
    table.add_column("Platillo", style="white")
    table.add_column("kcal", justify="right", style="yellow")
    table.add_column("Prot.", justify="right", style="blue")
    table.add_column("Carbs", justify="right", style="green")
    table.add_column("Grasas", justify="right", style="red")

    for m in summary["meals"]:
        table.add_row(
            m["type"], m["name"],
            f"{m['calories']:.0f}" if m["calories"] else "—",
            f"{m['protein_g']:.0f}g" if m["protein_g"] else "—",
            f"{m['carbs_g']:.0f}g" if m["carbs_g"] else "—",
            f"{m['fat_g']:.0f}g" if m["fat_g"] else "—",
        )

    t = summary["totals"]
    table.add_section()
    table.add_row(
        "[bold]TOTAL[/bold]", "",
        f"[bold]{t['calories']:.0f}[/bold]",
        f"[bold]{t['protein_g']:.0f}g[/bold]",
        f"[bold]{t['carbs_g']:.0f}g[/bold]",
        f"[bold]{t['fat_g']:.0f}g[/bold]",
    )

    if summary["goals"]:
        g = summary["goals"]
        diff_cal = t["calories"] - g["calories"]
        diff_color = "green" if abs(diff_cal) <= g["calories"] * 0.1 else "red"
        table.add_row(
            "[dim]META[/dim]", "",
            f"[dim]{g['calories']:.0f}[/dim]",
            f"[dim]{g['protein_g']:.0f}g[/dim]",
            f"[dim]{g['carbs_g']:.0f}g[/dim]",
            f"[dim]{g['fat_g']:.0f}g[/dim]",
        )
        table.add_row(
            "[dim]DIFERENCIA[/dim]", "",
            f"[{diff_color}]{diff_cal:+.0f}[/{diff_color}]",
            f"[dim]{t['protein_g'] - g['protein_g']:+.0f}g[/dim]",
            f"[dim]{t['carbs_g'] - g['carbs_g']:+.0f}g[/dim]",
            f"[dim]{t['fat_g'] - g['fat_g']:+.0f}g[/dim]",
        )

    console.print(table)


@cli.command("peso")
@click.option("--kg", "-k", required=True, type=float, prompt="Peso en kg")
@click.option("--persona", "-p", default="ATM", show_default=True, help="ATM o IOB")
@click.option("--notas", "-n", default=None, help="Notas (ej: 'en ayunas')")
def peso(kg, persona, notas):
    """Registra el peso corporal."""
    from tracker.daily_log import DailyLog

    log = DailyLog()
    log.log_weight(kg, person=persona, notes=notas)
    log.close()
    console.print(f"[green]✅[/green] Peso registrado: [bold]{kg} kg[/bold] ({persona})"
                  + (f" — {notas}" if notas else ""))


@cli.command("graficas")
@click.option("--semana", "-s", default=None, help="Inicio de semana YYYY-MM-DD (default: esta semana)")
def graficas(semana):
    """Genera gráficas PNG de calorías, macros y peso."""
    from tracker.daily_log import DailyLog
    from visualizations.charts import NutritionCharts
    import yaml
    from datetime import timedelta

    if semana:
        week_start = date.fromisoformat(semana)
    else:
        today = date.today()
        week_start = today - timedelta(days=today.weekday())

    try:
        with open("config/diet_plan_example.yaml", encoding="utf-8") as f:
            plan = yaml.safe_load(f)
        targets = {k: plan["daily_targets"][k] for k in ("calories", "protein_g", "carbs_g", "fat_g")}
    except Exception:
        targets = {"calories": 2200, "protein_g": 165, "carbs_g": 220, "fat_g": 73}

    log = DailyLog()
    weekly = log.get_weekly_data(week_start)
    daily = log.get_daily_summary(date.today())
    weight_history = log.get_weight_history()
    log.close()

    charts = NutritionCharts()
    generated = []

    with console.status("[bold]Generando gráficas...", spinner="dots"):
        p = charts.weekly_calories_bar(weekly, targets, week_start)
        if p:
            generated.append(p)
        p = charts.macro_donut(daily["totals"], targets, date.today())
        if p:
            generated.append(p)
        p = charts.weight_trend(weight_history)
        if p:
            generated.append(p)

    for p in generated:
        console.print(f"[green]✅[/green] {p}")

    if not generated:
        console.print("[yellow]No hay datos suficientes para generar gráficas. Registra comidas primero.[/yellow]")


@cli.command("configurar-meta")
@click.option("--kcal", required=True, type=float, prompt="Calorías meta del día")
@click.option("--proteina", required=True, type=float, prompt="Proteína meta (g)")
@click.option("--carbs", required=True, type=float, prompt="Carbohidratos meta (g)")
@click.option("--grasas", required=True, type=float, prompt="Grasas meta (g)")
@click.option("--plan", default="Plan actual", help="Nombre del plan")
@click.option("--persona", default="ATM",
              type=click.Choice(["ATM", "IOB"], case_sensitive=False),
              help="Persona a quien pertenece la meta (default: ATM)")
def configurar_meta(kcal, proteina, carbs, grasas, plan, persona):
    """Establece las metas nutricionales diarias del tracker para hoy."""
    from tracker.daily_log import DailyLog

    log = DailyLog()
    log.set_daily_goal(kcal, proteina, carbs, grasas, plan, person=persona)
    log.close()
    console.print(f"[green]✅[/green] Meta configurada ({persona.upper()}): {kcal:.0f} kcal · P {proteina:.0f}g · C {carbs:.0f}g · G {grasas:.0f}g")


if __name__ == "__main__":
    from skills.token_tracker import BudgetExceeded
    try:
        cli()
    except BudgetExceeded as e:
        console.print(
            f"\n[red]💸 {e}[/red]\n"
            "[dim]Los archivos ya generados se conservaron. Para continuar desde donde se quedó: "
            "python main.py semana-completa --desde <recetas|prep|compras|sitio>. "
            "Para pasar el límite a propósito: NUTRI_SIN_LIMITE=1 delante del comando. "
            "Límites en config/user_profile.yaml → api_budget.[/dim]"
        )
        raise SystemExit(2)
