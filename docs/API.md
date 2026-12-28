# API HTTP

A API é servida pelo FastAPI junto com o build estático do frontend (`web/dist`). Por padrão:
`http://127.0.0.1:8765` (ou `http://<ip-da-maquina>:8765` com `--host 0.0.0.0`). Documentação
interativa em `/docs` e OpenAPI em `/openapi.json`.

- Formato: JSON (`application/json`) e GeoJSON (`application/geo+json`).
- Cache: respostas de manifesto e snapshots usam `Cache-Control: no-cache` (o frontend controla
  a atualização pelo `generated_at`).
- CORS: apenas `http://localhost:5173` e `http://127.0.0.1:5173` por padrão, mais o que estiver
  em `ILHAS_CORS_ORIGINS` (separado por vírgula). O frontend servido pela própria API é
  same-origin e não depende de CORS.
- Escrita: não há endpoints de escrita; toda alteração de dados passa pelo `ilhas build`.

## Endpoints

### `GET /api/health`

Estado do serviço, versão, intervalo de refresh e build ativo.

```bash
curl -s http://127.0.0.1:8765/api/health
```

```json
{
  "status": "ok",
  "version": "0.1.0",
  "refresh_minutes": 20,
  "generated_at": "2026-12-27T23:47:57Z",
  "latest_snapshot_id": "20261227T2015",
  "refresh": {
    "enabled": true,
    "interval_minutes": 20,
    "in_progress": false,
    "last_attempt_at": "2026-12-28T00:08:01Z",
    "last_success_at": "2026-12-28T00:08:13Z",
    "last_duration_s": 12.4,
    "last_error": null,
    "last_snapshot_id": "20261227T2100"
  },
  "log_file": "data/logs/ilhas.log",
  "sensor_ingest": {
    "enabled": true,
    "auth": "shared",
    "stations_configured": [],
    "rate_limit_per_minute": 120,
    "max_future_minutes": 10
  }
}
```

- `generated_at` e `latest_snapshot_id` ficam `null` se o mapa ainda não foi gerado; nesse caso
  as demais rotas de dados respondem 503.
- `refresh` reflete o último ciclo do refresh automático no processo atual: `enabled`,
  `interval_minutes`, `in_progress`, `last_attempt_at`, `last_success_at` (preservado se uma
  tentativa posterior falhar), `last_duration_s`, `last_error` (mensagem redigida, sem segredos)
  e `last_snapshot_id`. Zera (`null`) ao reiniciar o servidor.
- `log_file` é o caminho do arquivo de log em uso ou `null` quando `ILHAS_LOG_FILE` está
  desativado. O arquivo em si não é exposto pela API; os logs ficam no servidor.
- `sensor_ingest` resume a ingestão HTTP de sensores: `enabled`, `auth`
  (`shared`, `per_station`, `shared+per_station` ou `disabled`), `stations_configured` (IDs do
  mapa `ILHAS_SENSOR_TOKENS`), `rate_limit_per_minute` e `max_future_minutes`. Tokens nunca
  aparecem.

### `GET /api/manifest`

Manifesto completo (`schema_version: 2`). É a fonte de verdade para faixas, cores, snapshots,
contagens, status das fontes e textos de método.

```bash
curl -s http://127.0.0.1:8765/api/manifest -o manifest.json
```

Blocos de topo:

| Campo | Conteúdo |
| --- | --- |
| `schema_version` | `2` (o frontend recusa versões anteriores e pede novo build). |
| `generated_at` | Instante UTC do build em ISO 8601 (`Z`). |
| `timezone` | `America/Sao_Paulo`. |
| `municipality` | `name`, `bounds_wgs84` `[oeste, sul, leste, norte]`, `center`. |
| `interpolation` | `method`, `name`, `power`, `grid_spacing_m`, `crs`, `min_stations_for_surface`, `bands_thresholds_c`, `clip`, `validation`, `covariate_mode`. |
| `elevation` | `enabled`, `source`, `url`, `attribution`, `tiles[]`, `reference_spacing_m`, `lapse_mode`, `default_lapse_rate_c_per_km`, `note`. |
| `anomaly` | `thresholds_c`, `bands[]`, `baseline`, `description`. |
| `landcover` | `available`, `source`, `attribution`, `channels[]`, `mapbiomas` (status/used), `uso_solo_2019` (available/year), `worldcover_2021` (year/agreement), `ndvi` (provider/window/scenes_used), `stats` (médias no município), `warnings[]`, `note`. |
| `covariate` | `mode`, `default`, `available`, `active_snapshots`, `total_snapshots`, `ridge_lambda`, `max_effect_c`, `smooth_radius_m`, `min_real_stations`, `note`. |
| `bands[]` | Faixas absolutas: `index`, `min_c`, `max_c`, `label`, `short`, `color`. |
| `snapshots[]` | Lista ordenada por horário; o último é o mais recente. |
| `latest_snapshot_id` | ID do snapshot mais recente. |
| `context` | `open_meteo` (status/horas), `metar_provider` (`REDEMET`, `Aviation Weather Center (NOAA)` ou `null`), `aerodrome_bulletins` (TAF/avisos/categoria por ICAO), `sounding` (sondagem TEMP do Galeão ou `null`), `diagnostics` (`available`, `night_cooling`, `note`) e `lst_validation` (resumo da validação Landsat ou `null`). |
| `sources[]` | Catálogo para o diálogo de fontes: `id`, `name`, `url`, `license`, `note`. |
| `build` | `mode`, `demo_sensors`, `force_refresh`, `cache_ttl_minutes`, `has_border_stations`, `sources_status[]`, `warnings[]`. |
| `disclaimer` | Texto de limitação exibido no diálogo. |

#### Objeto de snapshot

| Campo | Tipo | Descrição |
| --- | --- | --- |
| `id` | string | `YYYYMMDDTHHMM` no fuso local. |
| `reference_time` / `reference_time_utc` | ISO 8601 | Horário de referência local (com offset) e UTC. |
| `label_time` / `label_date` | string | Rótulos prontos (`17:15`, `27/12/2026`). |
| `is_latest_public` | bool | Verdadeiro no último snapshot do conjunto. |
| `station_count` | int | Total de pontos usados no IDW (município + borda + demo). |
| `real_station_count` | int | Total de observações reais (município + borda). |
| `city_real_station_count` | int | Estações reais dentro do município. |
| `border_station_count` | int | Estações reais de apoio fora do município. |
| `demo_station_count` | int | Sensores sintéticos usados. |
| `city_total_station_count` | int | `city_real_station_count + demo_station_count` (pontos no município). |
| `source_counts` | objeto | Contagem por `alerta_rio`, `metar`, `inmet`, `sensor`, `demo`. |
| `station_min_c`, `station_max_c` | number | Extremos observados no município. |
| `surface_min_c`, `surface_max_c` | number | Extremos da superfície interpolada dentro do limite. |
| `city_mean_c` | number | Média ponderada pela área municipal (base da anomalia). |
| `anomaly_min_c`, `anomaly_max_c` | number | Extremos da anomalia. |
| `band_area_km2` | objeto | Área por índice de faixa absoluta presente. |
| `anomaly_area_km2` | objeto | Área por índice de faixa de anomalia presente. |
| `validation` | objeto | `n`, `mae_c`, `rmse_c`, `bias_c`, `max_abs_error_c`, `baseline_mae_c`, `elevation_adjusted`, `elevation_only_mae_c`, `covariate_mae_c`, `covariate_adjusted`. Com covariável ativa, `mae_c` é o LOO dela. |
| `covariate` | objeto \| null | Modo, `active`, `reason` do fallback, `n_real`, `n_city_real`, `terms[]` (`name`, `label`, `coef_per_unit`, `coef_std`, `mean`, `std`), `r2`, `loo_mae_c`, `elevation_only_mae_c`, `pure_idw_mae_c`, `effect_min_c`, `effect_max_c`, `effect_clipped`. |
| `diagnostics` | objeto \| null | Resumo do diagnóstico: `correlations` (Pearson, Spearman, parcial controlando altitude, `n_bairros`), `strata` (high_urban, low_urban, high_tree, low_tree) e `bairros_count`. `null` sem cobertura da terra. |
| `bairros_url` | string \| null | Caminho relativo do `bairros.json` deste snapshot. |
| `lapse_rate_c_per_km` | number | Γ aplicado no snapshot. |
| `lapse_source` | string | Origem do Γ: `fixed`, `regression`, `sounding` (experimental) ou `disabled`. |
| `empirical_lapse_c_per_km` | number \| null | Γ estimado por regressão (diagnóstico). |
| `elevation_adjusted` | bool | Se o lapse foi aplicado. |
| `max_lag_minutes` | int | Maior defasagem entre leitura e referência. |
| `max_distance_km`, `mean_distance_km` | number | Distância de células do município à estação mais próxima. |
| `model_reference_c`, `model_reference_hour` | number \| null, ISO | Referência Open-Meteo para o Centro (fora do IDW). |
| `warnings[]` | string[] | Avisos do snapshot (demo, meta de pontos, cobertura, defasagem). |
| `surface_url`, `anomaly_surface_url`, `stations_url` | string | Caminhos relativos à raiz da API. |

### `GET /api/snapshots/{id}/surface.geojson`

Faixas absolutas recortadas pelo limite municipal.

```bash
curl -s http://127.0.0.1:8765/api/snapshots/20261227T1715/surface.geojson
```

```json
{
  "type": "FeatureCollection",
  "snapshot_id": "20261227T1715",
  "reference_time": "2026-12-27T17:15:00-03:00",
  "mode": "absolute",
  "unit": "°C",
  "features": [
    {
      "type": "Feature",
      "properties": {
        "band": 5,
        "label": "30–32 °C",
        "short": "30–32",
        "min_c": 30.0,
        "max_c": 32.0,
        "color": "#ffb020",
        "area_km2": 489.35
      },
      "geometry": { "type": "Polygon", "coordinates": [[[ -43.4, -22.9 ], "..."]] }
    }
  ]
}
```

- Apenas faixas presentes no snapshot aparecem; `band` é o índice em `manifest.bands`.
- A soma de `area_km2` cobre o município (diferença < 2% por simplificação).

### `GET /api/snapshots/{id}/surface-anomaly.geojson`

Mesma estrutura, com `mode: "anomaly"` e índices em `manifest.anomaly.bands` (8 faixas de 1 °C).
O campo `label` já vem com sinal (ex.: `+1 a +2 °C`, `−3 a −2 °C`).

```bash
curl -s http://127.0.0.1:8765/api/snapshots/20261227T1715/surface-anomaly.geojson
```

### `GET /api/snapshots/{id}/stations.geojson`

Pontos usados naquele snapshot (município, borda e demonstração).

```bash
curl -s http://127.0.0.1:8765/api/snapshots/20261227T1715/stations.geojson
```

Propriedades por feição:

| Campo | Descrição |
| --- | --- |
| `id`, `name`, `operator_id` | Identificadores internos, nome exibido e código na fonte. |
| `source` | `alerta_rio`, `metar`, `inmet`, `sensor` ou `demo`. |
| `source_label` | Rótulo curto exibido (ex.: `METAR · SBGL`, `Alerta Rio`). |
| `provider` | Para METAR: `REDEMET` ou `Aviation Weather Center (NOAA)`. |
| `role` | `city` (município) ou `border` (apoio fora do município). |
| `is_demo` | `true` para sensores sintéticos. |
| `temperature_c` | Temperatura observada/gerada em °C. |
| `anomaly_c` | `temperature_c − city_mean_c`. |
| `humidity_pct`, `humidity_estimated` | Umidade relativa; `humidity_estimated=true` quando calculada de T/Td de METAR (1 °C de resolução). |
| `dewpoint_c`, `pressure_hpa` | Ponto de orvalho (°C) e QNH (hPa) do METAR; `null` quando não disponível. |
| `wind_dir_deg`, `wind_speed_kmh`, `visibility_m`, `weather` | Vento (direção e km/h), visibilidade (m; 10000 para CAVOK) e tempo significativo (ex.: `-TSRA`). |
| `elevation_m` | Altitude amostrada no DEM. |
| `observed_at`, `observed_at_utc` | Horário da leitura (local com offset e UTC). |
| `lag_minutes` | Defasagem inteira em minutos até o horário de referência. |
| `neighborhood` | Bairro obtido por interseção espacial. |
| `description` | Texto de apoio (ex.: aviso de sensor sintético ou aeródromo). |
| `taf_max_c`, `taf_max_at`, `taf_min_c`, `taf_min_at`, `taf_valid_to` | Previsão TAF vigente para estações METAR (UTC em ISO 8601); **previsão, não medição**; `null` sem REDEMET. |
| `aerodrome_category`, `aerodrome_weather`, `aerodrome_warnings` | Categoria operacional (`g`/`y`/`r`), tempo significativo e avisos de aeródromo (lista). |

#### Contexto de aeródromos e sondagem

```json
{
  "aerodrome_bulletins": {
    "provider": "REDEMET",
    "aerodromes": {
      "SBJR": {
        "icao": "SBJR",
        "name": "Aeroporto de Jacarepaguá",
        "category": "g",
        "taf": {
          "valid_from": "2026-12-27T18:00:00Z",
          "valid_to": "2026-12-28T06:00:00Z",
          "max_c": 40.0,
          "max_at": "2026-12-27T18:00:00Z",
          "min_c": 29.0,
          "min_at": "2026-12-28T00:00:00Z"
        },
        "warnings": []
      }
    }
  },
  "sounding": {
    "station": "83746",
    "station_name": "Galeão — Aeroporto Internacional",
    "valid_at": "2026-12-27T12:00:00Z",
    "surface_temperature_c": 33.8,
    "surface_pressure_hpa": 1009.0,
    "lapse_c_per_km": 5.58,
    "lapse_r2": 0.968,
    "inversion": false,
    "inversion_depth_m": null,
    "levels": [
      { "pressure_hpa": 1009.0, "height_m": 9.0, "temperature_c": 33.8, "dewpoint_c": 21.8, "kind": "surface" }
    ]
  }
}
```

`context.sounding` é `null` sem chave REDEMET/cache; `aerodrome_bulletins.aerodromes` fica `{}`.
O Γ da sondagem só é aplicado no modo `sounding` (experimental) para snapshots entre `valid_at` e
12 h depois; nos demais modos é apenas diagnóstico.

### `GET /api/snapshots/{id}/bairros.json`

Diagnóstico descritivo por bairro para o snapshot (`application/json`, `no-cache`). Só existe
quando o build tinha `data/reference/rio_cobertura_250m.npz`; caso contrário, a rota responde
404 e `snapshot.bairros_url` é `null`.

```bash
curl -s http://127.0.0.1:8765/api/snapshots/20261227T1900/bairros.json
```

| Campo | Conteúdo |
| --- | --- |
| `snapshot_id`, `reference_time`, `reference_time_utc`, `label_time`, `label_date` | Identificação do horário. |
| `city_mean_c` | Média da cidade usada como base da anomalia. |
| `correlations` | `n_bairros`, `min_area_km2`, `pearson` e `spearman` (`urban`, `tree`, `ndvi`, `elevation`), `partial_controlling_elevation` (`urban`, `tree`, `ndvi`) e `note`. |
| `strata` | `high_urban`, `low_urban`, `high_tree`, `low_tree`: `label`, `area_km2`, `mean_anomaly_c`, `mean_temp_c`, `n_cells`. |
| `bairros[]` | `name`, `region`, `admin_region`, `area_km2`, `cell_count`, `mean_temp_c`, `mean_anomaly_c`, `min_anomaly_c`, `max_anomaly_c`, `mean_elevation_m`, `urban_fraction`, `tree_fraction`, `herbaceous_fraction`, `water_fraction`, `ndvi_mean`, `ndvi_valid_fraction`, `wc_built_fraction`, `wc_tree_fraction`. |

As correlações são descritivas (sem p-valor) e os bairros não são amostras independentes. O
resfriamento relativo tarde→noite fica em `manifest.context.diagnostics.night_cooling`:

```json
{
  "available": true,
  "date": "2026-12-27",
  "afternoon_hours": ["16:00", "17:00"],
  "night_hours": ["21:00", "22:00"],
  "by_bairro": {
    "Irajá": {
      "afternoon_anomaly_c": 2.1,
      "night_anomaly_c": 0.9,
      "anomaly_drop_c": 1.2,
      "afternoon_temp_c": 33.4,
      "night_temp_c": 27.1,
      "temp_drop_c": 6.3
    }
  }
}
```

`anomaly_drop_c` positivo indica que o bairro perde mais anomalia à noite (resfria
relativamente mais rápido). Sem snapshots nas duas janelas no mesmo dia, `available` é `false`
e `reason` explica o motivo.

### `GET /api/bairros.geojson` e `GET /api/municipio.geojson`

Limites simplificados (WGS84) usados nas camadas de referência do mapa. `bairros.geojson` traz
`nome`, `regiao_adm` e `rp` por feição.

### `GET /docs` e `GET /openapi.json`

Swagger UI e esquema OpenAPI gerados pelo FastAPI. As rotas de dados aparecem sem schema
detalhado de resposta; este documento descreve o contrato efetivo.

### Frontend estático

Se `web/dist/index.html` existir, a API monta `StaticFiles` na raiz (`/`) e serve HTML, JS, CSS,
worker do MapLibre e `favicon.svg`. Sem build do frontend, `GET /` retorna um JSON indicando
como compilar.

### `POST /api/sensors/observations`

Recebe **uma leitura de sensor próprio** e a acrescenta a `data/sensors.csv` (o mesmo arquivo
da importação manual), de forma atômica e idempotente. É a única rota de escrita da API; as
demais continuam `GET` e o CORS permite apenas `GET` (o sensor/script não é afetado por CORS).

**Autenticação:** header `X-Sensor-Token: <token>` ou `Authorization: Bearer <token>`.
Configure `ILHAS_SENSOR_TOKEN` (compartilhado) e/ou `ILHAS_SENSOR_TOKENS`
(`estacao:token,estacao2:token2`). Sem token configurado a rota responde `503`.

```bash
# o token vem do .env do servidor; nunca o coloque em logs/commits
curl -sS -X POST http://127.0.0.1:8765/api/sensors/observations \
  -H "Content-Type: application/json" \
  -H "X-Sensor-Token: $ILHAS_SENSOR_TOKEN" \
  -d '{
    "station_id": "esp32-01",
    "name": "ESP32 fake (teste USB)",
    "latitude": -22.9068,
    "longitude": -43.1729,
    "observed_at": "2026-12-28T23:05:54Z",
    "temperature_c": 31.0,
    "humidity_pct": 62.0
  }'
```

| Campo | Obrigatório | Regra |
| --- | --- | --- |
| `station_id` | sim | 1–64 caracteres, `^[A-Za-z0-9][A-Za-z0-9._-]*$`; vira `sensor:<station_id>` internamente. |
| `name` | não | Até 120 caracteres; padrão = `station_id`. |
| `latitude` / `longitude` | sim | WGS84, `-90..90` / `-180..180`. |
| `observed_at` | sim | ISO 8601 com offset ou sem offset (`America/Sao_Paulo`); até +10 min no futuro. |
| `temperature_c` | sim | `-10..55` °C. |
| `humidity_pct` | não | `0..100` ou `null`. |

Campos extras são rejeitados (`extra="forbid"`).

Resposta (`201` em criação/atualização, `200` em duplicata idêntica):

```json
{
  "status": "created",
  "station_id": "esp32-01",
  "observed_at": "2026-12-28T23:05:54Z",
  "temperature_c": 31.0,
  "humidity_pct": 62.0,
  "duplicate": false
}
```

| HTTP | Significado |
| --- | --- |
| `201` | `status: created` (linha nova) ou `status: updated` (mesma estação/instante com valores diferentes; o último vence). |
| `200` | `status: duplicate` — payload idêntico já existia; nada é escrito. |
| `401` | Token ausente, formato inválido ou não autorizado para a estação. |
| `409` | `data/sensors.csv` existente com cabeçalho inválido. |
| `422` | Leitura inválida (regras acima, inclusive `observed_at` futuro). |
| `429` | Limite por minuto excedido (`ILHAS_SENSOR_RATE_LIMIT`, padrão 120 por estação+token); header `Retry-After`. |
| `503` | Ingestão desativada (nenhum token configurado). |

A leitura entra no próximo build (manual ou refresh de 20 min) e segue as mesmas regras de
tempo/QC dos sensores do CSV: horário de referência mais próximo em ±8 min, mínimo de 3
estações reais no município, papel de estação real no IDW e no LOO. O token nunca é gravado em
logs, respostas ou histórico (redaction). Detalhes, firmware ESP32 e ponte USB em
[SENSORES.md](SENSORES.md#8-ingestão-http-de-sensores).

## Erros

| HTTP | `detail` | Quando |
| --- | --- | --- |
| `503` | `Mapa ainda não foi gerado. Execute \`uv run ilhas build\` e recarregue a página.` | Manifesto ausente (primeiro deploy ou troca atômica em andamento). |
| `404` | `Artefato não encontrado.` | `snapshot_id` fora do padrão `YYYYMMDDTHHMM` ou `artifact` fora de `surface.geojson`, `surface-anomaly.geojson` e `stations.geojson`. |
| `404` | `Snapshot não encontrado.` | ID válido em formato, mas ausente do manifesto atual, ou arquivo não existe. |

IDs e nomes de artefatos são validados contra o manifesto e uma lista fechada; não há acesso a
caminhos arbitrários.

## Versionamento do contrato

- `schema_version` no manifesto é incrementado em mudanças incompatíveis. A versão atual é
  **2** (inclui `elevation`, `anomaly`, `anomaly_surface_url` e os novos campos de snapshot).
- O frontend exige `schema_version >= 2`; manifestos antigos geram uma tela de erro pedindo
  `uv run ilhas build`.
- Campos novos devem ser aditivos dentro da mesma versão; remoções ou mudança de significado
  exigem nova versão e atualização deste documento.

## Exemplo mínimo em JavaScript

```js
const base = "http://127.0.0.1:8765";

const manifest = await (await fetch(`${base}/api/manifest`)).json();
const latest = manifest.snapshots.at(-1);

const [absolute, anomaly, stations] = await Promise.all([
  fetch(`${base}/api/${latest.surface_url}`).then((r) => r.json()),
  fetch(`${base}/api/${latest.anomaly_surface_url}`).then((r) => r.json()),
  fetch(`${base}/api/${latest.stations_url}`).then((r) => r.json()),
]);

console.log(latest.label_time, latest.city_mean_c, absolute.features.length, anomaly.features.length, stations.features.length);
```
