from __future__ import annotations

import logging
import os
from datetime import UTC, datetime

import typer

from .config import NDVI_DEFAULT_SCENES, Settings
from .dem import DemError, build_reference_dem
from .landcover import LandcoverError, build_reference_landcover
from .logging_setup import configure_logging
from .lst import LstError, build_lst
from .pipeline import BuildError, BuildOptions, build_snapshots

app = typer.Typer(
    name="ilhas",
    help="Ilhas de calor do Rio de Janeiro: pipeline IDW + lapse rate, API e mapa.",
    no_args_is_help=True,
)


def _configure_logging(settings: Settings, *, debug: bool = False) -> dict:
    """Console + arquivo rotativo (data/logs/ilhas.log), com redaction de segredos."""
    return configure_logging(settings, debug=debug)


@app.command()
def dem(
    offline: bool = typer.Option(False, "--offline", help="Usa apenas tiles já baixados em data/raw/dem/skadi."),
    debug: bool = typer.Option(False, "--debug", help="Ativa logs em nível DEBUG (sem logar URLs com segredos)."),
) -> None:
    """Baixa os tiles SRTM/Skadi e gera data/reference/rio_dem_250m.npz."""
    settings = Settings()
    _configure_logging(settings, debug=debug)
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
def cobertura(
    offline: bool = typer.Option(False, "--offline", help="Usa apenas caches em data/raw/cobertura, sem acessar a internet."),
    ndvi_scenes: int = typer.Option(
        NDVI_DEFAULT_SCENES,
        "--ndvi-scenes",
        min=1,
        max=24,
        help="Número máximo de cenas Sentinel-2 L2A usadas na mediana do NDVI.",
    ),
    debug: bool = typer.Option(False, "--debug", help="Ativa logs em nível DEBUG (sem logar URLs com segredos)."),
) -> None:
    """Gera data/reference/rio_cobertura_250m.npz (uso do solo, WorldCover e NDVI)."""
    settings = Settings()
    _configure_logging(settings, debug=debug)
    try:
        reference = build_reference_landcover(settings, offline=offline, max_ndvi_scenes=ndvi_scenes)
    except LandcoverError as exc:
        typer.secho(f"Erro: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    meta = reference.metadata
    typer.secho("Cobertura de referência gerada", fg=typer.colors.GREEN, bold=True)
    typer.echo(f"  Grade: {reference.channels['urban_fraction'].shape[1]} × {reference.channels['urban_fraction'].shape[0]} células de 250 m")
    typer.echo(f"  Fonte principal: {meta.get('source')}")
    mapbiomas = meta.get("sources", {}).get("mapbiomas", {})
    typer.echo(f"  MapBiomas (sonda): {mapbiomas.get('status')} — não usado")
    stats = meta.get("stats", {})
    typer.echo(
        "  Médias no município: "
        f"urbano {stats.get('inside_urban_fraction_mean')} · "
        f"arbóreo {stats.get('inside_tree_fraction_mean')} · "
        f"NDVI {stats.get('inside_ndvi_mean')}"
    )
    agreement = meta.get("sources", {}).get("worldcover_2021", {}).get("agreement", {})
    typer.echo(
        f"  WorldCover 2021 (conferência): r urbano={agreement.get('urban_vs_worldcover_built_r')} · "
        f"r arbóreo={agreement.get('tree_vs_worldcover_tree_r')}"
    )
    ndvi = meta.get("sources", {}).get("ndvi", {})
    typer.echo(f"  NDVI: {ndvi.get('scenes_used', 0)} cena(s) Sentinel-2 L2A · janela {ndvi.get('window')}")
    typer.echo(f"  Arquivo: {settings.landcover_reference_file}")
    for warning in meta.get("warnings", []):
        typer.secho(f"  Aviso: {warning}", fg=typer.colors.YELLOW)


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).replace(tzinfo=UTC)
    except ValueError as exc:
        raise typer.BadParameter("Use o formato AAAA-MM-DD.") from exc


@app.command()
def lst(
    offline: bool = typer.Option(False, "--offline", help="Reutiliza a cena LST já baixada em data/raw/lst."),
    start: str | None = typer.Option(None, "--start", help="Data inicial da busca (AAAA-MM-DD); padrão: 2 anos atrás."),
    end: str | None = typer.Option(None, "--end", help="Data final da busca (AAAA-MM-DD); padrão: hoje."),
    debug: bool = typer.Option(False, "--debug", help="Ativa logs em nível DEBUG (sem logar URLs com segredos)."),
) -> None:
    """Valida o padrão espacial do mapa com LST do Landsat 8/9 (não entra no IDW)."""
    settings = Settings()
    _configure_logging(settings, debug=debug)
    try:
        reference, validation = build_lst(
            settings, offline=offline, start=_parse_date(start), end=_parse_date(end)
        )
    except LstError as exc:
        typer.secho(f"Erro: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    meta = reference.metadata
    corr = validation.get("bairro_correlations", {})
    partial = validation.get("bairro_partial_elevation", {})
    grid_corr = validation.get("grid_correlations", {})
    contrast = validation.get("contrast", {})
    typer.secho("Validação com LST concluída", fg=typer.colors.GREEN, bold=True)
    typer.echo(
        f"  Cena: {meta.get('scene_id')} ({meta.get('scene_datetime_utc')}, nuvens {meta.get('cloud_cover')}%) · "
        f"células válidas no município: {meta.get('valid_cell_fraction')}"
    )
    typer.echo(
        f"  Snapshot do ar comparado: {validation.get('air_snapshot_date')} {validation.get('air_snapshot_label')} "
        f"(passagem ~{meta.get('overpass_local_time')} local; diferença {validation.get('max_abs_time_difference_minutes')} min)"
    )
    typer.echo(
        f"  Bairros (n={validation.get('n_bairros')}): LST × ar Spearman {corr.get('lst_vs_air_spearman')} · "
        f"Pearson {corr.get('lst_vs_air_pearson')} · parcial (altitude) {partial.get('lst_vs_air_given_elevation')}"
    )
    typer.echo(
        f"  Bairros: LST × urbano {corr.get('lst_vs_urban_spearman')} · LST × arbóreo {corr.get('lst_vs_tree_spearman')} · "
        f"LST × NDVI {corr.get('lst_vs_ndvi_spearman')}"
    )
    typer.echo(
        f"  Grade (n={grid_corr.get('n_cells')} células): LST × urbano {grid_corr.get('lst_vs_urban_spearman')} · "
        f"LST × arbóreo {grid_corr.get('lst_vs_tree_spearman')} · LST × NDVI {grid_corr.get('lst_vs_ndvi_spearman')}"
    )
    typer.echo(
        f"  Extremos (10 bairros): LST média nos 10 mais quentes no ar {contrast.get('hot_air_mean_lst_anomaly_c')} °C vs "
        f"{contrast.get('cool_air_mean_lst_anomaly_c')} °C nos 10 mais frios"
    )
    typer.echo(f"  Referência: {settings.lst_reference_file}")
    typer.echo(f"  Validação: {settings.lst_validation_file}")
    typer.echo("  Próximo passo: `uv run ilhas build` para incluir o cartão de validação no manifesto.")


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
    covariate: str | None = typer.Option(
        None,
        "--covariate",
        help=(
            "Covariável experimental na interpolação: 'off' (padrão), 'urban', 'ndvi' ou 'both'. "
            "Usa cobertura da terra/NDVI em buffer de 500 m e cai no modelo apenas com altitude "
            "quando não há estações suficientes ou o sinal é incoerente."
        ),
    ),
    debug: bool = typer.Option(False, "--debug", help="Ativa logs em nível DEBUG (sem logar URLs com segredos)."),
) -> None:
    """Coleta os dados, interpola por IDW com correção altimétrica e gera os artefatos do mapa."""
    settings = Settings()
    _configure_logging(settings, debug=debug)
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
        covariate_mode=covariate,
    )
    try:
        manifest = build_snapshots(settings, options)
    except BuildError as exc:
        logging.getLogger(__name__).error("Build falhou: %s", exc)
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
    landcover = manifest.get("landcover") or {}
    if landcover.get("available"):
        stats = landcover.get("stats") or {}
        typer.echo(
            f"  Cobertura da terra ({landcover.get('source')}): urbano {stats.get('inside_urban_fraction_mean')} · "
            f"arbóreo {stats.get('inside_tree_fraction_mean')} · NDVI {stats.get('inside_ndvi_mean')}"
        )
    diagnostics = (latest.get("diagnostics") or {}) if latest else {}
    correlations = (diagnostics.get("correlations") or {}).get("pearson") or {}
    if correlations:
        typer.echo(
            "  Diagnóstico por bairro (r de Pearson com a anomalia): "
            f"urbano {correlations.get('urban')} · arbóreo {correlations.get('tree')} · "
            f"NDVI {correlations.get('ndvi')} (n={diagnostics['correlations'].get('n_bairros')} bairros)"
        )
    covariate = manifest.get("covariate") or {}
    if covariate.get("mode", "off") != "off":
        active = covariate.get("active_snapshots", 0)
        typer.echo(
            f"  Covariável ({covariate.get('mode')}): ativa em {active}/{covariate.get('total_snapshots')} snapshot(s)"
        )
        if not (latest.get("covariate") or {}).get("active"):
            reason = (latest.get("covariate") or {}).get("reason")
            if reason:
                typer.echo(f"      Último snapshot em fallback: {reason}")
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
    debug: bool = typer.Option(False, "--debug", help="Ativa logs em nível DEBUG (sem logar URLs com segredos)."),
) -> None:
    """Sobe a API, o refresh automático e serve o build do frontend (web/dist)."""
    import uvicorn

    settings = Settings()
    log_info = _configure_logging(settings, debug=debug)
    if not (settings.processed_dir / "manifest.json").exists():
        typer.secho(
            "Aviso: data/processed/manifest.json ainda não existe. Rode `uv run ilhas build` antes de abrir o mapa.",
            fg=typer.colors.YELLOW,
        )
    if settings.refresh_minutes > 0:
        typer.echo(f"Refresh automático: a cada {settings.refresh_minutes} min (ILHAS_REFRESH_MINUTES=0 desativa)")
    log_target = (
        f"arquivo {log_info['file']} (rotação {log_info['max_mb']} MB × {log_info['backups']})"
        if log_info["file"]
        else "somente console"
    )
    typer.echo(f"Logs: nível {log_info['level']} · {log_target}")
    typer.echo(f"Servindo em http://{host}:{port}")
    if reload:
        # O subprocesso do reload importa a API em um processo novo; ele reconfigura os logs ao importar.
        os.environ["ILHAS_CONFIGURE_LOGGING"] = "1"
    uvicorn.run(
        "ilhas_calor.api:app",
        host=host,
        port=port,
        reload=reload,
        log_config=None,
        log_level=str(log_info["level"]).lower(),
    )


if __name__ == "__main__":
    app()
