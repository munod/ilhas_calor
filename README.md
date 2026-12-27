# Ilhas de Calor — Rio de Janeiro

Mapa interativo da **temperatura do ar** no município do Rio de Janeiro. O projeto integra
cotações do Alerta Rio, METAR/SPECI de aeródromos (REDEMET/NOAA), INMET (opcional) e sensores
próprios; **corrige a temperatura pela altitude com SRTM antes de interpolar por IDW**; gera
faixas térmicas absolutas e um modo de **anomalia em relação à média da cidade**; e exibe tudo
em um mapa escuro com **MapLibre GL JS**.

![Mapa — temperatura absoluta](docs/screenshots/desktop.png)

| Modo anomalia | Mobile |
| --- | --- |
| ![Mapa — anomalia térmica](docs/screenshots/anomalia.png) | ![Mapa no celular](docs/screenshots/mobile.png) |

## Destaques

- **Python gerenciado com `uv`**: pipeline, validação e API FastAPI.
- **Correção altimétrica (lapse rate)**: DEM SRTM/Skadi de 250 m, Γ padrão de 6,5 °C/km,
  reduzindo a temperatura ao nível do mar antes do IDW e reconstruindo o relevo na grade.
  Tijuca, Pedra Branca e Gericinó deixam de ser apenas “ilhas” radiais das estações.
- **Dois modos de visualização**: temperatura absoluta (faixas de 2 °C) e anomalia em relação
  à média da área municipal (faixas de 1 °C, paleta divergente). A anomalia média da cidade é
  zero por construção.
- **Mais estações reais**: 5 do Alerta Rio + 5 aeródromos via METAR/SPECI (REDEMET quando há
  chave; Aviation Weather Center/NOAA como fallback público). INMET opcional com token,
  incluindo A603 (Xerém) e A601 (Seropédica) como estações de **borda**.
- **Demonstração transparente**: sensores sintéticos completam a malha até **12 pontos no
  município**, nunca substituem dados reais e são omitidos automaticamente quando há 12 ou
  mais observações reais no município.
- **Atualização automática**: cache TTL de 15 min para METAR/REDEMET; o servidor reconstrói o
  mapa a cada 20 min em segundo plano e o frontend revalida o manifesto sozinho.
- **Vite + TypeScript + MapLibre GL JS** com linha do tempo (19 horários na última coleta,
  de 00:00 a 17:15), o último snapshot selecionado, reprodução, legenda, camadas de bairros,
  popups detalhados e layout mobile.

## Início rápido

Pré-requisitos: [`uv`](https://docs.astral.sh/uv/), Node.js 20+ e npm.

```bash
# 1. Dependências Python
uv sync

# 2. (Opcional) regenerar o DEM de referência a partir dos tiles SRTM/Skadi
#    O arquivo data/reference/rio_dem_250m.npz já é versionado; este passo só é necessário
#    se ele for removido ou se você quiser refazer o download.
uv run ilhas dem

# 3. Coletar dados, aplicar lapse + IDW e gerar os artefatos (online)
uv run ilhas build

# 4. Compilar o frontend
cd web && npm install && npm run build && cd ..

# 5. Subir API + frontend + refresh automático em http://127.0.0.1:8765
uv run ilhas serve
```

Para liberar na rede local: `uv run ilhas serve --host 0.0.0.0 --port 8765`. A porta padrão é
**8765** para evitar conflito com outros serviços locais.

### Desenvolvimento do frontend

Com o backend rodando em `8765`, o Vite faz proxy de `/api`:

```bash
# terminal 1
uv run ilhas serve

# terminal 2
cd web && npm run dev     # http://localhost:5173
```

### Testes e qualidade

```bash
uv run pytest              # 35 testes de pipeline, IDW+lapse, DEM, METAR, API e fontes
uv run ruff check src tests
cd web && npm run typecheck && npm run build
```

## Comandos do pipeline

| Comando | Efeito |
| --- | --- |
| `uv run ilhas dem` | Baixa os 4 tiles SRTM/Skadi (se preciso) e regenera `data/reference/rio_dem_250m.npz` + metadados. |
| `uv run ilhas build` | Coleta online, aplica lapse + IDW, gera faixas absolutas e de anomalia e o manifesto. |
| `uv run ilhas build --offline` | Usa apenas caches locais em `data/raw` (Alerta, METAR, INMET, Open-Meteo). |
| `uv run ilhas build --no-demo-sensors` | Remove os sensores sintéticos; usa somente observações reais. |
| `uv run ilhas build --no-cache` | Ignora o cache TTL de METAR/REDEMET e força nova coleta. |
| `uv run ilhas build --no-lapse` | Desativa a correção altimétrica (Γ = 0) para comparar com o IDW puro. |
| `uv run ilhas build --lapse-rate 7.5` | Ajusta Γ em °C/km (padrão 6,5). |
| `uv run ilhas build --lapse-mode regression` | Usa o gradiente empírico por snapshot quando há suporte estatístico (senão mantém o fixo). |
| `uv run ilhas build --grid 300 --power 2` | Ajusta espaçamento da grade (m) e expoente do IDW. |
| `uv run ilhas build --no-open-meteo` | Não consulta a referência do Open-Meteo. |
| `uv run ilhas serve [--host 0.0.0.0]` | API, frontend e refresh automático (desative com `ILHAS_REFRESH_MINUTES=0`). |

O build é serializado por um lock em `data/.build.lock` e troca `data/processed/` de forma
atômica: se a coleta falhar, o conjunto anterior continua no ar.

## Fontes dos dados

O levantamento completo, com endpoints testados, formatos e limitações, está em
[`docs/FONTES.md`](docs/FONTES.md). Resumo verificado em **27/12/2026**:

| Fonte | Como é obtida | Uso no projeto |
| --- | --- | --- |
| **Alerta Rio / Geo-Rio** | Tabelas HTML públicas em `websempre.rio.rj.gov.br` (página geral e relatórios de 15 min por estação); coordenadas no FeatureServer `Geotecnia/Estacoes_AlertaRio`. | 5 estações com temperatura a cada 15 min na captura (Barra/Riocentro, Guaratiba, Santa Cruz, Alto da Boa Vista, São Cristóvão). |
| **REDEMET / DECEA** | API oficial `api-redemet.decea.mil.br/mensagens/metar/{ICAOS}` com `REDEMET_API_KEY` (cadastro exigido). Retorna METAR/SPECI brutos. | Fonte preferencial de METAR/SPECI dos 5 aeródromos (SBGL, SBRJ, SBJR, SBSC, SBAF). |
| **Aviation Weather Center (NOAA)** | `aviationweather.gov/api/data/metar?ids=...&format=json&hours=18`, pública sem chave. | Fallback automático quando não há chave REDEMET ou a API oficial falha. Mesmas mensagens METAR/SPECI. |
| **INMET** | Catálogo público `apitempo.inmet.gov.br/estacoes/T`; observações horárias em `/token/estacao/{início}/{fim}/{código}/{token}` (token `INMET_TOKEN`). | 4 estações no município (A652, A636, A621, A602) + A603 (Xerém) e A601 (Seropédica) como apoio de borda. |
| **Open-Meteo** | API pública sem chave (`/v1/forecast`), CC BY 4.0 para uso não comercial. | Série horária do modelo para o Centro, apenas como referência; **não entra no IDW**. |
| **SRTM / Skadi Terrain Tiles** | Tiles HGT de 1 arco-segundo via AWS Open Data (`elevation-tiles-prod/skadi`), 4 tiles para o Rio. | DEM reamostrado em grade de 250 m; usado na correção altimétrica. |
| **data.rio / ArcGIS** | API de catálogo `www.data.rio/api/search/v1/...` e serviços `Limites_administrativos` (camadas 0 e 4). | Limite municipal e 167 bairros (CC BY 4.0). |
| **Sensores próprios** | CSV em `data/sensors.csv` (formato longo). | Completa a malha física de 12 a 15 pontos no município. |

> **Sobre o endpoint do INMET:** `https://inmet.gov.br/{data_ini}/{data_fim}/{codigo}` não é uma
> API (redireciona ao portal do gov.br) e `apitempo.inmet.gov.br/estacao/{ini}/{fim}/{codigo}`
> responde vazio (HTTP 204). A rota pública de catálogo funciona; as observações exigem token.
> O conector aceita `INMET_TOKEN` e mantém a URL configurável no código. Sem token, o INMET é
> ignorado e o mapa continua com Alerta Rio + METAR.

## Correção altimétrica e anomalia

### Lapse rate com SRTM

1. O DEM SRTM/Skadi é reamostrado para a grade do IDW (250 m em UTM 23S, `EPSG:31983`). O
   arquivo `data/reference/rio_dem_250m.npz` tem 153 × 292 células (0 m a ~983 m).
2. A altitude de cada estação é amostrada no mesmo raster. Ex.: Alto da Boa Vista ≈ 358 m,
   Barra/Riocentro ≈ 4 m, Galeão ≈ 10 m.
3. Cada temperatura é reduzida ao nível do mar e o IDW é aplicado aos resíduos:

   ```text
   Sᵢ = Tᵢ + Γ·zᵢ          (temperatura reduzida ao nível do mar)
   rᵢ = Sᵢ − S̄              (resíduo em relação à média das estações)
   T(x) = S̄ − Γ·z(x) + Σ wᵢ rᵢ / Σ wᵢ,   wᵢ = 1 / dᵢᵖ
   ```

   Em cada estação o valor observado é recuperado exatamente. Γ padrão = **6,5 °C/km**; a
   regressão linear temperatura × altitude de cada horário é guardada como diagnóstico
   (`empirical_lapse_c_per_km`) e só é usada com `--lapse-mode regression` quando há pelo
   menos 6 estações reais no município, amplitude de altitude ≥ 80 m e Γ entre 3 e 9,5 °C/km.
4. O LOO é recalculado com o mesmo Γ por estação retirada. Na captura de 27/12 17:00, o MAE
   caiu de **1,14 °C (IDW puro)** para **0,87 °C (IDW + lapse)**.

### Anomalia térmica

- `T̄área` é a média da superfície interpolada sobre as células de igual área (250 m) dentro
  do limite municipal; aparece no card “Média da cidade” no modo anomalia.
- `A(x) = T(x) − T̄área`; faixas fixas de 1 °C (`< −3`, `−3 a −2`, …, `≥ +3 °C`) e paleta
  divergente azul → neutro → amarelo → vermelho.
- No mapa, o seletor **Temperatura absoluta | Anomalia** troca superfície, cores, legenda,
  rótulos das estações, card de faixa dominante e popups. O card “Amplitude observada” vira
  “Média da cidade” e a referência Open-Meteo (absoluta) é ocultada.
- Popups de estação mostram sempre temperatura absoluta, anomalia, altitude, bairro, umidade,
  horário da leitura e defasagem; estações de borda e sensores sintéticos são identificados.

## Sensores próprios

Crie `data/sensors.csv` em formato longo:

```csv
station_id,name,latitude,longitude,observed_at,temperature_c,humidity_pct
iraja-01,Irajá,-22.8340,-43.3233,2026-12-27T16:00:00-03:00,33.8,62
```

- Obrigatórias: `station_id`, `name`, `latitude`, `longitude`, `observed_at`, `temperature_c`;
  opcional: `humidity_pct`.
- `observed_at` usa ISO 8601. Sem offset, assume-se `America/Sao_Paulo`; com `Z` ou `-03:00`, o
  instante é convertido corretamente.
- Cada leitura entra no horário de referência mais próximo dentro de **8 minutos**
  (`sensor_window_minutes`).
- Duplicatas da mesma estação no mesmo instante mantêm a última leitura válida; linhas
  inválidas são ignoradas com aviso.

Com 12 ou mais observações reais no município, rode `uv run ilhas build --no-demo-sensors`.
Exemplo de formato (valores ilustrativos) em [`data/sensors.example.csv`](data/sensors.example.csv).

## Credenciais e fallback

Copie `.env.example` para `.env` e preencha apenas o que tiver:

- **`REDEMET_API_KEY`**: chave da API oficial REDEMET/DECEA (cadastro no site da REDEMET).
  Quando presente, é a primeira escolha para METAR/SPECI. A chave vai na query string; o
  conector nunca registra a URL ou a chave em logs, erros, cache ou manifesto. Se a API falhar,
  o fallback NOAA é usado e o erro aparece sem a chave.
- **`INMET_TOKEN`**: token do INMET. O conector consulta os 6 códigos (4 no município + A603 e
  A601) com folga de um dia (a API usa UTC), converte para horário de Brasília e usa `TEM_INS`
  (ou `TEM_MED`), descartando sentinelas `9999`. O caminho autenticado está coberto por teste
  com resposta simulada; não foi validado com token real nesta entrega.
- **Sem chave REDEMET**, o fallback NOAA é usado automaticamente — não é a API REDEMET, mas
  entrega as mesmas mensagens METAR/SPECI dos 5 aeródromos (testado em 27/12/2026 com HTTP 200).

## Sincronização, cache e atualização

- **Horários de referência**: todos os horários cheios com dados reais + o último retrato
  completo do Alerta Rio (maior cobertura de estações; ex.: 17:00 ou 17:15).
- **Alerta Rio**: leitura no minuto exato; **sensores próprios**: janela de 8 min.
- **INMET e METAR (horários)**: em horários cheios, usa o relatório mais recente de cada
  estação até o horário, com defasagem máxima de 75 min; no snapshot extra mais recente fora
  da hora cheia, aceita apenas relatórios com até **20 min** de defasagem (ex.: METAR/INMET de
  17:00 em 17:15). A defasagem aparece em `lag_minutes` e nos popups/avisos.
- **Cache**: respostas de METAR/NOAA/REDEMET são guardadas em `data/raw/metar/...` e
  reutilizadas por **15 min** (`ILHAS_CACHE_TTL_MINUTES`); `--no-cache` ignora o TTL e
  `--offline` usa o cache local. As demais fontes são consultadas a cada build.
- **Refresh automático**: `uv run ilhas serve` agenda builds a cada **20 min**
  (`ILHAS_REFRESH_MINUTES`; 0 desativa) em thread separada, com lock e troca atômica. O
  frontend verifica o manifesto a cada 5 min e ao voltar para a aba; se houver geração nova,
  atualiza mantendo o modo e, se você estava no último snapshot, pula para o mais recente.
- **Contagem de pontos**: o alvo de 12 pontos e os sensores de demonstração consideram apenas
  estações reais **no município**. Estações de borda entram no IDW e nos totais técnicos, mas
  não contam para a meta nem para o LOO. Sensores sintéticos são escolhidos entre os mais
  distantes das observações reais e nunca criam um snapshot sozinhos (mínimo de 3 reais no
  município).

### Cenários de malha

| Cenário | Reais no município | Borda | Demo | Total no IDW |
| --- | --- | --- | --- | --- |
| Sem chaves (Alerta + METAR via NOAA) | 5 + 5 = 10 | 0 | 2 | 12 |
| Com `INMET_TOKEN` | 10 + 4 = 14 | 2 | 0 | 14 no município + 2 de apoio |
| Com sensores próprios | 10 + N | 0–2 | até completar 12 | 12–15+ |

> **Limitações**: é temperatura do ar estimada, não temperatura de superfície por satélite. A
> correção com Γ fixo é uma aproximação: não modela inversões térmicas, brisa marinha, sombra
> ou ilhas de calor de quarteirão, e pode superestimar o resfriamento em topos acima de ~900 m.
> METAR tem resolução de 1 °C e sítio aeroportuário (Galeão, Santos Dumont, Jacarepaguá, Santa
> Cruz e Afonsos), com exposição diferente de uma estação urbana. O LOO com 10–14 pontos é
> indicativo. Sensores de demonstração são sintéticos e não servem para conclusões científicas.

## API

| Rota | Conteúdo |
| --- | --- |
| `GET /api/health` | Estado, versão, `refresh_minutes`, `generated_at` e último snapshot. |
| `GET /api/manifest` | Manifesto schema 2 (snapshots, faixas absolutas e de anomalia, elevação, fontes, status). |
| `GET /api/snapshots/{id}/surface.geojson` | Faixas térmicas absolutas recortadas (`band`, `label`, `short`, `color`, `area_km2`). |
| `GET /api/snapshots/{id}/surface-anomaly.geojson` | Faixas de anomalia em relação à média da cidade. |
| `GET /api/snapshots/{id}/stations.geojson` | Estações com `temperature_c`, `anomaly_c`, `elevation_m`, `role`, `lag_minutes`, `is_demo`, fonte e bairro. |
| `GET /api/bairros.geojson` / `GET /api/municipio.geojson` | Limites simplificados. |
| `GET /docs` | Documentação interativa do FastAPI. |

Snapshots só são servidos se existirem no manifesto atual; IDs e nomes de artefato são validados.

## Estrutura

```text
.
├── pyproject.toml / uv.lock
├── src/ilhas_calor/
│   ├── cli.py                 # ilhas dem | build | serve
│   ├── pipeline.py            # sincronização, lapse + IDW, anomalia, manifesto e troca atômica
│   ├── dem.py                 # tiles SRTM/Skadi, raster de referência e amostragem
│   ├── api.py                 # FastAPI, arquivos estáticos e refresh automático
│   ├── geo.py                 # geometria, projeções, grade e bairros
│   ├── processing/            # qc.py, idw.py (IDW + LOO com lapse), contours.py
│   └── sources/               # alerta.py, redemet.py, inmet.py, sensors.py, demo_sensors.py, open_meteo.py
├── web/                       # Vite + TypeScript + MapLibre GL JS
│   └── src/{main,map,api,format,types}.ts
├── data/
│   ├── reference/             # limite, bairros, DEM 250 m, cadastro de estações (versionados)
│   ├── raw/                   # caches: Alerta, METAR/REDEMET/NOAA, INMET, Open-Meteo, tiles SRTM (gerados)
│   ├── processed/             # manifesto, GeoJSON por snapshot e por modo (gerados)
│   ├── sensors.example.csv    # exemplo de formato
│   └── sensors.csv            # seus sensores (opcional)
├── docs/FONTES.md             # pesquisa de fontes, endpoints e achados
├── docs/screenshots/          # capturas da interface
└── tests/                     # 35 testes pytest
```

## Interface e acessibilidade

- Mapa base escuro: **CARTO Dark Matter** (OpenStreetMap + CARTO), com fallback local escuro se
  o estilo não carregar; faixas, estações e controles continuam funcionando.
- Seletor **Temperatura absoluta | Anomalia** com `aria-pressed`; legenda, título, estatísticas
  e popups mudam juntos. A legenda destaca as faixas presentes no horário e atenua as ausentes.
- Estações: halo, círculo colorido pela faixa ativa, anel âmbar para demonstração, anel claro
  para borda e rótulo com o valor ativo (a partir do zoom 9,6; no celular, aproxime para vê-lo).
- Linha do tempo com slider, botões anterior/próximo, reprodução automática e teclas `←`, `→` e
  `Espaço`; o último snapshot é selecionado ao abrir.
- “Fontes e método” abre um diálogo com fórmulas do IDW e do lapse, definição da anomalia,
  licenças, status de cada fonte e avisos da geração (incluindo o diagnóstico empírico de Γ).
- Gancho de depuração: abra a página com `#debug` para expor `window.__ilhasMap` (usado nos
  testes de interface; não aparece na interface normal).

## Atribuições

Dados: **Alerta Rio / Geo-Rio** e **Prefeitura do Rio de Janeiro (data.rio)** (CC BY 4.0);
**REDEMET/DECEA** (API oficial, uso mediante cadastro); **NOAA/NWS Aviation Weather Center**
(dados públicos); **INMET** (dados públicos); **Open-Meteo** (CC BY 4.0, uso não comercial
gratuito); **SRTM / Skadi Terrain Tiles (Mapzen) via AWS Open Data**. Mapa base
**OpenStreetMap** (ODbL) + **CARTO**; renderização **MapLibre GL JS** (BSD-3-Clause). O DEM e o
mapa são uma estimativa; ver limitações acima.
