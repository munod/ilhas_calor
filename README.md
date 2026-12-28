# Ilhas de Calor — Rio de Janeiro

Mapa interativo da **temperatura do ar** no município do Rio de Janeiro. O projeto integra
Alerta Rio, METAR/SPECI de aeródromos (REDEMET com fallback NOAA), INMET (opcional) e sensores
próprios; **corrige a temperatura pela altitude com SRTM antes de interpolar por IDW**; gera
faixas térmicas absolutas e um modo de **anomalia em relação à média da cidade**; cruza o
resultado com **cobertura da terra, NDVI e uso do solo** em um diagnóstico por bairro e em
camadas temáticas; e exibe tudo em um mapa escuro com **MapLibre GL JS**.

Repositório: <https://github.com/munod/ilhas_calor> · Versão atual: `0.1.0` ([CHANGELOG](CHANGELOG.md))

![Mapa — temperatura absoluta](docs/screenshots/desktop.png)

| Modo anomalia | Mobile |
| --- | --- |
| ![Mapa — anomalia térmica](docs/screenshots/anomalia.png) | ![Mapa no celular](docs/screenshots/mobile.png) |

| Diagnóstico por bairro | Camada de cobertura urbana |
| --- | --- |
| ![Diálogo de diagnóstico por bairro](docs/screenshots/diagnostico.png) | ![Mapa com camada temática de cobertura urbana](docs/screenshots/camada-urbana.png) |

## Documentação

| Documento | Conteúdo |
| --- | --- |
| [docs/ARQUITETURA.md](docs/ARQUITETURA.md) | Componentes, fluxo de dados, manifesto schema 2, armazenamento, concorrência, frontend e decisões. |
| [docs/METODOLOGIA.md](docs/METODOLOGIA.md) | Rede observacional, sincronização, QC, DEM + lapse, IDW, anomalia, validação LOO e limitações. |
| [docs/OPERACAO.md](docs/OPERACAO.md) | Instalação, variáveis de ambiente, comandos, rotinas, systemd, proxy reverso e troubleshooting. |
| [docs/API.md](docs/API.md) | Endpoints, exemplos com `curl`, contrato do manifesto/GeoJSON, erros e versionamento. |
| [docs/FONTES.md](docs/FONTES.md) | Pesquisa de fontes, endpoints testados, formatos, licenças e achados (REDEMET, cobertura da terra, NDVI, MapBiomas bloqueado e LST). |
| [docs/SENSORES.md](docs/SENSORES.md) | Sensores próprios: CSV, validação/QC, casamento temporal (±8 min), endpoint `POST /api/sensors/observations`, firmware ESP32 fake e ponte USB. |
| [docs/VALIDACAO_LST.md](docs/VALIDACAO_LST.md) | Validação espacial opcional com temperatura de superfície do Landsat 8/9: método, resultados e limitações. |
| [CHANGELOG.md](CHANGELOG.md) | Histórico de versões no formato Keep a Changelog. |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Fluxo de contribuição, padrões de código e commits, cuidados com dados e segredos. |

## Destaques

- **Python com `uv`**: pipeline, validação e API FastAPI; frontend Vite + TypeScript + MapLibre.
- **Correção altimétrica (lapse rate):** DEM SRTM/Skadi de 250 m, Γ padrão de **6,5 °C/km**,
  redução ao nível do mar antes do IDW e reconstrução do relevo na grade. Tijuca, Pedra Branca
  e Gericinó deixam de ser apenas “ilhas” radiais das estações.
- **Dois modos:** temperatura absoluta (faixas de 2 °C) e **anomalia** em relação à média
  ponderada pela área do município (faixas de 1 °C, paleta divergente, média zero por
  construção).
- **Mais estações reais:** 5 Alerta Rio + 5 aeródromos via METAR/SPECI (REDEMET quando há
  chave; NOAA como fallback público). INMET opcional com token, incluindo A603 (Xerém) e A601
  (Seropédica) como estações de **borda**.
- **Aeródromos enriquecidos:** METAR com ponto de orvalho, QNH, vento, visibilidade e tempo
  significativo; TAF vigente (máx./mín. previstas), avisos e categoria operacional via
  `/aerodromos/status` da REDEMET, exibidos como **previsão** (nunca misturados ao IDW).
- **Sondagem TEMP do Galeão:** perfil vertical 00Z/12Z decodificado (TTAA/TTBB) para Γ
  superfície–850 hPa, R², detecção de inversão e gráfico no diálogo. O modo
  `--lapse-mode sounding` (experimental) usa esse Γ por até 12 h após o lançamento, com fallback
  para o Γ fixo.
- **Cobertura da terra e NDVI:** Uso do Solo 2019 do data.rio/IPP (1:10.000), ESA WorldCover
  2021 (10 m, conferência/fallback) e NDVI do Sentinel-2 L2A (12 cenas em 12 meses, 20 m),
  agregados na mesma grade de 250 m. O MapBiomas C10 foi testado, mas o bucket público
  respondeu HTTP 403 e não é usado.
- **Diagnóstico por bairro:** 167 bairros cruzados com anomalia térmica, cobertura urbana,
  arborização, NDVI e altitude; correlações de Pearson/Spearman e parciais controlando
  altitude, estratos de cobertura, ranking ordenável e resfriamento relativo tarde→noite.
  Tudo é descritivo e **não altera o IDW**.
- **Camadas temáticas no mapa:** seletor para anomalia por bairro, cobertura urbana,
  arborização e NDVI, com legenda própria e popup do bairro.
- **Covariável experimental (`--covariate`):** Regression Kriging simplificado (cobertura
  urbana e/ou NDVI + IDW dos resíduos), com ridge, sinais físicos, apenas estações reais e
  fallback automático. Desligado por padrão; nos testes o LOO não melhorou de forma consistente.
- **Validação com LST do Landsat 8/9:** cena de verão sem nuvens (30 m) agregada a 250 m para
  confrontar o padrão espacial do ar e da cobertura; a LST se mostrou fortemente coerente com o
  NDVI (Spearman −0,85), mas fraca em relação à anomalia do ar na captura — é corroboração,
  não validação absoluta.
- **Demonstração transparente:** sensores sintéticos completam a malha até **12 pontos no
  município**, nunca substituem dados reais e são omitidos automaticamente a partir de 12
  observações reais no município.
- **Atualização automática:** cache TTL de 15 min para METAR/TAF (6 h para a sondagem); o
  servidor reconstrói o mapa a cada 20 min e o frontend revalida o manifesto a cada 5 min e ao
  voltar para a aba.
- **Operação local ou em rede:** API e frontend no mesmo processo (`ilhas serve`), sem banco de
  dados; artefatos estáticos com troca atômica e lock de build.
- **Ingestão HTTP de sensores:** `POST /api/sensors/observations` com token compartilhado ou
  por estação (`ILHAS_SENSOR_TOKEN`/`ILHAS_SENSOR_TOKENS`), limite de taxa, validação/QC,
  idempotência e gravação atômica no mesmo `data/sensors.csv` lido pelo pipeline. Inclui
  firmware ESP32 fake (`firmware/esp32_sensor`) e ponte USB (`tools/serial_sensor_bridge.py`).
- **Logs e rastreabilidade:** console + arquivo rotativo `data/logs/ilhas.log` (UTC, nível,
  PID e logger; `ILHAS_LOG_LEVEL`, `--debug`, rotação 10 MB × 5), histórico de builds em
  `data/logs/builds.jsonl` (sucesso/erro, duração, fontes), `/api/health` com estado do último
  refresh e redaction automática de `REDEMET_API_KEY`/`INMET_TOKEN` em mensagens e tracebacks.

## Início rápido

Pré-requisitos: [`uv`](https://docs.astral.sh/uv/), Node.js 20+ e npm (Linux, macOS ou WSL).

```bash
git clone git@github.com:munod/ilhas_calor.git
cd ilhas_calor

uv sync
cp .env.example .env && chmod 600 .env    # opcional: REDEMET_API_KEY, INMET_TOKEN etc.

# O DEM, a cobertura/NDVI e a LST de referência já são versionados em data/reference/.
# Para regenerá-los: uv run ilhas dem / uv run ilhas cobertura / uv run ilhas lst

uv run ilhas build                        # coleta + lapse + IDW + anomalia + diagnóstico + manifesto
cd web && npm ci && npm run build && cd ..
uv run ilhas serve                        # http://127.0.0.1:8765
```

Para liberar na rede local: `uv run ilhas serve --host 0.0.0.0 --port 8765` (porta padrão
**8765**). Desenvolvimento do frontend com recarga: `uv run ilhas serve` e, em outro terminal,
`cd web && npm run dev` (http://localhost:5173, proxy de `/api` para `8765`).

Mais detalhes de instalação, serviço systemd, proxy reverso e firewall em
[docs/OPERACAO.md](docs/OPERACAO.md).

## Estado da última coleta neste ambiente

Exemplo real de **27/12/2026** (os números mudam a cada atualização; este é um build offline
com `lapse_mode=sounding` e `covariate=off`):

- **20 snapshots**, de 27/12 01:00 a 19:00; o último vem selecionado ao abrir.
- **Horário cheio das 18:00:** 12 pontos no IDW no município — 5 Alerta Rio + 5 METAR (REDEMET)
  + 2 sensores de demonstração (10 reais + 2 demo); média da cidade **30,48 °C**; superfície
  entre **24,3 °C e 33,3 °C**; LOO MAE **0,98 °C** (n=10) contra **1,23 °C** no IDW puro;
  Γ empírico diagnóstico de 10,27 °C/km.
- **Último snapshot (19:00):** 7 reais + 5 demo; média 29,91 °C; superfície 23,9–32,5 °C; LOO
  0,96 °C contra 1,20 °C (n=7); cobertura máxima de 19,7 km — o carrossel mostra a variação da
  malha real ao longo do dia.
- **Sondagem TEMP do Galeão (12Z, 09:00 local):** Γ = **5,58 °C/km** (R² = 0,968), sem inversão
  nos primeiros 600 m; aplicado a partir de 09:00 no modo `sounding` (testado no servidor).
- **TAF vigente (REDEMET):** pico previsto de **40 °C no SBJR (Jacarepaguá) às 15:00**; SBGL 36 °C,
  SBRJ 34 °C, SBAF 32 °C, SBSC 30 °C; nenhum aviso de aeródromo na captura.
- **Cobertura da terra (médias no município):** 51,3% urbano, 29,2% arbóreo, NDVI 0,540;
  Uso do Solo 2019 (data.rio/IPP) como fonte principal, WorldCover 2021 como conferência
  (r = 0,90 urbano, r = 0,86 arbóreo), NDVI de 12 cenas Sentinel-2 L2A (2025-12-27 a
  2026-12-27). MapBiomas C10: HTTP 403, não usado.
- **Diagnóstico por bairro:** 167 bairros; às 19:00, r de Pearson com a anomalia = **−0,40**
  (urbano), **+0,27** (arbóreo), **−0,53** (NDVI), −0,56 (altitude); os valores são recalculados
  a cada horário e a correlação com o urbano muda de sinal ao longo do dia (ver METODOLOGIA).
- **LST (Landsat 9, cena de 16/02/2025, 98,6% válida):** Spearman LST × NDVI **−0,85**;
  LST × anomalia do ar no snapshot de 10:00 **−0,01**; os 10 bairros mais quentes no ar têm
  LST +4,20 °C contra +2,42 °C dos 10 mais frios (ver [docs/VALIDACAO_LST.md](docs/VALIDACAO_LST.md)).
- **Covariável:** `off` (padrão). Em build de teste com `--covariate ndvi` ela ficou ativa em
  4/20 snapshots e piorou o LOO em todos; `urban` foi rejeitada pelo sinal físico.
- Com `INMET_TOKEN`: 14 estações reais no município + 2 de borda, sem sensores de demonstração.

## Fontes dos dados

Pesquisa completa, endpoints testados, formatos e licenças em [docs/FONTES.md](docs/FONTES.md).

| Fonte | Obtenção | Uso |
| --- | --- | --- |
| **Alerta Rio / Geo-Rio** | Tabelas HTML públicas em `websempre.rio.rj.gov.br` (relatórios de 15 min); coordenadas no FeatureServer `Estacoes_AlertaRio`. | 5 estações com temperatura na captura (das 8 meteorológicas; 33 pluviômetros cadastrados). |
| **REDEMET / DECEA** | API oficial com `REDEMET_API_KEY` (cadastro exigido): `/mensagens/metar/{ICAOS}`, `/aerodromos/status/localidades/{ICAOS}` e `/mensagens/temp?estacao=83746`. | METAR/SPECI dos 5 aeródromos (SBGL, SBRJ, SBJR, SBSC, SBAF), TAF/avisos/categoria e sondagem TEMP do Galeão. |
| **Aviation Weather Center (NOAA)** | `aviationweather.gov/api/data/metar`, pública sem chave. | Fallback automático quando não há chave REDEMET ou a API oficial falha. |
| **INMET** | Catálogo público `apitempo.inmet.gov.br/estacoes/T`; observações horárias via `/token/estacao/...` (`INMET_TOKEN`). | 4 estações no município (A652, A636, A621, A602) + A603 e A601 como borda. |
| **Open-Meteo** | API pública sem chave (`/v1/forecast`), CC BY 4.0 para uso não comercial. | Referência horária do modelo para o Centro; **não entra no IDW**. |
| **SRTM / Skadi Terrain Tiles** | Tiles HGT de 1 arco-segundo na AWS Open Data (4 tiles para o Rio). | DEM reamostrado para 250 m; usado no lapse rate. |
| **data.rio / ArcGIS** | API de catálogo e serviços `Limites_administrativos` (camadas 0 e 4). | Limite municipal e 167 bairros (CC BY 4.0). |
| **data.rio / IPP — Uso do Solo 2019** | ArcGIS REST `Cartografia/Uso_do_Solo/MapServer/10` (1:10.000, 14.797 polígonos). | Frações urbana, arbórea, herbácea, água, solo exposto e outros por célula de 250 m; base do diagnóstico e da covariável. |
| **ESA WorldCover 2021 v200** | COG público de 10 m (tile S24W045, CC BY 4.0). | Conferência independente do uso do solo (r = 0,90 urbano; 0,86 arbóreo) e fallback. |
| **Sentinel-2 L2A (NDVI)** | Earth Search STAC (AWS Open Data), B04/B08/SCL em 20 m, sem chave. | NDVI mediano de 12 cenas em 12 meses; diferencia arborização e vigor da vegetação. |
| **MapBiomas Brasil C10** | Bucket público do Google Cloud; tentativa de leitura em 27/12/2026. | **HTTP 403 para acesso anônimo; não usado.** A sonda fica registrada nos metadados. |
| **Landsat 8/9 C2 L2 — LST** | Planetary Computer STAC + token SAS; banda ST_B10 (30 m). | Validação espacial opcional (`ilhas lst`), fora do IDW. |
| **Sensores próprios** | CSV em `data/sensors.csv`. | Caminho recomendado para 12–15 pontos físicos. |

> **INMET:** `https://inmet.gov.br/{data_ini}/{data_fim}/{codigo}` não é uma API (redireciona ao
> portal do gov.br) e `apitempo.inmet.gov.br/estacao/...` retorna HTTP 204 sem token. As
> observações exigem token; sem ele o INMET é ignorado e o mapa segue com Alerta Rio + METAR.
> O fluxo autenticado está coberto por teste com resposta simulada.

## Como o mapa é calculado (resumo)

1. **Sincronização:** Alerta Rio no minuto exato; sensores próprios em ±8 min; INMET/METAR em
   horário cheio com até 75 min de defasagem ou, no snapshot extra mais recente, até 20 min.
   O último retrato é o horário mais recente com a maior cobertura do Alerta Rio.
2. **Lapse rate:** `Sᵢ = Tᵢ + Γ·zᵢ`, IDW dos resíduos `rᵢ = Sᵢ − S̄` e
   `T(x) = S̄ − Γ·z(x) + r(x)`. Em cada estação o valor observado é recuperado exatamente.
   Γ é fixo (6,5 °C/km) por padrão, empírico em `regression` ou, no modo experimental
   `sounding`, igual ao Γ da sondagem do Galeão entre o lançamento e 12 h depois (com fallback
   fixo). Cada snapshot registra `lapse_source`.
3. **IDW:** distâncias em UTM 23S (`EPSG:31983`), `p = 2`, grade de 250 m (153 × 292 nós no
   recorte atual), contornos com `contourpy`, recorte por `shapely` e simplificação de 18 m.
4. **Anomalia:** `A(x) = T(x) − T̄área`, com `T̄área` = média das células de igual área dentro
   do município. Faixas de 1 °C entre `< −3` e `≥ +3 °C`.
5. **Validação:** leave-one-out apenas nas estações reais do município; estações de borda e
   sensores sintéticos ajudam na previsão, mas não entram nas métricas. O manifesto guarda
   também a cobertura máxima/média e a defasagem máxima.
6. **Diagnóstico por bairro (descritivo):** médias de células de 250 m por bairro para anomalia,
   temperatura, altitude, cobertura urbana/arbórea e NDVI; correlações de Pearson/Spearman e
   parciais controlando altitude, estratos de cobertura e resfriamento relativo tarde→noite
   (quando há snapshots das duas janelas no mesmo dia). Não altera o IDW.
7. **Covariável experimental (opcional, padrão `off`):** `T(x) = α − Γ·z(x) + Σβ·f(x) +
   IDW(resíduos)`, com f = cobertura urbana e/ou NDVI suavizados em buffer de 500 m, ajuste
   ridge só em estações reais, sinais físicos, limite de ±4 °C e fallback registrado.
8. **Validação com LST (opcional):** Landsat 8/9 ST_B10 de uma cena de verão agregada a 250 m,
   comparada em anomalia espacial com o snapshot de ar mais próximo e com a cobertura; não
   entra no mapa.

Formulas, regras completas e limitações em [docs/METODOLOGIA.md](docs/METODOLOGIA.md).

## Credenciais e fallback

Copie `.env.example` para `.env` e preencha apenas o que tiver:

- **`REDEMET_API_KEY`** — chave da API oficial REDEMET/DECEA. Habilita METAR/SPECI enriquecido,
  TAF/avisos/categoria e a sondagem TEMP do Galeão. Fica somente no `.env`; não é gravada em
  cache, manifesto, GeoJSON ou logs. Se a REDEMET falhar, o fallback NOAA mantém o METAR, mas
  TAF e sondagem ficam ausentes.
- **`INMET_TOKEN`** — token do INMET para as 6 estações (4 no município + 2 de borda).
- Outras variáveis (`ILHAS_DEMO_SENSORS`, `ILHAS_LAPSE_RATE_C_PER_KM`, `ILHAS_LAPSE_MODE`,
  `ILHAS_COVARIATE_MODE`, `ILHAS_CACHE_TTL_MINUTES`, `ILHAS_SOUNDING_CACHE_MINUTES`,
  `ILHAS_REFRESH_MINUTES`, `ILHAS_METAR_HOURS`, etc.) estão em
  [docs/OPERACAO.md](docs/OPERACAO.md) e no `.env.example`. Cobertura, NDVI e LST não exigem
  credenciais.

## Sensores próprios

Crie `data/sensors.csv` em formato longo:

```csv
station_id,name,latitude,longitude,observed_at,temperature_c,humidity_pct
iraja-01,Irajá,-22.8340,-43.3233,2026-12-27T16:00:00-03:00,33.8,62
```

Obrigatórias: `station_id`, `name`, `latitude`, `longitude`, `observed_at`, `temperature_c`;
opcional: `humidity_pct`. `observed_at` aceita ISO 8601 com ou sem offset (sem offset =
`America/Sao_Paulo`). Cada leitura entra no horário de referência mais próximo em ±8 min.
Com 12 ou mais observações reais no município, rode `uv run ilhas build --no-demo-sensors`.
Exemplo ilustrativo em [`data/sensors.example.csv`](data/sensors.example.csv).

Também é possível enviar leituras por **`POST /api/sensors/observations`** com token
(`ILHAS_SENSOR_TOKEN` ou `ILHAS_SENSOR_TOKENS`); a leitura aceita é gravada no mesmo
`data/sensors.csv` e entra no próximo build. O firmware de teste para ESP32 e a ponte USB estão
em `firmware/esp32_sensor/` e `tools/serial_sensor_bridge.py` (ver
[docs/SENSORES.md](docs/SENSORES.md) para contrato, respostas, segurança e firmware).

## Comandos principais

| Comando | Efeito |
| --- | --- |
| `uv run ilhas dem [--offline]` | Baixa os tiles SRTM/Skadi e regenera o DEM de referência de 250 m. |
| `uv run ilhas cobertura [--offline] [--ndvi-scenes N]` | Gera a referência de cobertura da terra e NDVI (Uso do Solo 2019 + WorldCover + Sentinel-2). |
| `uv run ilhas lst [--offline] [--start AAAA-MM-DD] [--end AAAA-MM-DD]` | Gera a validação espacial com LST do Landsat 8/9 e o JSON para o manifesto. |
| `uv run ilhas build` | Coleta online, aplica lapse + IDW, gera faixas absolutas/anomalia, diagnóstico por bairro e manifesto. |
| `uv run ilhas build --offline` | Usa apenas caches locais em `data/raw`. |
| `uv run ilhas build --no-demo-sensors` | Somente observações reais. |
| `uv run ilhas build --no-cache` | Ignora o TTL de 15 min e força coleta de METAR. |
| `uv run ilhas build --no-lapse` / `--lapse-rate 7` / `--lapse-mode regression` | Controla a correção altimétrica. |
| `uv run ilhas build --lapse-mode sounding` | Modo experimental: usa o Γ da sondagem TEMP do Galeão por até 12 h, com fallback fixo. |
| `uv run ilhas build --covariate off\|urban\|ndvi\|both` | Covariável experimental de cobertura/NDVI na interpolação (padrão `off`; fallback automático). |
| `uv run ilhas build --grid 300 --power 2` | Ajusta grade (m) e expoente do IDW. |
| `uv run ilhas serve [--host 0.0.0.0] [--port 8765]` | API + frontend + refresh automático (20 min); logs em `data/logs/ilhas.log`. |
| `uv run ilhas build --debug` | Igual ao build, com logs `DEBUG` por snapshot (sem URLs/segredos). |

Lista completa de opções e rotinas em [docs/OPERACAO.md](docs/OPERACAO.md).

## API e estrutura

Rotas: `/api/health` (inclui `refresh` e `log_file`), `/api/manifest`, `/api/snapshots/{id}/surface.geojson`,
`/api/snapshots/{id}/surface-anomaly.geojson`, `/api/snapshots/{id}/stations.geojson`,
`/api/snapshots/{id}/bairros.json`, `/api/bairros.geojson`, `/api/municipio.geojson`, `/docs`
e `/openapi.json`, além da rota de escrita `POST /api/sensors/observations` (autenticada por
token; ver [docs/SENSORES.md](docs/SENSORES.md#8-ingestão-http-de-sensores)). As demais rotas
são de leitura (`GET`). Contrato completo em [docs/API.md](docs/API.md).

```text
src/ilhas_calor/       pipeline, DEM, cobertura/NDVI, diagnóstico, covariável, LST, API, CLI e conectores
web/src/               frontend Vite + TypeScript + MapLibre (main, map, api, overlays, format, types)
data/reference/        limites, bairros, DEM, cobertura/NDVI 250 m, LST/validação, cadastros e sondagem (versionados)
data/raw, processed/   caches e artefatos gerados (não versionados)
data/logs/             ilhas.log (+ backups) e builds.jsonl (não versionados)
firmware/esp32_sensor/ firmware PlatformIO do sensor fake (secrets.h e .pio não versionados)
tools/                 serial_sensor_bridge.py (ponte USB serial → API)
docs/                  arquitetura, metodologia, operação, API, fontes, validação LST, sensores e capturas
tests/                 76 testes pytest
```

## Qualidade e testes

```bash
uv run pytest -q                       # 76 testes
uv run ruff check src tests tools
cd web && npm run typecheck && npm run build
```

Cobertura: parser do Alerta Rio e cache offline; IDW e LOO com/sem lapse; DEM e amostragem;
METAR/SPECI enriquecido (REDEMET, NOAA, fallback, TTL, segurança da chave); TAF/avisos/status e
categoria; decodificação TEMP real e sintética (inversão, níveis significativos); cache/TTL da
sondagem; modo `sounding` com janela de 12 h e fallback; INMET (catálogo, token, cache);
sensores próprios e demonstração; ingestão HTTP de sensores (tokens compartilhado/por estação,
validação, idempotência, rate limit, CSV concorrente e fluxo até o build); pipeline completo (lapse, anomalia, borda, troca atômica,
recuperação de falha); cobertura/NDVI (referência, agregação, mediana de cenas, resample);
diagnóstico por bairro (estratos, correlações parciais, resfriamento relativo, JSON do
snapshot); covariável (modo inválido, suavização em disco, ridge, sinais, limite de efeito,
LOO reajustado, fallback por falta de estações e ativação com 10 sensores reais); LST
(correção de CRS, correlação parcial, validação sintética, cache offline); API (503/404,
artefatos incluindo `bairros.json`, health e estado do refresh); logging (arquivo rotativo,
formato UTC/PID, níveis e redaction de segredos em mensagens, parâmetros e tracebacks);
histórico de builds em sucesso e falha. A interface foi verificada em navegador headless
em desktop e mobile (modos absoluto/anomalia, popups com TAF, linha do tempo, diálogo com
TAF/sondagem/LST, card e diálogo de diagnóstico, camadas temáticas e popup de bairro).

## Limitações

- É temperatura do ar estimada, não temperatura de superfície por satélite.
- O lapse de 6,5 °C/km é uma aproximação: não modela inversões, brisa ou sombra e pode
  superestimar o resfriamento em topos acima de ~900 m. O uso do solo/NDVI entra no
  diagnóstico e, opcionalmente, no modo experimental de covariável (padrão desligado).
- Cobertura e diagnóstico: o Uso do Solo é de **2019** (1:10.000) e o WorldCover de 2021; o NDVI
  é mediano de 12 meses (2025–2026). As correlações entre bairros são descritivas, sem p-valor;
  a autocorrelação espacial e a altitude confundem a leitura. O sinal da fração urbana varia ao
  longo do dia; o NDVI foi a variável mais consistente.
- Covariável experimental: com 10–13 estações reais, o ajuste é instável e o LOO piorou nos
  testes com NDVI; o modo faz fallback com frequência e não deve ser lido como causalidade.
- A validação com LST usa uma cena de verão de **outra data** e mede temperatura de superfície;
  a correlação geral com a anomalia do ar foi nula na captura. É corroboração espacial, não
  validação absoluta.
- MapBiomas C10: bucket público respondeu HTTP 403 em 27/12/2026; a fonte não foi usada.
- METAR tem resolução de 1 °C e sítio aeroportuário; umidade calculada de T/Td é estimada; o LOO
  com 10–14 pontos é indicativo.
- TAF é previsão de aeródromo (graus inteiros), não medição; TAF e sondagem só existem quando a
  REDEMET responde.
- A sondagem TEMP é do Galeão, 2×/dia (00Z/12Z); o modo `sounding` é experimental e restrito a
  12 h após o lançamento.
- Sensores de demonstração são sintéticos e não servem para conclusões científicas.
- A cobertura é menor nas bordas Oeste/Sul (até ~17 km de uma estação na última coleta).

Detalhes em [docs/METODOLOGIA.md](docs/METODOLOGIA.md#8-limitações-e-uso-responsável).

## Atribuições

Dados: **Alerta Rio / Geo-Rio**, **Prefeitura do Rio de Janeiro (data.rio)** e **IPP — Uso do
Solo 2019** (dados públicos, CC BY 4.0); **REDEMET/DECEA** (API oficial, uso mediante
cadastro); **NOAA/NWS Aviation Weather Center** (dados públicos); **INMET** (dados públicos);
**Open-Meteo** (CC BY 4.0, uso não comercial gratuito); **SRTM / Skadi Terrain Tiles (Mapzen)
via AWS Open Data**; **ESA WorldCover 2021** (CC BY 4.0); **Copernicus Sentinel-2 L2A** via
Earth Search/AWS; **USGS Landsat Collection 2** via Microsoft Planetary Computer. Mapa base
**OpenStreetMap** (ODbL) + **CARTO**; renderização **MapLibre GL JS** (BSD-3-Clause).
