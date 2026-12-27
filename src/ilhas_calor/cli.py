from __future__ import annotations

import logging

import typer

from .config import Settings
from .dem import DemError, build_reference_dem
from .pipeline import BuildError, BuildOptions, build_snapshots

app = typer.Typer(
    name="ilhas",
    help="Ilhas de calor do Rio de Janeiro: pipeline IDW + lapse rate, API e mapa.",
    no_args_is_help=True,
)


def _configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    # httpx registra URLs completas em INFO; com tokens/chaves isso vazaria segredos.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


@app.command()
def dem(
    offline: bool = typer.Option(False, "--offline", help="Usa apenas tiles já baixados em data/raw/dem/skadi."),
) -> None:
    """Baixa os tiles SRTM/Skadi e gera data/reference/rio_dem_250m.npz."""
    _configure_logging()
    settings = Settings()
    try:
        reference = build_reference_dem(settings, spacing_m=250.0, offline=offline)
    except DemError as exc:
        typer.secho(f"Erro: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    typer.secho("DEM de referência gerado", fg=typer.colors.GREEN, bold=True)
    typer.echo(f"  Grade: {reference.elevation_m.shape[1]} × {reference.elevation_m.shape[0]} células de 250 m")
    typer.echo(
        f"  Elevação: {reference.elevation_m.min():.0f} m a {reference.elevation_m.max():.0f} m | "
        f"arquivo: {settings.dem_reference_file}"
    )


@app.command()
def build(
    offline: bool = typer.Option(False, "--offline", help="Usa apenas caches locais em data/raw, sem acessar a internet."),
    demo_sensors: bool | None = typer.Option(
        None,
        "--demo-sensors/--no-demo-sensors",
        help="Inclui (padrão) ou exclui os sensores sintéticos que completam a malha até 12 pontos no município.",
    ),
    grid_spacing_m: float = typer.Option(250.0, "--grid", min=50.0, max=2000.0, help="Espaçamento da grade IDW em metros."),
    power: float = typer.Option(2.0, "--power", min=0.5, max=6.0, help="Expoente p do IDW."),
    no_open_meteo: bool = typer.Option(False, "--no-open-meteo", help="Não consulta a referência horária do Open-Meteo."),
    no_cache: bool = typer.Option(False, "--no-cache", help="Ignora o cache TTL de METAR/REDEMET e força nova coleta."),
    lapse_rate_c_per_km: float | None = typer.Option(
        None, "--lapse-rate", min=0.0, max=12.0, help="Gradiente altimétrico Γ em °C/km (padrão 6,5)."
    ),
    no_lapse: bool = typer.Option(False, "--no-lapse", help="Desativa a correção altimétrica (Γ = 0)."),
    lapse_mode: str | None = typer.Option(
        None,
        "--lapse-mode",
        help=(
            "Modo do lapse: 'fixed' (padrão), 'regression' (empírico com salvaguardas) ou "
            "'sounding' (experimental: Γ da sondagem TEMP do Galeão, fallback fixo)."
        ),
    ),
) -> None:
    """Coleta os dados, interpola por IDW com correção altimétrica e gera os artefatos do mapa."""
    _configure_logging()
    settings = Settings()
    if no_lapse and lapse_rate_c_per_km is not None:
        typer.secho("Use apenas um de --no-lapse ou --lapse-rate.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2)
    effective_lapse = 0.0 if no_lapse else lapse_rate_c_per_km
    options = BuildOptions(
        offline=offline,
        demo_sensors=settings.demo_sensors if demo_sensors is None else demo_sensors,
        use_open_meteo=not no_open_meteo,
        force_refresh=no_cache,
        grid_spacing_m=grid_spacing_m,
        power=power,
        lapse_rate_c_per_km=effective_lapse,
        lapse_mode=lapse_mode,
    )
    try:
        manifest = build_snapshots(settings, options)
    except BuildError as exc:
        typer.secho(f"Erro: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:  # pragma: no cover - erro inesperado de rede/arquivo
        logging.getLogger(__name__).exception("Falha inesperada no build")
        typer.secho(f"Falha inesperada no build: {type(exc).__name__}: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    latest = manifest["snapshots"][-1]
    typer.secho("\nMapa atualizado com sucesso", fg=typer.colors.GREEN, bold=True)
    typer.echo(f"  Snapshots: {len(manifest['snapshots'])} (de {manifest['snapshots'][0]['label_time']} a {latest['label_time']})")
    typer.echo(
        f"  Último snapshot: {latest['label_date']} {latest['label_time']} — "
        f"{latest['city_real_station_count']} reais no município + {latest['border_station_count']} de borda + "
        f"{latest['demo_station_count']} demo = {latest['station_count']} pontos no IDW"
    )
    loo_mae = latest["validation"]["mae_c"]
    baseline_mae = latest["validation"].get("baseline_mae_c")
    loo_text = f"{loo_mae} °C (n={latest['validation']['n']})" if loo_mae is not None else "n/d"
    baseline_text = f" | IDW puro: {baseline_mae} °C" if baseline_mae is not None else ""
    typer.echo(
        f"  Superfície: {latest['surface_min_c']} °C a {latest['surface_max_c']} °C | "
        f"média da cidade: {latest['city_mean_c']} °C | LOO: {loo_text}{baseline_text}"
    )
    typer.echo(
        f"  Lapse: Γ = {latest['lapse_rate_c_per_km']} °C/km "
        f"(origem: {latest.get('lapse_source', manifest['elevation']['lapse_mode'])}; "
        f"modo: {manifest['elevation']['lapse_mode']}); "
        f"diagnóstico empírico: {latest['empirical_lapse_c_per_km']} °C/km"
    )
    sounding = manifest.get("context", {}).get("sounding")
    if sounding:
        typer.echo(
            f"  Sondagem Galeão ({sounding.get('valid_at')}): Γ = {sounding.get('lapse_c_per_km')} °C/km; "
            f"inversão: {'sim' if sounding.get('inversion') else 'não'}"
        )
    bulletins = manifest.get("context", {}).get("aerodrome_bulletins", {})
    if bulletins.get("aerodromes"):
        typer.echo(f"  Boletins de aeródromo (TAF/avisos): {len(bulletins['aerodromes'])} localidades via REDEMET")
    typer.echo(f"  Artefatos: {settings.processed_dir / 'manifest.json'}")
    for source in manifest["build"]["sources_status"]:
        message = f"  - {source.get('name')}: {source.get('mode', 'n/d')}"
        if source.get("stations_with_temperature") is not None:
            message += f", {source['stations_with_temperature']} estação(ões) com temperatura"
        typer.echo(message)
        if source.get("message"):
            typer.echo(f"      {source['message']}")
    if manifest["build"]["warnings"]:
        typer.secho("  Avisos:", fg=typer.colors.YELLOW)
        for warning in manifest["build"]["warnings"][:8]:
            typer.echo(f"    - {warning}")
    typer.echo("\nPróximo passo: `uv run ilhas serve` e abra http://127.0.0.1:8765")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Interface de rede."),
    port: int = typer.Option(8765, help="Porta HTTP."),
    reload: bool = typer.Option(False, "--reload", help="Recarrega o servidor ao editar o Python (desenvolvimento)."),
) -> None:
    """Sobe a API, o refresh automático e serve o build do frontend (web/dist)."""
    _configure_logging()
    import uvicorn

    settings = Settings()
    if not (settings.processed_dir / "manifest.json").exists():
        typer.secho(
            "Aviso: data/processed/manifest.json ainda não existe. Rode `uv run ilhas build` antes de abrir o mapa.",
            fg=typer.colors.YELLOW,
        )
    if settings.refresh_minutes > 0:
        typer.echo(f"Refresh automático: a cada {settings.refresh_minutes} min (ILHAS_REFRESH_MINUTES=0 desativa)")
    typer.echo(f"Servindo em http://{host}:{port}")
    uvicorn.run("ilhas_calor.api:app", host=host, port=port, reload=reload)


if __name__ == "__main__":
    app()
