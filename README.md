# Ilhas de Calor — Rio de Janeiro

Mapa interativo da **temperatura do ar** no município do Rio de Janeiro. O projeto integra
Alerta Rio, METAR/SPECI de aeródromos (REDEMET com fallback NOAA), INMET (opcional) e sensores
próprios; **corrige a temperatura pela altitude com SRTM antes de interpolar por IDW**; gera
faixas térmicas absolutas e um modo de **anomalia em relação à média da cidade**; e exibe o
resultado em um mapa escuro com **MapLibre GL JS**.

Repositório: <https://github.com/munod/ilhas_calor> · Versão atual: `0.1.0` ([CHANGELOG](CHANGELOG.md))

![Mapa — temperatura absoluta](docs/screenshots/desktop.png)

| Modo anomalia | Mobile |
| --- | --- |
| ![Mapa — anomalia térmica](docs/screenshots/anomalia.png) | ![Mapa no celular](docs/screenshots/mobile.png) |

## Documentação

| Documento | Conteúdo |
| --- | --- |
| [docs/ARQUITETURA.md](docs/ARQUITETURA.md) | Componentes, fluxo de dados, manifesto schema 2, armazenamento, concorrência, frontend e decisões. |
| [docs/METODOLOGIA.md](docs/METODOLOGIA.md) | Rede observacional, sincronização, QC, DEM + lapse, IDW, anomalia, validação LOO e limitações. |
| [docs/OPERACAO.md](docs/OPERACAO.md) | Instalação, variáveis de ambiente, comandos, rotinas, systemd, proxy reverso e troubleshooting. |
| [docs/API.md](docs/API.md) | Endpoints, exemplos com `curl`, contrato do manifesto/GeoJSON, erros e versionamento. |
| [docs/FONTES.md](docs/FONTES.md) | Pesquisa de fontes, endpoints testados, formatos, licenças e achados (inclui correção sobre o endpoint do INMET). |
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
- **Demonstração transparente:** sensores sintéticos completam a malha até **12 pontos no
  município**, nunca substituem dados reais e são omitidos automaticamente a partir de 12
  observações reais no município.
- **Atualização automática:** cache TTL de 15 min para METAR; o servidor reconstrói o mapa a
  cada 20 min e o frontend revalida o manifesto a cada 5 min e ao voltar para a aba.
- **Operação local ou em rede:** API e frontend no mesmo processo (`ilhas serve`), sem banco de
  dados; artefatos estáticos com troca atômica e lock de build.

## Início rápido

Pré-requisitos: [`uv`](https://docs.astral.sh/uv/), Node.js 20+ e npm (Linux, macOS ou WSL).

```bash
git clone git@github.com:munod/ilhas_calor.git
cd ilhas_calor

uv sync
cp .env.example .env && chmod 600 .env    # opcional: REDEMET_API_KEY, INMET_TOKEN etc.

# O DEM de 250 m já é versionado em data/reference/.
# Para regenerá-lo a partir dos tiles SRTM/Skadi: uv run ilhas dem

uv run ilhas build                        # coleta + lapse + IDW + anomalia + manifesto
cd web && npm ci && npm run build && cd ..
uv run ilhas serve                        # http://127.0.0.1:8765
```

Para liberar na rede local: `uv run ilhas serve --host 0.0.0.0 --port 8765` (porta padrão
**8765**). Desenvolvimento do frontend com recarga: `uv run ilhas serve` e, em outro terminal,
`cd web && npm run dev` (http://localhost:5173, proxy de `/api` para `8765`).

Mais detalhes de instalação, serviço systemd, proxy reverso e firewall em
[docs/OPERACAO.md](docs/OPERACAO.md).

## Estado da última coleta neste ambiente

Exemplo real de **27/12/2026** (os números mudam a cada atualização):

- **20 snapshots**, de 26/12 23:00 a 27/12 17:15; o último vem selecionado ao abrir.
- **12 pontos no IDW** no snapshot 17:15: 5 Alerta Rio + 5 METAR (REDEMET) + 2 sensores de
  demonstração (10 reais no município; meta de 12 completada pela demonstração).
- Média da cidade: **31,17 °C**; superfície estimada entre 24,6 °C e 33,8 °C (topos dos maciços
  mais frios).
- LOO nas 10 estações reais do município: MAE **0,99 °C** com lapse contra **1,21 °C** no IDW
  puro; Γ empírico diagnóstico de 9,57 °C/km (não usado no modo padrão `fixed`).
- Cobertura máxima de 17,2 km até uma estação; há aviso de baixa confiança nas bordas Oeste/Sul.
- Com `INMET_TOKEN`: 14 estações reais no município + 2 de borda, sem sensores de demonstração.

## Fontes dos dados

Pesquisa completa, endpoints testados, formatos e licenças em [docs/FONTES.md](docs/FONTES.md).

| Fonte | Obtenção | Uso |
| --- | --- | --- |
| **Alerta Rio / Geo-Rio** | Tabelas HTML públicas em `websempre.rio.rj.gov.br` (relatórios de 15 min); coordenadas no FeatureServer `Estacoes_AlertaRio`. | 5 estações com temperatura na captura (das 8 meteorológicas; 33 pluviômetros cadastrados). |
| **REDEMET / DECEA** | API oficial `api-redemet.decea.mil.br/mensagens/metar/{ICAOS}` com `REDEMET_API_KEY` (cadastro exigido). | Fonte preferencial de METAR/SPECI dos 5 aeródromos: SBGL, SBRJ, SBJR, SBSC, SBAF. |
| **Aviation Weather Center (NOAA)** | `aviationweather.gov/api/data/metar`, pública sem chave. | Fallback automático quando não há chave REDEMET ou a API oficial falha. |
| **INMET** | Catálogo público `apitempo.inmet.gov.br/estacoes/T`; observações horárias via `/token/estacao/...` (`INMET_TOKEN`). | 4 estações no município (A652, A636, A621, A602) + A603 e A601 como borda. |
| **Open-Meteo** | API pública sem chave (`/v1/forecast`), CC BY 4.0 para uso não comercial. | Referência horária do modelo para o Centro; **não entra no IDW**. |
| **SRTM / Skadi Terrain Tiles** | Tiles HGT de 1 arco-segundo na AWS Open Data (4 tiles para o Rio). | DEM reamostrado para 250 m; usado no lapse rate. |
| **data.rio / ArcGIS** | API de catálogo e serviços `Limites_administrativos` (camadas 0 e 4). | Limite municipal e 167 bairros (CC BY 4.0). |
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
3. **IDW:** distâncias em UTM 23S (`EPSG:31983`), `p = 2`, grade de 250 m (153 × 292 nós no
   recorte atual), contornos com `contourpy`, recorte por `shapely` e simplificação de 18 m.
4. **Anomalia:** `A(x) = T(x) − T̄área`, com `T̄área` = média das células de igual área dentro
   do município. Faixas de 1 °C entre `< −3` e `≥ +3 °C`.
5. **Validação:** leave-one-out apenas nas estações reais do município; estações de borda e
   sensores sintéticos ajudam na previsão, mas não entram nas métricas. O manifesto guarda
   também a cobertura máxima/média e a defasagem máxima.

Formulas, regras completas e limitações em [docs/METODOLOGIA.md](docs/METODOLOGIA.md).

## Credenciais e fallback

Copie `.env.example` para `.env` e preencha apenas o que tiver:

- **`REDEMET_API_KEY`** — chave da API oficial REDEMET/DECEA. Fica somente no `.env`; não é
  gravada em cache, manifesto, GeoJSON ou logs. Se a REDEMET falhar, o fallback NOAA é usado.
- **`INMET_TOKEN`** — token do INMET para as 6 estações (4 no município + 2 de borda).
- Outras variáveis (`ILHAS_DEMO_SENSORS`, `ILHAS_LAPSE_RATE_C_PER_KM`, `ILHAS_LAPSE_MODE`,
  `ILHAS_CACHE_TTL_MINUTES`, `ILHAS_REFRESH_MINUTES`, `ILHAS_METAR_HOURS`, etc.) estão em
  [docs/OPERACAO.md](docs/OPERACAO.md) e no `.env.example`.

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

## Comandos principais

| Comando | Efeito |
| --- | --- |
| `uv run ilhas dem [--offline]` | Baixa os tiles SRTM/Skadi e regenera o DEM de referência de 250 m. |
| `uv run ilhas build` | Coleta online, aplica lapse + IDW, gera faixas absolutas/anomalia e manifesto. |
| `uv run ilhas build --offline` | Usa apenas caches locais em `data/raw`. |
| `uv run ilhas build --no-demo-sensors` | Somente observações reais. |
| `uv run ilhas build --no-cache` | Ignora o TTL de 15 min e força coleta de METAR. |
| `uv run ilhas build --no-lapse` / `--lapse-rate 7` / `--lapse-mode regression` | Controla a correção altimétrica. |
| `uv run ilhas build --grid 300 --power 2` | Ajusta grade (m) e expoente do IDW. |
| `uv run ilhas serve [--host 0.0.0.0] [--port 8765]` | API + frontend + refresh automático (20 min). |

Lista completa de opções e rotinas em [docs/OPERACAO.md](docs/OPERACAO.md).

## API e estrutura

Rotas: `/api/health`, `/api/manifest`, `/api/snapshots/{id}/surface.geojson`,
`/api/snapshots/{id}/surface-anomaly.geojson`, `/api/snapshots/{id}/stations.geojson`,
`/api/bairros.geojson`, `/api/municipio.geojson`, `/docs` e `/openapi.json`. Contrato completo
em [docs/API.md](docs/API.md).

```text
src/ilhas_calor/       pipeline, DEM, API, CLI e conectores (Alerta, REDEMET/NOAA, INMET, sensores, Open-Meteo)
web/src/               frontend Vite + TypeScript + MapLibre (main, map, api, format, types)
data/reference/        limites, bairros, DEM 250 m e cadastros de estações (versionados)
data/raw, processed/   caches e artefatos gerados (não versionados)
docs/                  arquitetura, metodologia, operação, API, fontes e capturas
tests/                 35 testes pytest
```

## Qualidade e testes

```bash
uv run pytest -q                       # 35 testes
uv run ruff check src tests
cd web && npm run typecheck && npm run build
```

Cobertura: parser do Alerta Rio e cache offline; IDW e LOO com/sem lapse; DEM e amostragem;
METAR/SPECI (REDEMET, NOAA, fallback, TTL, segurança da chave); INMET (catálogo, token, cache);
sensores próprios e demonstração; pipeline completo (lapse, anomalia, borda, troca atômica,
recuperação de falha); API (503/404, artefatos, health). A interface foi verificada em
navegador headless em desktop e mobile (modos absoluto/anomalia, popups, linha do tempo,
diálogo, rolagem do painel).

## Limitações

- É temperatura do ar estimada, não temperatura de superfície por satélite.
- O lapse de 6,5 °C/km é uma aproximação: não modela inversões, brisa, sombra ou uso do solo e
  pode superestimar o resfriamento em topos acima de ~900 m.
- METAR tem resolução de 1 °C e sítio aeroportuário; o LOO com 10–14 pontos é indicativo.
- Sensores de demonstração são sintéticos e não servem para conclusões científicas.
- A cobertura é menor nas bordas Oeste/Sul (até ~17 km de uma estação na última coleta).

Detalhes em [docs/METODOLOGIA.md](docs/METODOLOGIA.md#8-limitações-e-uso-responsável).

## Atribuições

Dados: **Alerta Rio / Geo-Rio** e **Prefeitura do Rio de Janeiro (data.rio)** (CC BY 4.0);
**REDEMET/DECEA** (API oficial, uso mediante cadastro); **NOAA/NWS Aviation Weather Center**
(dados públicos); **INMET** (dados públicos); **Open-Meteo** (CC BY 4.0, uso não comercial
gratuito); **SRTM / Skadi Terrain Tiles (Mapzen) via AWS Open Data**. Mapa base
**OpenStreetMap** (ODbL) + **CARTO**; renderização **MapLibre GL JS** (BSD-3-Clause).
