# Pesquisa de fontes e endpoints

Levantamento feito em **27/12/2026** para o projeto Ilhas de Calor — Rio de Janeiro.
Todos os endpoints abaixo foram chamados diretamente com `curl` ou `httpx` a partir deste
ambiente. Onde o acesso não foi possível, o bloqueio está registrado em vez de contornado.

## Atualização v2 — relevo, METAR/REDEMET e anomalia (27/12/2026)

### Correção sobre o endpoint do INMET

- `https://inmet.gov.br/2026-12-27/2026-12-27/A621` **não é uma API**: respondeu HTML de
  redirecionamento para `https://www.gov.br/agricultura/pt-br/assuntos/inmet`.
- `https://apitempo.inmet.gov.br/estacao/2026-12-27/2026-12-27/A621` (com e sem barra final,
  com User-Agent de navegador e `Accept: application/json`) respondeu **HTTP 204, corpo vazio**.
  `/estacao/diaria/...` respondeu 404 `E_ROUTE_NOT_FOUND`.
- `https://apitempo.inmet.gov.br/token/estacao/2026-12-27/2026-12-27/A621/CHAVE_FICTICIA`
  respondeu HTTP 200 com `CHAVE INVÁLIDA!` (também com UA de navegador).
- O catálogo `/estacoes/T` continua público e funcionando. Conclusão: as observações horárias
  seguem exigindo token; o projeto aceita `INMET_TOKEN` e inclui também **A603 (Duque de
  Caxias – Xerém)** e **A601 (Seropédica – Ecologia Agrícola)** como estações de borda
  (catalogue original: 25 estações automáticas no RJ, 4 dentro do município). O template da
  URL do token fica isolado em `sources/inmet.py` para facilitar ajuste caso o INMET mude a rota.

### REDEMET / DECEA — METAR e SPECI

- Documentação oficial: <https://ajuda.decea.mil.br/artigos/api-redemet-o-que-e> e
  <https://ajuda.decea.mil.br/artigos/api-redemet-mensagem-metar> (atualizadas em 19/08/2026).
- Endpoint: `GET https://api-redemet.decea.mil.br/mensagens/metar/{ICAOS}`, com parâmetros
  `api_key`, `data_ini` e `data_fim` no formato `YYYYMMDDHH`, `page_tam` (até 200) e paginação.
  Várias localidades separadas por vírgula, sem espaço.
- **Autenticação obrigatória:** sem chave a API respondeu HTTP 401
  `{"message":"No API key found in request"}`. A chave é obtida por cadastro no site da REDEMET.
  Não há raspagem do site nem tentativa de contornar a autenticação.
- Formato de retorno (JSON): `status: true`, `data.data[]` com `id_localidade`,
  `validade_inicial`, `mens` (METAR/SPECI bruto) e `recebimento`. Exemplo oficial:
  `METAR SBGL 010000Z 31005KT CAVOK 26/21 Q1012=`.
- O conector `sources/redemet.py` usa `REDEMET_API_KEY` e trata a chave como segredo: a URL não
  é registrada em logs/erros e não entra em cache ou manifesto. A API não foi chamada com uma
  chave real nesta entrega (não havia credencial); o parsing e o fluxo autenticado são testados
  com payload simulado e transporte HTTP falso.

### Fallback público: Aviation Weather Center (NOAA)

- Endpoint testado, sem chave:
  `https://aviationweather.gov/api/data/metar?ids=SBGL,SBRJ,SBJR,SBSC,SBAF&format=json&hours=12`
  → HTTP 200, 24.192 bytes, 58 registros (`SBRJ` 13, `SBGL` 12, `SBSC` 12, `SBJR` 11, `SBAF` 10),
  de `2026-12-27T09:00Z` a `20:00Z`. Com `hours=18` cobre o dia operacional local.
- Campos úteis: `icaoId`, `obsTime` (epoch UTC), `reportTime`, `temp` (°C inteiro), `dewp`,
  `rawOb`, `metarType` (METAR/SPECI), `name`, `lat`, `lon`, `elev`.
- É o fallback automático quando `REDEMET_API_KEY` não existe ou a REDEMET falha. O provedor
  efetivamente usado fica registrado no manifesto (`context.metar_provider` e status por fonte).
- Os 5 aeródromos: **SBGL** Galeão, **SBRJ** Santos Dumont, **SBJR** Jacarepaguá, **SBSC** Base
  Aérea de Santa Cruz e **SBAF** Campo dos Afonsos, com coordenadas versionadas em
  `data/reference/redemet_aerodromos.json`. As mensagens têm temperatura inteira (±1 °C).

### SRTM / Skadi Terrain Tiles

- Tiles HGT de 1 arco-segundo (3601 × 3601, ~30 m), públicos na AWS Open Data:
  `https://s3.amazonaws.com/elevation-tiles-prod/skadi/{S23|S24}/{tile}.hgt.gz`.
- Para o bounding box do Rio foram necessários 4 tiles: `S23W043` (12,4 MB), `S23W044`
  (13,2 MB), `S24W043` (0,83 MB) e `S24W044` (0,75 MB, versões comprimidas). Todos responderam
  HTTP 200. O tile S24 é necessário porque o limite municipal chega a -23,083° de latitude.
- O raster de referência em `data/reference/rio_dem_250m.npz` tem 153 × 292 células de 250 m
  (grade ancorada em UTM 23S, mesmos eixos do IDW), elevação de 0 m a 982,8 m.
- Amostragem de altitude (bilinear): Alto da Boa Vista 358 m, Afonsos 27 m, São Cristóvão
  10,7 m, Galeão 9,5 m, Barra/Riocentro 4,3 m, Santa Cruz 4,4 m, Xerém 2,4 m, Seropédica 33 m.
  Uma consulta independente ao Open-Meteo Elevation para Alto da Boa Vista retornou 350 m,
  coerente com o raster.
- Atribuição: SRTM / Skadi Terrain Tiles (Mapzen) via AWS Open Data
  (<https://registry.opendata.aws/terrain-tiles/>). O raster pode ser regenerado com
  `uv run ilhas dem`.

### Regras de sincronização e cache adotadas

- Horários de referência: todos os horários cheios com observações reais + o último retrato
  completo do Alerta Rio (5 estações na maior cobertura; atualizações parciais não substituem
  um retrato completo).
- Fontes horárias (INMET e METAR/SPECI): em horário cheio, usa o relatório mais recente até o
  horário de referência (defasagem máxima 75 min); no snapshot extra mais recente fora da hora
  cheia, só entram relatórios com até 20 min (ex.: 16:00 em 16:15). A defasagem é registrada
  em cada estação (`lag_minutes`).
- Cache bruto de METAR/REDEMET: TTL de 15 min (`ILHAS_CACHE_TTL_MINUTES`); `--no-cache` força
  coleta e `--offline` ignora o TTL. O servidor reconstrói o mapa a cada 20 min
  (`ILHAS_REFRESH_MINUTES`, 0 desativa).
- INMET/METAR não são consultados a cada minuto: no máximo a cada build (refresh de 20 min)
  e, para METAR, respeitando o TTL de 15 min.

## Resumo executivo

| Fonte | Situação | O que entrega | Papel no projeto |
| --- | --- | --- | --- |
| Alerta Rio (`websempre.rio.rj.gov.br`) | Acesso público, sem login | Tabela atual e 15 min por estação; 5 estações com temperatura na captura | Fonte principal de temperatura em tempo quase real |
| Alerta Rio (download histórico) | Formulário público com CSRF | ZIP anual com arquivos mensais de 5 min | Documentado; não usado no build atual |
| ArcGIS Geo-Rio (`pgeo3.rio.rj.gov.br`) | Público | 33 estações do Alerta Rio e limites administrativos | Coordenadas e geometrias oficiais |
| data.rio | API de catálogo respondeu | Metadados dos conjuntos e links ArcGIS | Descoberta das camadas oficiais |
| INMET (catálogo) | Público com User-Agent | 4 estações automáticas dentro do município | Cadastro versionado |
| INMET (observações) | Exige token | Horários UTC | Conector opcional via `INMET_TOKEN` |
| Open-Meteo | Público, sem chave | Série horária de modelo e arquivo histórico | Referência fora do IDW |

**Consequência para a malha de 12–15 pontos:** as fontes públicas acessíveis sem token
forneceram **5 estações com temperatura** na captura (Alerta Rio). O INMET acrescenta até 4
estações dentro do município, mas depende de token. Por isso o projeto aceita sensores próprios
via CSV e inclui um modo de demonstração com 7 sensores sintéticos claramente marcados,
totalizando 12 pontos.

---

## Atualização v3 — catálogo completo da API REDEMET (27/12/2026)

Além do METAR já usado, a central de ajuda da REDEMET lista 16 produtos. Todos exigem
`api_key` (cadastro em `api-redemet.decea.mil.br/cadastro-api/`), têm “Limite de uso: Sim”
sem número público divulgado e permitem aproximadamente 8.760 registros por requisição.
A documentação foi revisada e os produtos úteis foram testados ao vivo com a chave do
projeto, sem registrar o segredo.

### Produtos e decisão

| Produto | Endpoint | Retorno | Decisão |
| --- | --- | --- | --- |
| Mensagem METAR | `/mensagens/metar/{ICAOS}` | METAR/SPECI brutos | **Integrado.** Parser ampliado para Td, QNH, vento, visibilidade e tempo significativo. |
| Aeródromos Status | `/aerodromos/status/localidades/{ICAOS}` | Linhas `[ICAO, nome, lat, lon, cor, texto]`; texto = METAR + TAF + avisos | **Integrado.** Uma chamada cobre os 5 aeródromos: TAF (TX/TN), categoria operacional, avisos e coordenadas oficiais. |
| Mensagem TAF | `/mensagens/taf/{ICAOS}` | TAFs com validade e grupos TX/TN | **Integrado via Status** (mesma informação, sem chamada extra). Endpoint direto serve de alternativa/documentação. |
| Mensagem TEMP | `/mensagens/temp?estacao=83746` | Partes TTAA/TTBB/TTCC/TTDD de 00Z e 12Z | **Integrado.** Sondagem do Galeão decodificada para gradiente, inversão e perfil vertical; modo `sounding` experimental. |
| Mensagem Meteograma | `/mensagens/meteograma/{localidade}` | Séries horárias decodificadas (até 96 h passadas): `tt`, `ur`, `po`, `qnh`, vento, chuva/trovoada, etc. | **Fase 3.** Útil para sparklines/séries de 96 h; custo de 5 chamadas por ciclo. O METAR bruto já cobre o essencial. |
| Produtos AMDAR | `/produtos/amdar` | Observações de aeronaves (lat/lon, altitude, temperatura, vento, fase de voo) | **Indisponível:** retornou HTTP 404 (HTML) com a chave válida em três variações de URL. Não usar sem confirmação da DECEA. |
| Produtos RADAR | `/produtos/radar/{tipo}?area=pc` | Imagens PNG de eco (maxcappi, 10/7/5/3 km), radar Pico do Couto (`pc`), animação até 15 | **Fase 3 (opcional).** Overlay de chuva e flag de resfriamento por pancadas; não é medida de temperatura. |
| Produtos SATÉLITE | `/produtos/satelite/{ir\|realcada\|vis}` | Imagens PNG da América do Sul (~1,3 MB), animação até 15 | **Não recomendado agora.** Não é temperatura de superfície; cobertura continental e nuvens limitam o uso urbano. |
| Produtos STSC | `/produtos/stsc` | Polígonos de ocorrência de trovoada | Fora do foco de ilha de calor (tempo severo). |
| Cartas SIGWX | — | Cartas significativas de tempo | Aviação; sem valor direto para calor urbano. |
| Aviso de Aeródromo | `/mensagens/aviso/{ICAOS}` | Avisos de aeródromo | Já vem no texto de Status; não precisa de chamada separada. |
| Mensagem GAMET | `/mensagens/gamet` | Avisos para aviação de baixa altitude | Baixo valor para calor urbano. |
| Mensagem PILOT | `/mensagens/pilot` | Relatos de pilotos (estações sinóticas) | Baixo valor e densidade incerta. |
| Mensagem SIGMET | `/mensagens/sigmet` | Avisos de fenômenos significativos | Tempo severo; fora do escopo. |
| Aeródromos | `/aerodromos/` | Cadastro de aeródromos (coordenadas, altitude em metros, país) | Baixo valor; coordenadas dos 5 aeródromos foram conferidas via Status. |
| Aeródromos Info | `/aerodromos/info?localidade=ICAO` | Condições atuais decodificadas (temperatura, UR, vento, teto, céu, condição, VFR) | Redundante com METAR + Status; exigiria 5 chamadas por ciclo. |

### Resultados dos testes ao vivo (27/12/2026)

- **Status (`SBGL,SBRJ,SBJR,SBSC,SBAF`):** HTTP 200, 5 linhas. Todas com categoria `g`. O texto
  de cada linha trouxe METAR, TAF completo e “Não há aviso para a localidade…”. TAFs observados:
  SBGL `TX36/2718Z`/`TN26/2807Z`, SBJR `TX40/2718Z`/`TN29/2724Z`, SBRJ `TX34/2718Z`/`TN26/2805Z`,
  SBAF `TX32/2718Z`/`TN26/2805Z`, SBSC `TX30/2718Z`/`TN27/2806Z`. Coordenadas oficiais retornadas
  foram incorporadas a `data/reference/redemet_aerodromos.json` (ex.: SBGL `-22.8089, -43.2436`).
- **Aeródromos Info (SBGL):** HTTP 200, campos em minúsculas (`localidade`, `temperatura`,
  `ur`, `vento`, `operacao_aerodromo`), diferentes da documentação em maiúsculas. Decisão:
  não usar; parsers devem ser defensivos quanto a nomes de campos.
- **Meteograma (SBGL):** HTTP 200, arrays decodificados com `validade_inicial` em UTC
  (`27/12 20:00`), `tt`, `ur`, `po`, `qnh`, `vnt_dir`, `vnt_vel`, flags de chuva/trovoada,
  entre outros. `horas` controla as horas passadas (até 96).
- **TAF direto:** HTTP 200, 20 mensagens no dia para os 5 aeródromos; formato confirmado.
- **TEMP (83746):** HTTP 200, 8 partes (A–D) em 00Z e 12Z no mesmo dia. A sondagem 12Z
  (09:00 local) foi decodificada: superfície 1009 hPa e 33,8 °C; 1000 hPa 88 m e 33,2 °C;
  925 hPa 787 m e 29,8 °C; 850 hPa 1537 m e 24,6 °C; 700 hPa 3201 m e 12,4 °C. Regressão
  superfície–850 hPa: **Γ = 5,58 °C/km** (R² = 0,968), sem inversão nos primeiros 600 m.
- **AMDAR:** HTTP 404 em `/produtos/amdar`, `/produtos/amdar/` e com `data_ini` + `data`.
- **Limites:** “Limite de uso: Sim” sem valor numérico. Estratégia: METAR/Status com TTL de
  15 min, sondagem com TTL de 6 h, no máximo 2–3 chamadas REDEMET por ciclo de 20 min.

### Decisões de implementação

- **TAF e avisos** vêm de `/aerodromos/status/localidades/...` (1 chamada), não de
  `/mensagens/taf`; são exibidos como **previsão** (máx./mín. previstas TX/TN), nunca como
  observação. Sem chave REDEMET, não há TAF (o fallback NOAA fornece apenas METAR).
- **Parser TAF:** resolve `TX`/`TN` com dias/horas UTC relativos à validade, inclusive hora `24`
  (ex.: `TN29/2724Z` → 28/12 00Z). Escolhe a máxima mais alta e a mínima mais baixa dentro da
  validade vigente.
- **Enriquecimento METAR:** ponto de orvalho, QNH, vento (nós → km/h), visibilidade e tempo
  significativo; umidade relativa calculada por Magnus-Tetens a partir de T/Td é rotulada como
  estimada por ter insumos inteiros.
- **Sondagem TEMP:** TTAA (níveis obrigatórios e superfície) + TTBB (níveis significativos) são
  decodificados conforme FM 35/WMO (sinal pelo dígito de décimos ímpar, depressão do ponto de
  orvalho, tabela de altura geopotencial); alturas dos níveis significativos são interpoladas em
  ln(pressão). Γ é a regressão T × z entre a superfície e 850 hPa; inversão é procurada nos
  primeiros 600 m acima da estação. O modo `--lapse-mode sounding` usa esse Γ somente entre o
  lançamento e 12 h depois, com Γ entre 3 e 9,5 °C/km; caso contrário, mantém o Γ fixo.
- **Meteograma, radar, satélite, AMDAR e produtos de aviação** ficam registrados como Fase 3 /
  pesquisa futura; nada disso é dependência do build atual.

## Atualização v4 — cobertura da terra, NDVI, covariável e LST (27/12/2026)

Pesquisa e testes ao vivo para explicar o padrão espacial do mapa com cobertura da terra,
NDVI, uso do solo municipal e temperatura de superfície. Nenhum segredo foi usado nessas
fontes; todas são abertas.

### Resultado das fontes

| Fonte | Endpoint / arquivo | Situação em 27/12/2026 | Uso no projeto |
| --- | --- | --- | --- |
| MapBiomas Brasil C10 | `storage.googleapis.com/mapbiomas-public/initiatives/brasil/collection_10/lulc/coverage/brazil_coverage_2024.tif` | **HTTP 403** para acesso anônimo (AccessDenied). O espelho Source Cooperative declara os 6 GeoTIFFs (2019–2024), mas todos retornam 404; o item ArcGIS homônimo é apenas uma definição de serviço. | Sonda registrada em `landcover.mapbiomas`; **não usado**. |
| Uso do Solo 2019 (data.rio/IPP) | `https://pgeo3.rio.rj.gov.br/arcgis/rest/services/Cartografia/Uso_do_Solo/MapServer/10` | HTTP 200; 14.797 polígonos, 16 classes agregadas em 2 grupos; 1:10.000; outSR 31983. | **Fonte principal** das frações por célula de 250 m. |
| ESA WorldCover 2021 v200 | `https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_S24W045_Map.tif` | HTTP 200; 68,6 MB; 10 m; CC BY 4.0. | Conferência independente e fallback das frações. |
| Sentinel-2 L2A (NDVI) | Earth Search STAC `https://earth-search.aws.element84.com/v1/search`; COGs `sentinel-cogs.s3.us-west-2.amazonaws.com` | HTTP 200, sem chave; 39 cenas com nuvens < 30% em 12 meses na tile 23KPQ. | **NDVI mediano** em 20 m, agregado a 250 m. |
| Landsat 8/9 C2 L2 (LST) | Planetary Computer STAC `collections/landsat-c2-l2` + token SAS (`/api/sas/v1/token/landsateuwest/landsat-c2`) | HTTP 200; cenas de verão WRS 217/076; 8 candidatas processadas. | Validação espacial opcional (`ilhas lst`); **não entra no IDW**. |

### Uso do Solo 2019 — data.rio / IPP

- Consulta paginada (`resultOffset`, 1.000 feições por página, 15 páginas), `outFields=usoagregad,grupo,ano`,
  `outSR=31983`, `maxAllowableOffset=2` (2 m) e `f=geojson`. Os brutos ficam em
  `data/raw/cobertura/uso_solo_2019/`.
- Classes agregadas: `usoagregad` traz 16 valores (residencial, comércio e serviços, transporte,
  indústria, favela, lazer, institucional, não edificadas, arbórea e arbustiva, gramíneo-lenhosa,
  agrícolas, hídricos, afloramentos rochosos, exploração mineral, sujeitas à inundação etc.);
  `grupo` separa **Áreas urbanizadas** de **Áreas não urbanizadas**.
- Mapeamento adotado: urbano = grupo urbanizado; arbóreo = “Cobertura arbórea e arbustiva”;
  herbáceo/agrícola = “Cobertura gramíneo lenhosa” + “Áreas agrícolas”; água = “Corpos hídricos”;
  solo exposto = “Afloramentos rochosos…” + “exploração mineral”; demais = outros.
- Rasterização em subgrade de **10 m** (25 × 25 subcélulas por célula de 250 m) e contagem
  exata por célula. Pixels por categoria no recorte: urbano 6.072.331; arbóreo 3.616.076;
  herbáceo/agrícola 1.594.922; água 260.597; solo exposto 196.253; outros 298.860. Em células
  com dados (dentro do município) as frações somam 1.
- Médias dentro do município: **urbano 51,3%**, **arbóreo 29,2%**, NDVI 0,540.
- Limitação: o mapa é de **2019** (1:10.000); mudanças recentes de cobertura não são capturadas.
  O NDVI de 2025–2026 e o WorldCover 2021 ajudam a conferir o padrão atual.

### ESA WorldCover 2021 — conferência

- Tile `S24W045` (10 m, 3° × 3°), classes 10 (tree), 20 (shrub), 30 (grass), 40 (cropland),
  50 (built-up), 60 (bare), 80 (water), 90 (wetland), 95 (mangrove). Frações de construído,
  arbóreo (10 + 95) e água por célula de 250 m.
- Concordância com o Uso do Solo 2019 nas células com dados: **r = 0,897** (urbano × built-up)
  e **r = 0,855** (arbóreo × tree cover). É usado como conferência independente no diálogo e
  como fallback se o serviço municipal falhar.

### Sentinel-2 L2A — NDVI

- Busca STAC por `bbox` do Rio, janela de 365 dias (`eo:cloud_cover < 60`) e coleção
  `sentinel-2-l2a`; todas as cenas retornadas estavam na tile **23KPQ**. Foram encontradas 39
  cenas com nuvens < 30%.
- Seleção: uma cena por mês (a de menor cobertura de nuvens) e as demais pelas menores nuvens
  até 12 cenas. Cada cena é lida em **20 m** (B04 vermelho, B08 NIR e SCL) e os pixels válidos
  são apenas SCL 4 (vegetação), 5 (não vegetado) e 6 (água), com B04/B08 > 0. A janela escolhida
  foi **27/12/2025 a 27/12/2026**; a cena de janeiro/2026 tinha apenas 0,78% de pixels válidos
  no recorte (borda de faixa), mas as demais cobrem o município e a mediana por célula exige
  ≥ 50% de pixels válidos em cada cena.
- NDVI = (B08 − B04) / (B08 + B04), limitado a [−1, 1]; agregação por média em cada célula de
  250 m; mediana entre as cenas válidas. `ndvi_valid_fraction` guarda a fração de cenas usadas.
  Resultado: todas as células com dados têm NDVI; média municipal 0,540.
- Brutos por cena em `data/raw/cobertura/ndvi/scenes/*.npz` (somas e contagens por célula).

### Landsat 8/9 — validação com LST

- Consulta STAC por cenas de verão (dez–mar) dos últimos 2 anos, plataformas `landsat-8/9`,
  nuvens < 60%, ordenadas por cobertura de nuvens. Para cada candidata (até 8) lê-se
  `lwir11` (ST_B10) e `qa_pixel` (janela de 30 m), converte-se `DN × 0,00341802 + 149 − 273,15`
  e mascaram-se nuvem/sombra/neve e **água**.
- O COG da cena `LC09_L2SP_217076_20250216_02_T1` veio com northing negativo e CRS EPSG:32623;
  o pipeline soma 10.000.000 m ao eixo Y e usa EPSG:32723 (UTM 23S). A janela é agregada à
  grade de 250 m com a transformação recortada.
- Cena escolhida: `LC09_L2SP_217076_20250216_02_T1` (16/02/2025 12:52 UTC, ~09:52 local,
  nuvens 0,37%, 98,6% das células do município válidas).
- Resultado resumido (detalhes e limitações em [VALIDACAO_LST.md](VALIDACAO_LST.md)):
  LST × NDVI tem Spearman **−0,845** nos bairros (−0,850 em 18.988 células); LST × anomalia
  do ar no snapshot de 27/12/2026 10:00 tem Spearman **−0,008**; os 10 bairros mais quentes no
  ar têm LST média +4,20 °C acima da média municipal contra +2,42 °C dos 10 mais frios.
  A LST corrobora o NDVI como indicador de superfície, mas não valida ponto a ponto a
  temperatura do ar (datas diferentes, rede esparsa, ar × superfície).
- Como a cena e o snapshot do ar são de datas diferentes, a comparação usa anomalias espaciais
  e é uma **corroboração**, não validação absoluta.

### Diagnóstico por bairro e covariável — achados

- **Correlações por bairro (27/12/2026, 20 snapshots de 01:00 a 19:00):** a correlação entre
  anomalia do ar e fração urbana variou de **−0,41** (madrugada) a **+0,24** (manhã, 07–10 h),
  voltando a ficar negativa à tarde/noite; controlando a altitude, o padrão se manteve. A
  correlação com NDVI foi negativa na maior parte do dia, mais forte à tarde/noite
  (**−0,58** às 13:00, **−0,64** às 16:00, **−0,65** às 18:45) e fraca de manhã (−0,055 às
  07:00). A fração arbórea não teve sinal estável. Interpretação: o NDVI é a covariável de
  cobertura mais consistente; a relação com “urbano” depende da hora, do vento/brisa e de como
  a classe urbana se distribui entre litoral e oeste. Os números são descritivos e variam a
  cada build; o painel mostra o valor do horário selecionado.
- **Covariável experimental (`--covariate`):** em build de teste com os mesmos 20 snapshots:
  - `urban`: ativa em **4/20** snapshots; nos demais, fallback por sinal incoerente (β urbano
    negativo nos horários com ≥ 8 estações reais) ou por poucas estações (6–7 reais no fim da
    tarde, mínimo 8);
  - `ndvi`: ativa em **4/20**; em todos os casos o LOO ficou **pior** que o modelo apenas com
    altitude (1,42 vs 1,24; 1,25 vs 1,10; 1,03 vs 0,90; 1,11 vs 0,98 °C);
  - `both`: ativa em **0/20** (sinal incoerente do termo urbano).
  Conclusão: o modo é útil para experimentação, mas não deve ser padrão; por isso
  `ILHAS_COVARIATE_MODE=off` e o modelo oficial continua altitude + IDW dos resíduos.
- **Resfriamento noturno:** definido como anomalia média da tarde (15–17 h) menos a da noite
  (20–23 h) no mesmo dia; só é calculado quando o build tem snapshots nas duas janelas. No
  build de 27/12/2026 até 19:00 ainda não havia janela noturna; o painel explica a ausência.

### Reprodução

```bash
uv run ilhas cobertura        # Uso do Solo 2019 + WorldCover + NDVI (12 cenas) → rio_cobertura_250m.npz
uv run ilhas lst              # cena Landsat + validação → rio_lst_250m.npz / rio_lst_validation.json
uv run ilhas build --covariate ndvi    # teste do modo experimental (padrão: off)
```

Os brutos ficam em `data/raw/cobertura/` e `data/raw/lst/` (não versionados); as referências
de 250 m e seus metadados são versionadas em `data/reference/` (CC BY 4.0 / dados públicos).

## 1. Alerta Rio / Geo-Rio

### 1.1 Página pública de estações

- URL: <https://websempre.rio.rj.gov.br/estacoes/>
- Acesso: HTTP 200 com User-Agent de navegador; não exige autenticação.
- Conteúdo: duas tabelas.
  - **Dados Pluviométricos**: 33 estações (05 min até 96 h, mês, TX-15).
  - **Dados Meteorológicos**: 8 estações meteorológicas com temperatura, umidade, pressão,
    ponto de orvalho, vento e direção.

Na captura de **27/12/2026, 16:00 (horário local)**, a tabela meteorológica mostrava:

| Nº | Estação | Temp. (°C) | Umidade (%) | Situação |
| --- | --- | --- | --- | --- |
| 19 | Barra/Riocentro | 33,8 | 85,0 | com temperatura |
| 20 | Guaratiba | 30,4 | 99,4 | com temperatura |
| 22 | Santa Cruz | 29,0 | 82,0 | com temperatura |
| 28 | Alto da Boa Vista | 28,8 | 99,4 | com temperatura |
| 32 | São Cristóvão | 32,4 | 75,8 | com temperatura |
| 1 | Vidigal | - | - | sem temperatura no momento |
| 11 | Irajá | - | - | sem temperatura no momento |
| 16 | Jardim Botânico | - | 65,7 | sem temperatura no momento |

A disponibilidade varia ao longo do dia; o pipeline inclui apenas leituras com temperatura
válida e exige pelo menos 3 observações reais para gerar um snapshot.

### 1.2 Relatórios de 15 minutos por estação

- URL: `http://websempre.rio.rj.gov.br/dados/meteorologicos/{id}/` (o HTTPS também funciona).
- Acesso: HTTP 200, sem login, para os IDs `1, 11, 16, 19, 20, 22, 28, 32`.
- Formato: tabela HTML com colunas
  `Dia | Hora | Direção Vento (graus) | Velocidade Vento (Km/h) | Temperatura (celsius) | Pressão (hPa) | Umidade (%)`.
- Na captura, cada página tinha **49 linhas** de 15 em 15 minutos, de `04:00` a `16:00` do dia
  operacional, totalizando **245 observações** nas 5 estações com temperatura.
- A página `.../estacoes/meteorologicos/24horas/{id}/` redireciona para `/accounts/login/`;
  por isso o conector usa os relatórios de 15 min, que são públicos.
- Os valores usam vírgula decimal e `-`/`ND` para ausentes.
- Horários são locais (`America/Sao_Paulo`).

O parser está em `src/ilhas_calor/sources/alerta.py` e é coberto por testes com HTML no mesmo
formato.

### 1.3 Coordenadas oficiais das estações

- FeatureServer:
  <https://pgeo3.rio.rj.gov.br/arcgis/rest/services/Geotecnia/Estacoes_AlertaRio/FeatureServer/0>
- Consulta usada:
  `/query?f=geojson&outFields=*&where=1%3D1&outSR=4326`
- Resultado: 33 pontos com `est` (nome), `cod` (1–33) e `endereço`.
- O campo `endereço` tem problema de codificação em alguns registros e o nome da estação 19
  aparece como “Barra/Rio Centro”; foi normalizado para “Barra/Riocentro”.
- Cópia versionada: `data/reference/alerta_estacoes.json` (33 estações, das quais 8 têm
  `has_temperature_sensor: true`).

O site principal `alertario.rio.rj.gov.br` respondeu com desafio Cloudflare no ambiente e não é
usado diretamente.

### 1.4 Download histórico (testado, não integrado ao build)

- Formulário: <http://websempre.rio.rj.gov.br/dados/pluviometricos/met/>
- Método: `GET` para obter cookie + `csrfmiddlewaretoken`; `POST` com `19-check=on&19-choice=2025`
  e o token.
- Resposta testada para **Barra/Riocentro, 2025**: `Content-Type: application/zip`,
  `Content-Disposition: filename=DadosMeteorologicos.zip`, 222.405 bytes, 12 arquivos
  `riocentro_YYYYMM_Met.txt` (um por mês, ~3,2 MB descompactados).
- Formato dos arquivos: texto UTF-8 com cabeçalho e linhas a cada 5 minutos:
  `Dia  Hora  HBV  Chuva  DirVento  VelVento  Temperatura  Pressao  Umidade`.
- Utilidade futura: climatologia, linha de base histórica e estudos de ilha de calor por
  período. Não entra no build atual, que é focado em snapshots horários do dia operacional.

### 1.5 Mapa de estações no ArcGIS

- Serviço: `https://pgeo3.rio.rj.gov.br/arcgis/rest/services/Geotecnia/Estacoes_AlertaRio/FeatureServer`
- Camada 0: “Estações Alerta Rio”, 33 pontos, SR `31983`; suporta consulta GeoJSON em `4326`.
- Copyright no serviço: Fundação Geo-Rio, PCRJ.

---

## 2. data.rio e ArcGIS municipal

### 2.1 API de catálogo

- Busca: `https://www.data.rio/api/search/v1/collections/dataset/items?q={termo}&limit=20`
- Retorna GeoJSON de metadados/`FeatureCollection` com `title`, `description`, `url`, `license`.
- Itens encontrados:
  - **Limite do Município do Rio de Janeiro** — id `3cd6efde472441aaa6c1ad25075190e1`,
    licença `CC-BY-4.0`;
  - **Limite de Bairros** — id `dc94b29fc3594a5bb4d297bee0c9a3f2`, 167 registros, `CC-BY-4.0`;
  - **Estacões Alerta Rio** — id `88b61c6abe424c049fdf83d27917602e`.
- O host `dadosabertos.rio.rj.gov.br` não aceitou conexão neste ambiente; o acesso bem-sucedido
  foi por `www.data.rio` e pelos serviços ArcGIS abaixo.

### 2.2 Camadas usadas

- Limite municipal (camada 0):
  `https://pgeo3.rio.rj.gov.br/arcgis/rest/services/Cartografia/Limites_administrativos/MapServer/0/query?f=geojson&outFields=*&where=1%3D1&outSR=4326`
  - 1 feição, MultiPolygon; área calculada em UTM 23S: **1.204,15 km²**.
- Bairros (camada 4):
  `https://pgeo3.rio.rj.gov.br/arcgis/rest/services/Cartografia/Limites_administrativos/MapServer/4/query?f=geojson&outFields=nome,regiao_adm,rp,codra&where=1%3D1&outSR=4326`
  - 167 feições; propriedades `nome`, `regiao_adm`, `rp`, `codra`.
- Simplificação aplicada nas cópias versionadas:
  - limite municipal: 25 m em UTM 23S → GeoJSON WGS84 com ~43 KB;
  - bairros: 35 m → GeoJSON WGS84 com ~184 KB.
- Os bairros são usados para identificar o bairro de cada estação e como camada opcional no
  mapa. O limite municipal é usado no recorte das faixas IDW.

---

## 3. INMET

### 3.1 Páginas interativas

- <https://tempo.inmet.gov.br/TabelaEstacoes/> é uma aplicação JavaScript que carrega dados via
  `POST https://apitempo.inmet.gov.br/estacao/front/` com reCAPTCHA (`grecaptcha.execute`).
- A página respondeu com script anti-bot; o fluxo não foi automatizado nem contornado.
- O portal oficial de dados (<https://portal.inmet.gov.br/dadoshistoricos>) publica ZIPs anuais
  das estações automáticas, opção futura para histórico.

### 3.2 Catálogo de estações automáticas

- URL: `https://apitempo.inmet.gov.br/estacoes/T`
- Acesso: HTTP 200 com **User-Agent identificado** (o servidor rejeita agentes genéricos).
- Resposta: lista JSON (258 KB na captura) com `CD_ESTACAO`, `DC_NOME`, `SG_ESTADO`,
  `VL_LATITUDE`, `VL_LONGITUDE`, `VL_ALTITUDE`, `CD_SITUACAO`, `SG_ENTIDADE` etc.
- 25 estações em `RJ`; testando ponto-dentro-do-polígono municipal, **4 estão no Rio**:

| Código | Nome | Latitude | Longitude | Altitude (m) | Situação |
| --- | --- | --- | --- | --- | --- |
| A652 | Rio de Janeiro — Forte de Copacabana | -22,988333 | -43,190556 | 25,59 | Operante |
| A636 | Rio de Janeiro — Jacarepaguá | -22,940000 | -43,402778 | 20,0 | Operante |
| A621 | Rio de Janeiro — Vila Militar | -22,861389 | -43,411389 | 30,43 | Operante |
| A602 | Rio de Janeiro — Marambaia | -23,050278 | -43,595556 | 12,0 | Operante |

  A627 (Niterói), A603 (Xerém/Duque de Caxias) e A601 (Seropédica) ficam fora do município e
  não foram incluídas.
- Cópia versionada: `data/reference/inmet_rio_estacoes.json`.

### 3.3 Observações horárias

- Rota: `https://apitempo.inmet.gov.br/token/estacao/{AAAA-MM-DD}/{AAAA-MM-DD}/{código}/{token}`
- Sem token:
  - `/estacao/{início}/{fim}/{código}` respondeu HTTP 204 sem corpo;
  - `/token/estacao/.../SEUTOKEN` respondeu HTTP 200 com o texto `CHAVE INVÁLIDA!`;
  - `/estacao/dados/...` respondeu HTTP 404.
- O token é solicitado ao INMET; projetos públicos de integração citam o e-mail
  `cadastro.act@inmet.gov.br` como canal de solicitação (confirme o canal oficial vigente).
- O token vai no **caminho da URL**. Por isso o conector:
  - não registra a URL em logs (`httpx` e `httpcore` ficam em nível WARNING);
  - não inclui a URL ou o token em mensagens de erro;
  - não grava o token em cache/manifesto.
- Implementação: `src/ilhas_calor/sources/inmet.py`. O parser espera uma lista de objetos com
  `DT_MEDICAO` (data), `HR_MEDICAO` (hora UTC, ex.: `1900`) e temperatura em `TEM_INS`,
  `TEM_MED` ou equivalente; sentinelas `9999` e valores não numéricos são descartados.
- A resposta real com token não foi obtida nesta entrega; o parsing e o fluxo autenticado são
  testados com payload simulado no formato documentado por integrações públicas do INMET.

---

## 4. Open-Meteo

- Site: <https://open-meteo.com/>; documentação: <https://open-meteo.com/en/docs>
- Previsão/atual (testado, sem chave):
  `https://api.open-meteo.com/v1/forecast?latitude=-22.9035&longitude=-43.1729&hourly=temperature_2m&past_days=2&forecast_days=1&timezone=America/Sao_Paulo`
  - retornou 72 horas (3 dias) para o ponto do Centro;
  - também aceita listas de coordenadas separadas por vírgula.
- Histórico (testado):
  `https://archive-api.open-meteo.com/v1/archive?latitude=-22.9068&longitude=-43.1729&start_date=2026-12-25&end_date=2026-12-26&hourly=temperature_2m&timezone=America/Sao_Paulo&format=csv`
  - retornou CSV horário com cabeçalho e dados de 25–26/12/2026.
- Licença: dados CC BY 4.0; uso não comercial gratuito até 10.000 chamadas/dia, com atribuição.
- **Uso no projeto:** apenas como referência do modelo para o Centro, anexada a cada snapshot
  (`model_reference_c`). Não é misturada às estações nem usada no IDW, pois é dado de modelo
  em grade, não uma medição de estação.

---

## 5. Alternativas avaliadas para aumentar a malha real

- **METAR de aeroportos** (Galeão, Santos Dumont, Afonsos, Santa Cruz, Jacarepaguá) via
  `aviationweather.gov/api/data/metar` (sem chave): temperaturas inteiras em graus Celsius,
  úteis como fonte complementar futura, mas com outra natureza de exposição/altura e
  duplicidade geográfica em relação às estações existentes. Não incluídas para manter o escopo
  nas fontes pedidas.
- **Sensores próprios**: caminho recomendado para chegar aos 12–15 pontos físicos. O formato de
  importação está documentado no README.
- **Temperatura de superfície (LST)** por satélite (Landsat/Sentinel): mede outra grandeza
  (pele da superfície) e não deve ser misturada com temperatura do ar das estações. Desde a
  atualização v4, a LST do Landsat 8/9 é usada apenas para validação espacial opcional
  (`uv run ilhas lst`); ver [VALIDACAO_LST.md](VALIDACAO_LST.md).
- **ZIPs históricos do INMET e download anual do Alerta Rio**: bons para linha de base
  climatológica, fora do escopo do mapa de snapshots atual.

## 6. Reprodução da preparação dos dados de referência

As camadas brutas foram baixadas dos endpoints das seções 1.3 e 2.2 e simplificadas com
`shapely` em UTM 23S (`EPSG:31983`):

- limite municipal: `simplify(25 m, preserve_topology=True)` e coordenadas arredondadas para
  5 casas decimais;
- bairros: `simplify(35 m, preserve_topology=True)` mantendo `nome`, `regiao_adm` e `rp`;
- estações Alerta: 33 registros convertidos de `properties.est/cod` para
  `{id, operator_id, name, latitude, longitude, address, has_temperature_sensor, source}`;
- estações INMET: filtro `SG_ESTADO == "RJ"` + ponto dentro do polígono municipal + seleção dos
  campos usados.

Os arquivos finais ficam em `data/reference/` e são versionados para que o pipeline funcione
offline.
