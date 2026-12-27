# Arquitetura

Este documento descreve como o mapa de ilhas de calor do Rio de Janeiro é organizado: fontes,
pipeline, artefatos, API, frontend e decisões de projeto. Para o detalhamento científico, veja
[METODOLOGIA.md](METODOLOGIA.md); para implantação e rotinas, [OPERACAO.md](OPERACAO.md); para
os endpoints, [API.md](API.md).

## Visão geral

```text
┌──────────────────────────── Fontes externas e locais ────────────────────────────┐
│ Alerta Rio (HTML 15 min) │ METAR/SPECI: REDEMET → fallback NOAA │ INMET (token)   │
│ data.rio/ArcGIS (limites)│ Open-Meteo (referência de modelo)   │ CSV de sensores │
│ SRTM/Skadi (tiles HGT)   │                                        │                 │
└───────────────┬───────────────────────────────────────────────────┬──────────────┘
                │ conectores + cache bruto em data/raw              │
                ▼                                                   ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│ Pipeline Python (`ilhas build`)                                                  │
│ 1. coleta/cache → 2. sincronização temporal + QC → 3. DEM + lapse rate            │
│ 4. IDW vetorizado → 5. contornos e recorte municipal → 6. anomalia → 7. manifesto │
│ 8. troca atômica de data/processed (lock entre processos)                        │
└───────────────────────────────────┬──────────────────────────────────────────────┘
                                    ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│ data/processed/  (manifest.json schema 2 + snapshots/{id}/{surface,surface-anomaly,│
│ stations}.geojson + bairros.geojson + municipio.geojson)                         │
└───────────────────────────────────┬──────────────────────────────────────────────┘
                                    ▼
┌──────────────────────────── FastAPI (`ilhas serve`) ─────────────────────────────┐
│ /api/* (manifesto, GeoJSONs, health) + web/dist estático + refresh a cada 20 min  │
└───────────────────────────────────┬──────────────────────────────────────────────┘
                                    ▼
┌──────────────────────── Frontend Vite + TypeScript ──────────────────────────────┐
│ MapLibre GL JS (fundo CARTO Dark Matter) · painel · linha do tempo · modos        │
│ absoluto/anomalia · legenda · popups · polling do manifesto a cada 5 min          │
└──────────────────────────────────────────────────────────────────────────────────┘
```

Princípios:

- **Artefatos estáticos como fonte de verdade do frontend.** O servidor não recalcula IDW por
  requisição; ele serve o que o build gravou. O `manifest.json` descreve tudo o que a interface
  precisa (faixas, cores, contagens, status, URLs).
- **Nada de dados sintéticos disfarçados.** Sensores de demonstração têm `is_demo=true` na
  estação, contagem própria no manifesto, aviso no painel e parágrafo no popup. Eles só
  completam a malha até 12 pontos **no município** e nunca criam um snapshot sozinhos.
- **Segredos fora do build.** `INMET_TOKEN` e `REDEMET_API_KEY` são lidos do ambiente/`.env`,
  usados apenas em memória e nunca gravados em cache, manifesto, GeoJSON ou logs.
- **Degradação graciosa.** Sem chave REDEMET o METAR vem da NOAA; sem DEM o build falha com
  instrução clara (ou roda com Γ = 0); sem CDN do mapa base o mapa continua funcional sobre
  fundo escuro; se o build falhar, o conjunto anterior permanece publicado.

## Componentes do backend

| Módulo | Responsabilidade |
| --- | --- |
| `ilhas_calor/config.py` | `Settings` (pydantic-settings), limiares e paletas das faixas absolutas e de anomalia, tiles SRTM e atribuições. |
| `ilhas_calor/cli.py` | Comandos `ilhas dem`, `ilhas build` e `ilhas serve`; configura logging e silencia `httpx`/`httpcore` para não vazar URLs com segredos. |
| `ilhas_calor/pipeline.py` | Orquestra fontes, sincronização, preenchimento de demonstração, troca atômica, geração das superfícies e do manifesto. |
| `ilhas_calor/dem.py` | Download e leitura dos tiles HGT, amostragem bilinear, geração do raster de referência de 250 m e reamostragem para a grade do IDW. |
| `ilhas_calor/geo.py` | Limite municipal, bairros, projeções (`EPSG:4326` ↔ `EPSG:31983`), grade regular e índice espacial de bairros. |
| `ilhas_calor/models.py` | `Station`, `Observation` e serialização das propriedades das estações no GeoJSON. |
| `ilhas_calor/timeutil.py` | Fuso `America/Sao_Paulo`, UTC, IDs de snapshot (`YYYYMMDDTHHMM`), arredondamento de horários. |
| `ilhas_calor/processing/idw.py` | IDW vetorizado, LOO clássico, LOO com lapse e distância até a estação mais próxima (`cKDTree`). |
| `ilhas_calor/processing/contours.py` | Conversão de grade → faixas vetoriais com `contourpy`, recorte com `shapely`, simplificação e GeoJSON. |
| `ilhas_calor/processing/qc.py` | Filtro de temperaturas finitas e plausíveis (−10 °C a 55 °C). |
| `ilhas_calor/sources/alerta.py` | Coleta e parsing das páginas de 15 min do Alerta Rio; cache por dia/estação em `data/raw/alerta`. |
| `ilhas_calor/sources/redemet.py` | METAR/SPECI (REDEMET oficial com chave; fallback NOAA) com Td, QNH, vento, visibilidade e tempo; TAF/avisos/categoria via `/aerodromos/status/localidades/...`; parsing de TAF (TX/TN, validade) e cache com TTL. |
| `ilhas_calor/sources/temp_sounding.py` | Sondagem TEMP do Galeão (83746) via REDEMET: decodificação TTAA/TTBB (FM 35), perfil vertical, Γ superfície–850 hPa e inversão nos primeiros 600 m; cache de 6 h. |
| `ilhas_calor/sources/inmet.py` | Catálogo versionado e coleta autenticada (`TEM_INS`, UTC → local) das 6 estações (4 no município + 2 de borda). |
| `ilhas_calor/sources/sensors.py` | Importação do CSV de sensores próprios; validação, deduplicação e normalização de fuso. |
| `ilhas_calor/sources/demo_sensors.py` | 7 sensores sintéticos com curva diurna determinística; usados apenas para demonstração. |
| `ilhas_calor/sources/open_meteo.py` | Série horária do modelo para o Centro; referência absoluta, fora do IDW. |
| `ilhas_calor/sources/stations.py` | Cadastros versionados das estações (Alerta, INMET, METAR) e rótulos de fonte. |
| `ilhas_calor/api.py` | FastAPI, CORS, validação de IDs/artefatos, montagem do `web/dist` e refresh em background. |

## Fluxo de dados

1. **Coleta**
   - Alerta Rio: 8 páginas meteorológicas (`1, 11, 16, 19, 20, 22, 28, 32`); apenas as que
     publicam temperatura geram observações (5 na captura de referência).
   - METAR/SPECI: REDEMET quando `REDEMET_API_KEY` está definido; se não houver chave ou a
     chamada falhar, NOAA Aviation Weather Center. O provedor efetivo vai para
     `manifest.context.metar_provider` e para `build.sources_status`.
   - Boletins de aeródromo: com a mesma chave REDEMET, uma chamada a
     `/aerodromos/status/localidades/{5 ICAOs}` retorna TAF (TX/TN), avisos, categoria e
     coordenadas oficiais; o resultado vai para `manifest.context.aerodrome_bulletins` e os
     campos de previsão são anexados às estações METAR.
   - Sondagem TEMP: com a chave REDEMET, `/mensagens/temp` do Galeão (83746) é decodificada
     (TTAA/TTBB) em `context.sounding`; sem chave, fica ausente e o modo `sounding` cai no Γ fixo.
   - INMET: ignora sem token; com token consulta os 6 códigos catalogados.
   - CSV próprio em `data/sensors.csv` e Open-Meteo para referência do Centro.
2. **Horários de referência** — todos os horários cheios presentes em fontes reais + o último
   retrato completo do Alerta Rio (maior cobertura de estações; atualizações parciais não
   substituem o retrato completo). Se não houver Alerta, usa apenas horários cheios.
3. **Casamento temporal**
   - Alerta Rio: minuto exato.
   - Sensores próprios: leitura mais próxima em até 8 min.
   - INMET/METAR: em horário cheio, relatório mais recente de cada estação até a referência
     (defasagem máxima 75 min); no snapshot extra fora da hora cheia, no máximo 20 min.
4. **QC e deduplicação** — até uma observação por estação e horário; temperatura plausível.
5. **Demonstração** — se `demo_sensors` estiver ativo e houver menos de 12 observações reais
   **no município**, entram os sensores sintéticos mais distantes das observações reais até
   completar 12. Estações de borda não contam para a meta.
6. **Superfície** — DEM + lapse rate (Γ fixo, empírico ou, no modo experimental `sounding`,
   Γ da sondagem dentro da janela de 12 h) → IDW dos resíduos → grade; contornos absolutos e de
   anomalia; recorte pelo limite municipal; simplificação de 18 m em UTM.
7. **Publicação** — GeoJSONs e manifesto são escritos em diretório temporário; o diretório
   `data/processed/` é trocado por `rename` e o backup temporário é removido.

## Modelo de dados

### Manifesto (`schema_version: 2`)

Blocos principais:

- `municipality`: nome, `bounds_wgs84` e `center`.
- `interpolation`: método, expoente, espaçamento, CRS, limiares absolutos, recorte, texto de
  validação.
- `elevation`: `enabled`, fonte, atribuição, tiles, espaçamento de referência, modo do lapse,
  Γ padrão e nota metodológica.
- `anomaly`: limiares, faixas com rótulo/rótulo curto/cor, base (`mean_area_weighted_surface_c`)
  e descrição.
- `bands`: 9 faixas absolutas de 2 °C (`<22` até `≥36`).
- `snapshots[]`: metadados por horário (ver abaixo).
- `sources`: catálogo de fontes exibido no diálogo “Fontes e método”.
- `context`: `open_meteo` (status), `metar_provider`, `aerodrome_bulletins` (`provider` +
  `aerodromes[ICAO]` com nome, coordenadas, categoria, tempo, `taf` — `valid_from`, `valid_to`,
  `max_c`, `max_at`, `min_c`, `min_at` — e `warnings[]`) e `sounding` (estação 83746, horário
  UTC, superfície, Γ, R², inversão, níveis e perfil) ou `null`.
- `build`: modo, opções, TTL, `sources_status[]` (inclui `redemet_taf` e `redemet_temp`) e avisos.

Campos de cada snapshot (os mais usados):

| Campo | Significado |
| --- | --- |
| `id`, `reference_time`, `reference_time_utc` | `YYYYMMDDTHHMM` local, ISO local e ISO UTC. |
| `station_count` | Total de pontos usados no IDW (município + borda + demo). |
| `city_real_station_count` | Estações reais dentro do município (critério da meta 12–15). |
| `border_station_count` | Estações reais de apoio fora do município. |
| `demo_station_count` | Sensores sintéticos usados. |
| `city_total_station_count` | `city_real_station_count + demo_station_count`. |
| `source_counts` | Contagem por fonte (`alerta_rio`, `metar`, `inmet`, `sensor`, `demo`). |
| `station_min_c`, `station_max_c` | Extremos observados nas estações do município. |
| `surface_min_c`, `surface_max_c` | Extremos da superfície interpolada dentro do limite. |
| `city_mean_c` | Média da área municipal usada como base da anomalia. |
| `anomaly_min_c`, `anomaly_max_c` | Extremos da anomalia. |
| `band_area_km2`, `anomaly_area_km2` | Área de cada faixa presente, indexada pelo número da faixa. |
| `validation` | LOO nas estações reais do município: `mae_c`, `rmse_c`, `bias_c`, `max_abs_error_c`, `n`, `baseline_mae_c`, `elevation_adjusted`. |
| `lapse_rate_c_per_km`, `lapse_source`, `empirical_lapse_c_per_km` | Γ aplicado, origem (`fixed`/`regression`/`sounding`/`disabled`) e diagnóstico empírico do horário. |
| `max_lag_minutes` | Maior defasagem entre observação e horário de referência. |
| `max_distance_km`, `mean_distance_km` | Distância de células do município até a estação mais próxima. |
| `warnings[]` | Avisos específicos do snapshot. |
| `surface_url`, `anomaly_surface_url`, `stations_url` | Caminhos relativos à API. |

### GeoJSONs por snapshot

- `surface.geojson`: uma feição por faixa absoluta presente; propriedades `band`, `label`,
  `short`, `min_c`, `max_c`, `color`, `area_km2`; geometria Polygon/MultiPolygon em WGS84.
- `surface-anomaly.geojson`: mesma estrutura para as 8 faixas de anomalia.
- `stations.geojson`: pontos com `id`, `name`, `source`, `source_label`, `provider`, `role`
  (`city`/`border`), `is_demo`, `temperature_c`, `anomaly_c`, `humidity_pct`,
  `humidity_estimated`, `dewpoint_c`, `pressure_hpa`, `wind_dir_deg`, `wind_speed_kmh`,
  `visibility_m`, `weather`, `elevation_m`, `observed_at`, `observed_at_utc`, `lag_minutes`,
  `neighborhood`, `operator_id`, `description` e, para METAR, os campos de previsão
  `taf_max_c`, `taf_max_at`, `taf_min_c`, `taf_min_at`, `taf_valid_to`, `aerodrome_category`,
  `aerodrome_weather`, `aerodrome_warnings`.

## Armazenamento

| Caminho | Conteúdo | Versionado? |
| --- | --- | --- |
| `data/reference/` | Limite e bairros simplificados, DEM 250 m + metadados, cadastros Alerta/INMET/METAR. | Sim |
| `data/raw/` | Caches brutos: HTML do Alerta, JSON do INMET, METAR (REDEMET/NOAA), Status/TAF (`redemet/status`), sondagem TEMP (`redemet/temp`), Open-Meteo, tiles SRTM. | Não |
| `data/processed/` | Manifesto, GeoJSONs por snapshot, limites para o frontend. | Não |
| `data/sensors.csv` | Sensores próprios do operador. | Não |
| `web/dist/` | Build de produção do frontend. | Não |
| `.env` | Credenciais e ajustes locais. | Não (permissão 600) |

## Concorrência, cache e atualização

- **Lock de build:** `build_snapshots` adquire `flock` exclusivo em `data/.build.lock`; CLI e
  refresh do servidor não escrevem ao mesmo tempo. Em troca, builds são serializados e o
  arquivo de lock é ignorado pelo Git.
- **Troca atômica:** o novo conjunto é montado em `.processed.tmp-<pid>-<token>`; o antigo é
  renomeado para `.processed.bak-...` e removido após a troca. Em caso de erro, o antigo
  permanece e o temporário é apagado. A API tolera a janela mínima sem manifesto com
  pequenas retentativas de leitura.
- **Cache de METAR/TAF:** arquivos `data/raw/metar/{redemet,noaa}/latest.json` e
  `data/raw/redemet/status/latest.json` com TTL de 15 min por `mtime`; `--no-cache` ignora o
  TTL; `--offline` sempre usa o cache. Cache expirado ainda serve como fallback se a rede falhar.
- **Cache da sondagem TEMP:** `data/raw/redemet/temp/latest.json` com TTL de 6 h
  (`ILHAS_SOUNDING_CACHE_MINUTES`), pois as sondagens são lançadas apenas às 00Z e 12Z.
- **Refresh do servidor:** task `asyncio` no `lifespan` do FastAPI. Ao iniciar, se o manifesto
  tiver menos de 20 min, dorme o tempo restante; depois executa o build em thread
  (`asyncio.to_thread`), registra falhas sem derrubar o servidor e repete a cada 20 min.
  `ILHAS_REFRESH_MINUTES=0` desativa. O servidor deve rodar com **um worker**; para múltiplos
  workers, desative o refresh interno e agende `ilhas build` via cron/systemd (o lock protege
  contra concorrência).
- **Frontend:** revalida `/api/manifest` a cada 5 min e ao voltar para a aba; se
  `generated_at` mudou, baixa o snapshot atual (ou o mais recente, se o usuário estava no
  último), limpa o cache em memória e reaplica sem recarregar a página. O cache de dados é
  indexado por `generated_at + modo + id do snapshot`, então um novo build invalida
  naturalmente os dados antigos.

## Frontend

Arquivos em `web/src`:

- `main.ts`: estado da aplicação, linha do tempo, modos, polling do manifesto, diálogo,
  estatísticas, legenda e textos. Toda a interface é atualizada a partir do snapshot ativo.
- `map.ts`: criação do mapa, fontes e camadas MapLibre, expressões de cor por faixa, popups e
  enquadramento responsivo (padding considera o painel lateral ou a bottom sheet).
- `api.ts`: cliente HTTP tipado para manifesto, snapshots (por modo) e bairros.
- `format.ts`: formatação `pt-BR`, rótulos curtos, anomalia com sinal, faixa dominante e selo
  de atualidade.
- `types.ts`: contrato TypeScript do manifesto schema 2, faixas e propriedades.

Camadas do mapa (de baixo para cima): `bairros-line` (opcional), `surface-fill`,
`surface-outline`, `municipio-line`, `stations-halo`, `stations-demo-ring`,
`stations-border-ring`, `stations-circle`, `stations-label` (a partir do zoom 9,6).

Decisões de interface:

- Seletor segmentado **Temperatura absoluta | Anomalia**; a troca busca o GeoJSON do modo,
  atualiza expressões de cor, legenda, rótulos e cards. O modo é preservado ao mudar o horário.
- O card “Pontos no município” mostra `city_total_station_count`; estações de borda entram no
  IDW e no tooltip, mas não são contadas na meta.
- Faixa de contexto no modo absoluto: duas células compactas com referência Open-Meteo
  (modelo) e pico previsto pelo TAF (aeródromo, horário local e °C), ocultas no modo anomalia.
- Popup de estação METAR: umidade (medida ou estimada por T/Td), vento, pressão, tempo
  significativo e bloco “Previsão TAF (não é medição)” com máxima/mínima previstas e avisos de
  aeródromo; popups de estações Alerta/sensores mostram “—” quando o campo não se aplica.
- Diálogo “Fontes e método”: lista TAF por aeródromo, cartão da sondagem TEMP (Γ, R², inversão
  e gráfico SVG de temperatura/ponto de orvalho × altitude) e status das fontes
  `redemet_taf`/`redemet_temp`.
- `#debug` na URL expõe `window.__ilhasMap` para testes de interface; não altera a experiência
  normal.
- O worker do MapLibre 6 é emitido pelo Vite via import `?url` e registrado com
  `setWorkerUrl`, evitando o 404 do caminho relativo padrão.
- Se o estilo da CARTO não carregar em 8 s, usa-se um estilo local mínimo com fundo escuro.

## Decisões e trade-offs

| Decisão | Motivo | Custo / limite |
| --- | --- | --- |
| IDW sobre temperaturas reduzidas ao nível do mar, com Γ fixo por padrão | Preserva as leituras nas estações, corrige o efeito radial do relevo e é estável com 10–14 pontos; a regressão empírica pode confundir altitude com ilha de calor urbana. | Não modela inversões térmicas, brisa ou sombra; Γ fixo pode superestimar o resfriamento em topos. |
| DEM de referência de 250 m versionado | Build offline, rápido e reprodutível; evita 26 MB de tiles no Git. | Resolução limitada a 250 m; regenerar requer `ilhas dem` com internet. |
| Anomalia pela média ponderada da área municipal | Independe da distribuição irregular das estações e zera a média da cidade. | Muda se o limite municipal ou a máscara de células mudar; não é anomalia climática histórica. |
| Polígonos de contorno em vez de raster | Vetorial, inspecionável, com área por faixa e popup; renderização nítida no MapLibre. | Arquivos maiores que raster; simplificação de 18 m suaviza detalhes. |
| METAR via REDEMET com fallback NOAA | Mantém a fonte oficial quando há chave e garante funcionamento sem credencial. | NOAA não é REDEMET; METAR tem 1 °C de resolução e sítio aeroportuário. |
| TAF/avisos via `/aerodromos/status` (1 chamada) | Previsão de pico, categoria e avisos com custo mínimo de chamadas; o texto agrega METAR + TAF + avisos. | TAF é previsão (graus inteiros), não medição; indisponível sem chave REDEMET. |
| Sondagem TEMP como diagnóstico e modo `sounding` experimental | Gradiente real da baixa troposfera e detecção de inversão sem custo alto (cache de 6 h). | Apenas Galeão, 2×/dia; Γ superfície–850 hPa pode diferir da camada urbana; janela de 12 h no modo sounding. |
| Demonstração limitada a 12 pontos no município | Permite demonstrar a malha-alvo sem mascarar a ausência de sensores físicos. | Valores sintéticos não servem para análise; aparecem em avisos e popups. |
| Sem banco de dados | O volume é pequeno (dezenas de GeoJSONs) e artefatos versionáveis por build simplificam deploy e cache. | Não há consulta histórica arbitrária; o histórico é o conjunto de snapshots gerados. |

## Como estender

- **Nova fonte pontual:** criar conector em `sources/`, registrar estações em
  `data/reference/`, incluí-lo em `_build_snapshots_locked`, adicionar status em
  `SOURCES` e testes com `httpx.MockTransport`. Sensores próprios podem usar o CSV existente.
- **Nova faixa/modo:** adicionar limiares/cores em `config.py`, gerar o GeoJSON no pipeline,
  incluir no manifesto e adaptar `main.ts`/`map.ts` (o seletor atual é específico para dois
  modos).
- **Outro município:** substituir limites e cadastros em `data/reference/`, ajustar os tiles
  SRTM em `DEM_TILES` e regenerar o DEM com `ilhas dem`.
