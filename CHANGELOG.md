# Changelog

Todas as mudanças relevantes deste projeto são registradas neste arquivo.

O formato segue [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e o versionamento
segue [Semantic Versioning](https://semver.org/lang/pt-BR/). Enquanto a versão for `0.x`, o
contrato da API (`schema_version` do manifesto) pode evoluir junto com o frontend.

## [Não lançado]

### Adicionado

- **Ingestão HTTP de sensores próprios:** `POST /api/sensors/observations` recebe uma leitura
  JSON (validação Pydantic: faixa de temperatura/umidade/coordenadas, `observed_at` ISO com
  fuso ou `America/Sao_Paulo`, até +10 min no futuro, campos extras rejeitados), autentica por
  token compartilhado (`ILHAS_SENSOR_TOKEN`) ou por estação (`ILHAS_SENSOR_TOKENS`), aplica
  limite de taxa (`ILHAS_SENSOR_RATE_LIMIT`, padrão 120/min, `429` + `Retry-After`) e grava em
  `data/sensors.csv` sob lock exclusivo (`data/.sensors.lock`) com idempotência (`201 created`/
  `updated`, `200 duplicate`, `409` cabeçalho inválido, `503` desativado). O pipeline lê o CSV
  sob lock compartilhado; tokens entram na redaction de logs/histórico/health e
  `/api/health` ganhou `sensor_ingest`.
- **Firmware ESP32 fake e ponte USB:** `firmware/esp32_sensor` (PlatformIO/Arduino, testado em
  ESP32-D0WDQ6 com CP210x) gera temperatura/umidade fictícias e emite `ILHAS_SENSOR {json}` no
  serial; opcionalmente envia por Wi-Fi direto (NTP + `X-Sensor-Token`). `tools/serial_sensor_bridge.py`
  (pyserial, dependência de desenvolvimento) lê o serial e faz o POST, sem imprimir o token.
  Teste real: leitura do ESP32 aceita (`201 created`) e incluída no snapshot de 20:00 como
  `source="sensor"`. `src/secrets.h`, `.pio/`, `data/.sensors.lock` e `data/sensors.csv` não são
  versionados.
- **Documentação de ingestão/firmware:** `docs/SENSORES.md` foi reescrito para documentar o
  endpoint (contrato, respostas, segurança), o firmware, os modos USB/Wi-Fi, o aviso de que o
  sensor fake entra como real e a limpeza após o teste; `docs/API.md`, `README.md`,
  `ARQUITETURA.md`, `OPERACAO.md` e `.env.example` atualizados.
- **Testes de ingestão:** suíte ampliada de 69 para 76 testes (desativado, token compartilhado,
  tokens por estação, validação/fuso/futuro, idempotência/atualização, rate limit, cabeçalho
  inválido e fluxo completo até o build com 3 sensores).

- **Documentação de sensores próprios (`docs/SENSORES.md`):** formato do CSV (`data/sensors.csv`),
  colunas obrigatórias/opcionais, limites de validação, duplicatas, casamento temporal de
  ±8 min, horários de referência, cobertura mínima, papel no IDW/LOO, sensores de demonstração,
  boas práticas de instalação e verificação de que **não existe endpoint HTTP para receber
  dados de sensores** (API somente leitura; entrada apenas por CSV), com proposta de futuro
  `POST /api/sensors/observations` ainda não implementada. README, API, ARQUITETURA e OPERACAO
  passam a apontar para o documento.

- **Logs e rastreabilidade:** configuração central em `logging_setup.py` com console + arquivo
  rotativo `data/logs/ilhas.log` (padrão 10 MB × 5), linhas em UTC com nível, PID e logger,
  `ILHAS_LOG_LEVEL`/`--debug`, `ILHAS_LOG_FILE` (vazio/`-` desativa) e
  `ILHAS_LOG_MAX_MB`/`ILHAS_LOG_BACKUPS`. `httpx`/`httpcore`/`rasterio` permanecem em WARNING e
  um filtro/formatador redige `REDEMET_API_KEY`, `INMET_TOKEN` e parâmetros `api_key=`/`token=`
  em mensagens, tracebacks e no histórico.
- **Histórico de builds e saúde do refresh:** cada build (manual ou automático) registra início,
  fim, duração, fontes e avisos no log e acrescenta uma linha JSON a `data/logs/builds.jsonl`
  (status `ok`/`error`, duração, modo, snapshots, fontes, erro redigido). `GET /api/health`
  ganhou o bloco `refresh` (última tentativa, último sucesso, duração, erro, snapshot em
  andamento) e `log_file`; o refresh automático loga início/fim/falha com traceback. O Uvicorn
  passa a registrar também no arquivo (console e arquivo unificados), e o `serve --reload`
  reconfigura os handlers no subprocesso.
- **Logs de debug por snapshot:** `--debug` registra pontos, Γ, LOO, covariável e motivo de
  fallback de cada snapshot; o build registra `Build iniciado`/`Build concluído` com fontes.
- **Testes de logging:** suíte ampliada de 64 para 69 testes (rotação, formato UTC/PID, níveis,
  redaction em mensagens/parâmetros/tracebacks, desativação do arquivo, refresh com sucesso e
  falha redigida, histórico de builds ok/erro).

- **Cobertura da terra e NDVI na grade de 250 m:** novo comando `uv run ilhas cobertura` gera
  `data/reference/rio_cobertura_250m.npz` + metadados com frações de área urbana, arbórea,
  herbácea/agrícola, água, solo exposto e outros (Uso do Solo 2019 do data.rio/IPP, 1:10.000,
  14.797 polígonos), conferência com ESA WorldCover 2021 (10 m; r = 0,90 urbano, 0,86 arbóreo)
  e NDVI mediano de 12 cenas Sentinel-2 L2A (20 m, 12 meses, máscara SCL). A sonda do MapBiomas
  C10 respondeu HTTP 403 para acesso anônimo em 27/12/2026 e fica registrada nos metadados; a
  fonte não é usada.
- **Diagnóstico por bairro (Nível 1):** cada snapshot ganha `bairros.json` (e
  `bairros_url`/`diagnostics` no manifesto) com 167 bairros: anomalia e temperatura médias,
  altitude, cobertura urbana/arbórea, NDVI, correlações de Pearson/Spearman e parciais
  controlando altitude, estratos (≥80%/<40% urbano; ≥50%/<10% arbóreo) e resfriamento relativo
  tarde→noite quando há snapshots das duas janelas no mesmo dia. O IDW não muda.
- **Interface de cobertura e diagnóstico:** card compacto no painel, diálogo “Diagnóstico por
  bairro” com cartões de correlação, estratos, ranking de 167 bairros ordenável por coluna e
  resfriamento relativo; seletor “Camada temática” (anomalia por bairro, cobertura urbana,
  arborização, NDVI) com legenda própria, popup do bairro e escala de cor; detalhes de
  cobertura/covariável e cartão de validação LST no diálogo “Fontes e método”.
- **Covariável experimental na interpolação (Nível 2):** `--covariate off|urban|ndvi|both` e
  `ILHAS_COVARIATE_MODE` (padrão `off`) aplicam `T(x) = α − Γ·z(x) + Σβ·f(x) + IDW(resíduos)`
  com cobertura/NDVI suavizados em buffer de 500 m, ridge λ = 1, sinais físicos, efeito
  limitado a ±4 °C, ajuste só com estações reais (mínimo 8; nunca demo) e fallback registrado.
  O LOO é reajustado sem a estação avaliada. Em build de teste, `ndvi` ficou ativo em 4/20
  snapshots e piorou o LOO em todos; `urban` e `both` foram rejeitados pelo sinal físico.
- **Validação espacial com LST do Landsat 8/9 (Nível 3):** novo comando `uv run ilhas lst`
  consulta o Planetary Computer, lê ST_B10 + QA_PIXEL de cenas de verão (30 m), agrega a 250 m
  (água e nuvens mascaradas), corrige o CRS de cenas com northing negativo e compara anomalias
  espaciais com o snapshot do ar mais próximo e com a cobertura. Resultado da captura:
  Spearman LST × NDVI −0,85; LST × anomalia do ar −0,01; bairros mais quentes no ar têm LST
  +4,20 °C contra +2,42 °C dos mais frios. Documentado em `docs/VALIDACAO_LST.md`.
- **Documentação:** `docs/FONTES.md` ganhou a atualização v4 (MapBiomas 403, Uso do Solo 2019,
  WorldCover, Sentinel-2, Landsat, achados do diagnóstico e da covariável); atualizados
  `README.md`, `METODOLOGIA.md` (seções 6A, 6B, 7.3 e limitações), `ARQUITETURA.md`, `API.md`,
  `OPERACAO.md`, `.env.example` e novas capturas (`diagnostico.png`, `camada-urbana.png`).
- **Dependência:** `rasterio>=1.4` para leitura de COGs/GeoTIFFs (Uso do Solo, WorldCover,
  Sentinel-2 e Landsat).
- **Testes:** suíte ampliada de 46 para 64 testes (cobertura/NDVI, diagnóstico, covariável com
  fallback e ativação real, LST com CRS corrigido e validação sintética, API com
  `bairros.json`).

- **Enriquecimento dos aeródromos via REDEMET:** o parser METAR agora extrai ponto de orvalho,
  QNH, vento (nós → km/h), visibilidade e tempo significativo; a umidade dos aeródromos é
  calculada por Magnus-Tetens (T/Td) e marcada como estimada.
- **TAF e avisos de aeródromo:** nova chamada `/aerodromos/status/localidades/{ICAOS}` (REDEMET,
  cache de 15 min) traz METAR + TAF (máx./mín. previstas TX/TN com validade), categoria
  operacional e avisos dos 5 aeródromos em uma única requisição. Coordenadas oficiais dos
  aeródromos atualizadas no cadastro de referência.
- **Interface de previsão:** popup de estação METAR com TAF (marcado como previsão, não medição),
  vento, pressão, umidade e avisos; faixa de contexto com “Pico previsto · TAF” ao lado da
  referência Open-Meteo; lista de TAF por aeródromo no diálogo “Fontes e método”.
- **Sondagem TEMP do Galeão (83746):** novo conector REDEMET com decodificação TTAA/TTBB
  (FM 35/WMO), perfil vertical, gradiente superfície–850 hPa por regressão T × z, R² e detecção
  de inversão nos primeiros 600 m; cache de 6 h (`ILHAS_SOUNDING_CACHE_MINUTES`). O diálogo
  exibe cartão com Γ, R², inversão e gráfico SVG; inversões geram aviso de build.
- **Modo `--lapse-mode sounding` (experimental):** usa o Γ da sondagem para snapshots entre o
  lançamento e 12 h depois (3–9,5 °C/km), com fallback para o Γ fixo; cada snapshot registra
  `lapse_source` e a linha de método mostra o Γ efetivo.
- **Pesquisa REDEMET documentada:** `docs/FONTES.md` ganhou a seção v3 com os 16 produtos,
  endpoints, testes ao vivo, limites, decisão de adoção e o registro de que AMDAR respondeu 404
  e Meteograma/Radar/Satélite ficam para a Fase 3.
- **Testes:** suíte ampliada de 35 para 46 testes (TAF/status/avisos, enriquecimento METAR,
  decodificação TEMP real e sintética, cache/TTL de sondagem, fallback do modo sounding).

### Planejado

- Validar o conector INMET com token real (hoje coberto por testes com resposta simulada).
- Fase 3: Meteograma (séries horárias de 96 h), radar do Pico do Couto e eventual AMDAR
  (rota documentada indisponível em 27/12/2026).
- Normal climatológica e anomalia histórica por horário/dia.
- Camada opcional de confiança espacial e séries históricas por bairro.
- Reavaliar a covariável experimental e o acesso ao MapBiomas quando houver mais estações
  reais e o bucket público voltar a permitir acesso anônimo.
- Licença de código definida pelo mantenedor.

## [0.1.0] — 2026-12-27

Primeira versão funcional publicada em <https://github.com/munod/ilhas_calor>.

### Adicionado

- **Pipeline Python com `uv`** (`ilhas dem`, `ilhas build`, `ilhas serve`): coleta, cache,
  sincronização temporal, controle de qualidade, interpolação, geração de GeoJSONs e manifesto.
- **IDW vetorizado** em UTM 23S (`EPSG:31983`), grade regular de 250 m, potência 2 configurável
  e recorte pelo limite oficial do município do Rio de Janeiro (data.rio / ArcGIS).
- **Correção altimétrica (lapse rate) com DEM SRTM/Skadi de 250 m**: temperaturas reduzidas ao
  nível do mar (`S = T + Γ·z`), IDW dos resíduos e reconstrução `T(x) = S̄ − Γ·z(x) + r(x)`.
  Γ padrão de 6,5 °C/km, modo empírico opcional (`--lapse-mode regression`), `--no-lapse`,
  diagnóstico de regressão por snapshot e raster de referência versionado
  (`data/reference/rio_dem_250m.npz`) com checksum e metadados.
- **Validação LOO** nas estações reais do município, com comparação contra IDW puro
  (`baseline_mae_c`), distância máxima/média até a estação mais próxima e defasagem máxima.
- **Modo Anomalia**: superfícies e GeoJSONs de anomalia em relação à média ponderada pela área
  municipal, 8 faixas de 1 °C com paleta divergente, seletor no painel e atualização conjunta
  de mapa, legenda, rótulos e popups.
- **Fontes de temperatura**:
  - Alerta Rio / Geo-Rio (tabelas públicas de 15 min, 33 estações cadastradas, 5 com
    temperatura na captura);
  - METAR/SPECI dos 5 aeródromos do Rio via **REDEMET/DECEA** (`REDEMET_API_KEY`), com fallback
    público **Aviation Weather Center (NOAA)**;
  - **INMET** opcional (`INMET_TOKEN`) com 4 estações no município e A603 (Xerém) e A601
    (Seropédica) como estações de borda;
  - **sensores próprios** via `data/sensors.csv` (formato longo, janela de ±8 min);
  - **Open-Meteo** apenas como referência horária do modelo para o Centro.
- **Modo demonstração transparente**: 7 sensores sintéticos completam a malha até 12 pontos no
  município; escolha dos mais distantes das observações reais, contagem separada, avisos no
  manifesto, faixa no painel, anel âmbar no mapa e nota no popup; omitidos automaticamente com
  12 ou mais estações reais no município.
- **Cache e atualização**: TTL de 15 min para METAR/REDEMET/NOAA, `--no-cache`, `--offline`,
  lock de build (`fcntl`) e troca atômica de `data/processed/`; refresh automático no servidor
  a cada 20 min (`ILHAS_REFRESH_MINUTES`) e revalidação do manifesto pelo frontend a cada 5 min
  e ao retornar à aba.
- **API FastAPI**: `/api/health`, `/api/manifest`, `/api/snapshots/{id}/surface.geojson`,
  `/api/snapshots/{id}/surface-anomaly.geojson`, `/api/snapshots/{id}/stations.geojson`,
  `/api/bairros.geojson`, `/api/municipio.geojson`, `/docs`, `/openapi.json` e frontend
  estático.
- **Frontend Vite + TypeScript + MapLibre GL JS**: mapa escuro (CARTO Dark Matter com fallback
  local), faixas térmicas, estações com rótulos de valor, popups com temperatura, anomalia,
  altitude, leitura e defasagem, linha do tempo com slider e reprodução, legenda dinâmica,
  camadas de estações e bairros, layout responsivo com bottom sheet no celular, diálogo de
  fontes/método e interface em português.
- **Documentação**: README, `docs/FONTES.md` (pesquisa de endpoints e licenças),
  `docs/ARQUITETURA.md`, `docs/METODOLOGIA.md`, `docs/OPERACAO.md`, `docs/API.md`,
  `CONTRIBUTING.md`, `.env.example` e capturas em `docs/screenshots/`.
- **Testes e qualidade**: 35 testes `pytest` (IDW, LOO com lapse, DEM, METAR/REDEMET/NOAA,
  Alerta, INMET, sensores, pipeline, API), `ruff` e checagem de tipos/build do frontend;
  verificação de interface em navegador headless (desktop e mobile).

### Segurança

- `INMET_TOKEN` e `REDEMET_API_KEY` ficam apenas no ambiente/`.env`; logs de `httpx`/`httpcore`
  silenciados para não registrar URLs com segredos; erros nunca reproduzem a URL com a chave;
  o `.env` é ignorado pelo Git (permissão recomendada `600`).
- Endpoints de snapshots só servem IDs presentes no manifesto e uma lista fechada de artefatos.
- Dados brutos, processados, `.venv`, `node_modules`, `web/dist` e lock de build fora do Git.

### Notas

- O endpoint `https://inmet.gov.br/{data_ini}/{data_fim}/{codigo}` não é uma API (redireciona
  ao portal do gov.br) e `apitempo.inmet.gov.br/estacao/...` retorna HTTP 204 sem token; as
  observações do INMET exigem a rota autenticada. O conector foi implementado e testado com
  payload simulado; a validação com token real fica para uma próxima versão.
- A API REDEMET exige chave; sem ela, o projeto usa automaticamente o fallback NOAA com as
  mesmas mensagens METAR/SPECI.
- A correção altimétrica reduz o MAE de LOO de 1,21 °C (IDW puro) para 0,99 °C no snapshot de
  referência de 27/12/2026 17:15 (n = 10 estações reais no município, com 2 sensores de
  demonstração). Resultados variam conforme horário e disponibilidade das fontes.
