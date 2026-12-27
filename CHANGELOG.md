# Changelog

Todas as mudanças relevantes deste projeto são registradas neste arquivo.

O formato segue [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e o versionamento
segue [Semantic Versioning](https://semver.org/lang/pt-BR/). Enquanto a versão for `0.x`, o
contrato da API (`schema_version` do manifesto) pode evoluir junto com o frontend.

## [Não lançado]

### Adicionado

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
- Camada opcional de confiança espacial e séries por bairro.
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
