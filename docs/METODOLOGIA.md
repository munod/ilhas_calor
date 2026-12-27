# Metodologia

Este documento descreve o tratamento dos dados e as escolhas matemáticas do mapa. Ele reflete
o que está implementado em `src/ilhas_calor/pipeline.py`, `processing/` e `sources/`. Números
citados como exemplo vêm do snapshot de **27/12/2026 17:15** (manifesto gerado em
`2026-12-27T20:38:35Z`); eles mudam a cada atualização.

## 1. Escopo e grandeza

O mapa representa **temperatura do ar próxima à superfície** (abrigo meteorológico, ~1,5–2 m)
estimada por interpolação espacial de estações pontuais. Não é temperatura de superfície (LST
de satélite), que mede a pele do solo/dossel e exigiria outro método.

O recorte é o município do Rio de Janeiro (limite oficial do data.rio, ~1.204 km²). Células
fora do município não são exibidas, mas o campo interpolado é calculado em uma grade retangular
que cobre o bounding box com margem e depois recortado.

## 2. Rede observacional

| Fonte | Estações usadas | Resolução temporal | Resolução térmica | Papel |
| --- | --- | --- | --- | --- |
| **Alerta Rio / Geo-Rio** | 5 com temperatura na captura: Barra/Riocentro, Guaratiba, Santa Cruz, Alto da Boa Vista, São Cristóvão (das 8 meteorológicas) | 15 min | 0,1 °C | Rede urbana principal; define o último retrato completo. |
| **METAR/SPECI — REDEMET (ou NOAA no fallback)** | SBGL Galeão, SBRJ Santos Dumont, SBJR Jacarepaguá, SBSC Santa Cruz, SBAF Afonsos | horária + SPECI | 1 °C (inteiro) | Cobertura em aeródromos; alta disponibilidade de sensores. |
| **INMET (opcional, com token)** | A652 Forte de Copacabana, A636 Jacarepaguá, A621 Vila Militar, A602 Marambaia (município); A603 Xerém e A601 Seropédica (borda) | horária (`TEM_INS`) | 0,1 °C | Complementa a malha; as duas de borda reduzem efeito de borda no IDW. |
| **Sensores próprios** | `data/sensors.csv` | definida pelo operador | definida pelo operador | Caminho recomendado para 12–15 pontos físicos. |
| **Demonstração** | 7 sensores sintéticos (Irajá, Madureira, Campo Grande, Ilha do Governador, Copacabana, Tijuca, Santa Teresa) | igual aos horários de referência | 0,1 °C (fictício) | Apenas completa a malha até 12 pontos no município; marcados em toda a interface. |

Coordenadas: Alerta Rio pelo FeatureServer oficial (ArcGIS/Geo-Rio); aeródromos versionados em
`data/reference/redemet_aerodromos.json`; INMET pelo catálogo oficial. A altitude de todas as
estações é amostrada no mesmo DEM usado na grade, independentemente da altitude cadastrada.

**Contagem para a meta:** `city_real_station_count` considera apenas estações reais dentro do
município. Estações de borda entram no IDW e nos totais técnicos, mas não na meta de 12–15
pontos nem nas métricas de validação. Sensores de demonstração completam até 12 pontos no
município; quando `city_real_station_count ≥ 12`, nenhum é usado.

## 3. Coleta, sincronização e controle de qualidade

### 3.1 Horários de referência

- São candidatos todos os **horários cheios** (minuto 0) com observações reais de qualquer
  fonte, mais o **último retrato completo do Alerta Rio** (horário mais recente com a maior
  cobertura de estações dessa fonte; atualizações parciais logo após a hora cheia não
  substituem um retrato completo). Se não houver Alerta Rio, ficam apenas os horários cheios.
- Um candidato só vira snapshot se tiver ao menos **3 observações reais de estações do
  município** (`min_stations_for_surface`). Demonstração e borda não satisfazem esse mínimo
  sozinhas.

### 3.2 Casamento temporal

| Fonte | Regra |
| --- | --- |
| Alerta Rio | Leitura no minuto exato do horário de referência. |
| Sensores próprios | Leitura mais próxima do horário de referência, dentro de ±8 min (`sensor_window_minutes`). |
| INMET e METAR/SPECI | Em horário cheio: relatório mais recente de cada estação com `observed_at ≤ referência` e defasagem ≤75 min. No snapshot extra fora da hora cheia: defasagem ≤20 min (ex.: METAR de 17:00 em 17:15). |

O relógio local é `America/Sao_Paulo` (UTC−3, sem horário de verão atualmente). O Alerta Rio
publica horários locais; INMET e METAR publicam em UTC e são convertidos (`HR_MEDICAO`/data
para INMET; `obsTime` da NOAA ou `DDHHMMZ` do corpo METAR para os aeródromos). A defasagem
escolhida é registrada em `lag_minutes` e exibida no popup (“Leitura 17:00 · −15 min”).

### 3.3 Controle de qualidade

- Temperatura finita e entre **−10 °C e 55 °C**; umidade entre 0 e 100% (caso contrário, fica
  ausente). Sentinelas como `9999` do INMET, `-`, `ND` e `/////` do METAR são descartadas.
- Até uma leitura por estação e horário; duplicatas de sensor próprio mantêm a última válida.
- Não há remoção automática de outliers espaciais: com 10–14 estações, uma estação costeira
  ou de topo pode ser um sinal real de microclima. O LOO e os avisos tornam o erro visível.
- O parser METAR lê o grupo `TT/DD` (com prefixo `M` para negativos), prioriza o relatório mais
  recente até a referência e trata SPECI como qualquer outro relatório datado.

### 3.4 Cache e coleta

- METAR/REDEMET/NOAA: cache bruto com TTL de 15 min (`ILHAS_CACHE_TTL_MINUTES`). Dentro do TTL
  não há nova chamada de rede; `--no-cache` força coleta; `--offline` ignora o TTL. Se a coleta
  falhar e existir cache antigo, ele é usado como fallback.
- O servidor reconstrói o mapa a cada 20 min (`ILHAS_REFRESH_MINUTES`); portanto INMET/METAR
  não são consultados a cada minuto.
- Chaves da REDEMET e token do INMET são enviados em URL/query; os loggers `httpx` e
  `httpcore` ficam em WARNING e nenhuma mensagem de erro replica a URL.

## 4. Correção altimétrica (SRTM + lapse rate)

### 4.1 Modelo digital de elevação

- Fonte: **SRTM / Skadi Terrain Tiles (Mapzen) via AWS Open Data**, tiles HGT de 1 arco-segundo
  (grade 3601 × 3601, ~30 m): `S23W043`, `S23W044`, `S24W043`, `S24W044`.
- O raster de referência (`data/reference/rio_dem_250m.npz`) tem 153 × 292 células alinhadas à
  grade do IDW em UTM 23S (`EPSG:31983`), com 1,5 célula de margem; elevações de 0 a 982,8 m
  (valores negativos/oceano são limitados a 0).
- Amostragem: bilinear. Para outras resoluções de grade, o raster de 250 m é reamostrado
  bilinearmente; para altitudes de estação, usa-se o mesmo raster.

Exemplos de altitude amostrada: Alto da Boa Vista 358 m, Afonsos 27 m, São Cristóvão 10,7 m,
Galeão 9,5 m, Guaratiba 5,0 m, Santa Cruz 4,4 m, Barra/Riocentro 4,3 m, Santos Dumont 3,7 m,
Jacarepaguá 3,2 m, Xerém 2,4 m, Seropédica 33 m.

### 4.2 Redução ao nível do mar e reconstrução

Sejam `Tᵢ` a temperatura observada, `zᵢ` a altitude da estação e `Γ` o gradiente térmico
vertical (positivo para resfriamento com a altitude):

```text
Sᵢ = Tᵢ + Γ zᵢ                  (temperatura reduzida ao nível do mar)
S̄  = média(Sᵢ)                  (entre as estações usadas no snapshot)
rᵢ = Sᵢ − S̄                     (resíduo reduzido)
r(x) = Σ wᵢ(x) rᵢ / Σ wᵢ(x)      (IDW dos resíduos; em estação exata, rᵢ)
T(x) = S̄ − Γ z(x) + r(x)
```

Em `x = xⱼ` (uma estação), `r(xⱼ) = rⱼ`, logo `T(xⱼ) = Tⱼ`. O IDW deixa de espalhar
radialmente uma estação fria de altitude e passa a esfriar a grade onde o terreno é alto,
preservando o aquecimento relativo das baixadas urbanas.

- **Γ padrão:** 6,5 °C/km (gradiente ambiental padrão), configurável por
  `ILHAS_LAPSE_RATE_C_PER_KM` ou `--lapse-rate`; `--no-lapse` zera Γ e reduz ao IDW puro.
- **Diagnóstico empírico:** para cada snapshot com pelo menos 5 estações reais no município e
  amplitude de altitude ≥ 80 m, ajusta-se `T = a + b·z` por mínimos quadrados e registra-se
  `Γemp = −b·1000` em `empirical_lapse_c_per_km`. Com 27/12 17:15, Γemp = 9,57 °C/km.
- **Modo regressão:** com `--lapse-mode regression` / `ILHAS_LAPSE_MODE=regression`, usa-se
  Γemp como Γ do snapshot somente se houver pelo menos 6 estações reais no município e
  3,0 ≤ Γemp ≤ 9,5 °C/km; caso contrário, mantém-se o Γ fixo. O padrão é `fixed`, pois com
  poucos pontos a regressão pode confundir altitude com aquecimento urbano (a própria
  regressão empírica acima é mais íngreme que o gradiente ambiental).

## 5. IDW, grade e faixas térmicas

O método é o **Inverse Distance Weighting** (Shepard, 1968), aplicado aos resíduos `rᵢ`:

```text
wᵢ(x) = 1 / dᵢ(x)^p,   p = 2 (padrão; configurável com --power)
```

- Coordenadas e distâncias em **UTM zona 23S** (`EPSG:31983`), em metros. Em coincidência
  exata (`d < 10⁻⁶ m`), usa-se o valor da estação.
- Grade regular de **250 m** (`--grid` ajusta), ancorada em múltiplos do espaçamento, cobrindo
  o bounding box municipal com 1,5 célula de margem. Em 250 m são 153 × 292 = 44.676 nós.
- **Faixas absolutas:** 9 intervalos de 2 °C com limites fixos em 22, 24, 26, 28, 30, 32, 34 e
  36 °C (`<22` e `≥36` abertos), cores sequenciais de azul a vermelho.
- **Contornos:** `contourpy` gera os polígonos de cada faixa; `shapely` faz união, recorte pelo
  limite municipal (UTM), simplificação de 18 m (`preserve_topology=True`), validação e
  conversão para WGS84 com 6 casas decimais. Faixas com área < 0,005 km² são descartadas.
- As faixas presentes cobrem o município; a soma das áreas difere da área total em < 2% por
  causa da simplificação. A área de cada faixa (`area_km2`) é calculada em UTM.

## 6. Anomalia térmica

- **Base:** `T̄área` = média aritmética de `T(x)` sobre os centroides de células de 250 m
  dentro do limite municipal (células de igual área em UTM). É armazenada em `city_mean_c`.
- **Anomalia:** `A(x) = T(x) − T̄área`. A média de `A` sobre a máscara municipal é zero por
  construção (a menos de arredondamentos e recorte dos contornos).
- **Faixas:** 8 intervalos de 1 °C: `< −3`, `−3 a −2`, `−2 a −1`, `−1 a 0`, `0 a +1`,
  `+1 a +2`, `+2 a +3`, `≥ +3 °C`, em paleta divergente azul → cinza-azulado → amarelo →
  laranja → vermelho.
- **Estações:** `anomaly_c = Tᵢ − T̄área` (pode ser calculada para qualquer estação). No modo
  anomalia, os rótulos e popups usam a anomalia; a temperatura absoluta continua no popup.
- A anomalia inclui o efeito do relevo corrigido: maciços aparecem negativos e baixadas
  urbanas/portuárias positivas. Ela não é uma anomalia climática histórica (não subtrai
  normal climatológica).

## 7. Validação e incerteza

### 7.1 Leave-one-out (LOO)

- Avaliadas apenas as **estações reais do município** (`evaluate_indices`). Estações de borda
  e sensores sintéticos permanecem no conjunto de previsão, mas não entram nas métricas.
- Para cada estação retirada `i`, recalcula-se o modelo sem ela — inclusive `S̄` — e prevê-se
  `T̂ᵢ`; o erro é `eᵢ = T̂ᵢ − Tᵢ`.
- Métricas: `MAE = mean(|e|)`, `RMSE = sqrt(mean(e²))`, `viés = mean(e)` e erro absoluto
  máximo. Com menos de 2 estações avaliadas, as métricas ficam nulas.
- **Baseline:** o mesmo LOO é calculado com IDW puro (Γ = 0) nas mesmas estações
  (`baseline_mae_c`), permitindo ver o ganho da correção altimétrica.
- Exemplo (27/12/2026 17:15, n = 10): MAE **0,99 °C** e RMSE 1,21 °C com lapse; IDW puro
  MAE **1,21 °C**. O LOO é indicativo: 10 pontos não permitem inferência robusta e o erro
  depende do dia e da configuração da rede.

### 7.2 Cobertura espacial e defasagem

- Para cada célula do município calcula-se a distância à estação mais próxima (KDTree). O
  painel exibe a **distância máxima** (`max_distance_km`) e o manifesto guarda também a média.
  Acima de 6 km, o card é destacado e um aviso é adicionado ao snapshot.
- `max_lag_minutes` registra a maior defasagem entre leitura e horário de referência; acima de
  5 min, gera aviso. Em 27/12 17:15, METAR/INMET de 17:00 entram com 15 min de defasagem.

## 8. Limitações e uso responsável

1. **Escala:** a rede tem ~10–14 pontos reais; a grade de 250 m é uma representação visual, não
   uma medida de quarteirão. Não use o mapa para decisões de saúde, engenharia ou seguros sem
   validação local.
2. **Lapse fixo:** 6,5 °C/km é uma referência; em dias de inversão térmica, brisa forte ou
   atmosfera instável o gradiente real difere. O modo regressão é uma alternativa, mas ruidosa.
3. **Topos:** acima de ~900 m a extrapolação do lapse pode esfriar demais; a altitude máxima do
   DEM no Rio é 982,8 m.
4. **Aeródromos:** METAR tem resolução de 1 °C, horário e localização aeroportuária (pista,
   área aberta, às vezes junto à costa). Isso difere de uma estação de bairro denso.
5. **Chuva e mudanças rápidas:** frentes frias, pancadas e brisa marinha alteram a temperatura
   em minutos; a interpolação de horários defasados em até 15–20 min não captura isso.
6. **Demonstração:** sensores sintéticos existem só para exercitar a interface; seus valores
   não têm validade científica e são sinalizados em todos os canais.
7. **Anomalia:** é espacial e instantânea; não substitui anomalia climatológica (dia/mês) nem
   índice de ilha de calor urbana baseado em estação rural de referência.

## 9. Reprodutibilidade

```bash
uv sync
uv run ilhas dem          # opcional: regenera o DEM de referência a partir dos tiles
uv run ilhas build        # coleta + processamento + manifesto
uv run pytest -q          # 35 testes
```

- Cadastros e geometrias em `data/reference/` são versionados; dados brutos e processados não.
- O DEM inclui checksum SHA-256 e metadados em `data/reference/rio_dem_250m_meta.json`.
- Sensores de demonstração são determinísticos (curva diurna + deslocamentos fixos), mas o
  conjunto de snapshots depende dos dados reais coletados no momento do build.

## Referências e documentação de apoio

- Shepard, D. (1968). *A two-dimensional interpolation function for irregularly-spaced data*.
  Proceedings of the 1968 ACM National Conference (IDW).
- Atmosfera padrão / gradiente térmico vertical de 6,5 °C/km (referência ambiental usual).
- SRTM / Skadi Terrain Tiles: <https://registry.opendata.aws/terrain-tiles/>.
- REDEMET/DECEA — API e mensagem METAR: <https://ajuda.decea.mil.br/artigos/api-redemet-mensagem-metar>.
- NOAA/NWS Aviation Weather Center — Data API: <https://aviationweather.gov/data/api/>.
- Open-Meteo — Documentação: <https://open-meteo.com/en/docs>.
- INMET — Portal e Tabela de Estações: <https://portal.inmet.gov.br/> e
  <https://tempo.inmet.gov.br/TabelaEstacoes/>.
- data.rio — Limites administrativos: <https://www.data.rio/>.
- Alerta Rio / Geo-Rio: <https://websempre.rio.rj.gov.br/estacoes/>.
