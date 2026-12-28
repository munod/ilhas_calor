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
- Do METAR também são extraídos **ponto de orvalho**, **QNH**, **vento** (direção e velocidade
  convertida de nós para km/h), **visibilidade** e **tempo significativo** (ex.: `-TSRA`,
  `VCSH`, `BR`). A umidade relativa dos aeródromos é calculada por Magnus-Tetens a partir de
  T/Td e marcada como **estimada** (`humidity_estimated=true`), pois T e Td têm resolução de
  1 °C; nas estações do Alerta Rio a umidade é medida.
- **TAF e avisos de aeródromo não são medições** e não entram no IDW. A previsão de máxima e
  mínima (`TX`/`TN`) é associada a cada estação METAR apenas para exibição (popup, card de
  pico previsto e diálogo), com data/hora local e a ressalva de que é previsão.

### 3.4 Cache e coleta

- METAR/REDEMET/NOAA: cache bruto com TTL de 15 min (`ILHAS_CACHE_TTL_MINUTES`). Dentro do TTL
  não há nova chamada de rede; `--no-cache` força coleta; `--offline` ignora o TTL. Se a coleta
  falhar e existir cache antigo, ele é usado como fallback.
- O servidor reconstrói o mapa a cada 20 min (`ILHAS_REFRESH_MINUTES`); portanto INMET/METAR
  não são consultados a cada minuto.
- Chaves da REDEMET e token do INMET são enviados em URL/query; os loggers `httpx` e
  `httpcore` ficam em WARNING e nenhuma mensagem de erro replica a URL.
- A sondagem TEMP do Galeão tem cache próprio de **6 h** (`ILHAS_SOUNDING_CACHE_MINUTES`), pois
  há apenas dois lançamentos por dia (00Z e 12Z); a categoria/avisos/TAF usam o mesmo TTL de
  15 min do METAR.

### 3.5 Previsão TAF e avisos de aeródromo

- Fonte: resposta de `/aerodromos/status/localidades/{SBGL,SBRJ,SBJR,SBSC,SBAF}` (REDEMET), uma
  chamada por build com cache de 15 min. Cada linha contém METAR + TAF + avisos.
- Do TAF são extraídos validade (`DDHH/DDHH`, com hora `24` normalizada para 00Z do dia
  seguinte), `TX` (máxima) e `TN` (mínima) com seus instantes UTC; escolhe-se a maior máxima e a
  menor mínima dentro da validade. Ex.: SBJR `TX40/2718Z` → 40 °C às 15:00 local.
- Esses valores são **previsão**, não observação; aparecem no popup da estação, num card de
  contexto (“Pico previsto · TAF”) e no diálogo. Sem chave REDEMET, TAF e avisos ficam ausentes
  e o fallback NOAA continua fornecendo apenas METAR.

### 3.6 Sondagem TEMP do Galeão (83746)

- Fonte: `/mensagens/temp?estacao=83746&data_ini=...&data_fim=...` (REDEMET), com partes
  TTAA/TTBB/TTCC/TTDD de 00Z (21:00 local) e 12Z (09:00 local). O build seleciona a sondagem
  mais recente já completa (margem de 15 min após o horário nominal) e não usa sondagens
  futuras em snapshots anteriores (sem look-ahead).
- Decodificação FM 35/WMO: temperatura `TTTa` em décimos, com sinal negativo quando `Ta` é
  ímpar; depressão do ponto de orvalho `DD` em décimos se ≤ 50, ou graus inteiros + 50 se > 50;
  alturas geopotenciais de TTAA convertidas pela tabela padrão (ex.: 850 hPa = 1000 + HHH;
  700 hPa = 3000 + HHH ou 2000 + HHH); níveis significativos de TTBB (pares `nnPPP TTTaDD` até
  `21212`) recebem altura por interpolação linear em `ln(pressão)` entre os níveis obrigatórios.
- **Gradiente da sondagem:** regressão linear de `T × z` usando todos os níveis entre a
  superfície e 850 hPa (obrigatórios + significativos), resultando em `Γsondagem = −inclinação·1000`
  (°C/km) e `R²`. Em 27/12 12Z: 5,58 °C/km, R² = 0,968, superfície 33,8 °C/1009 hPa.
- **Inversão:** entre os níveis até 600 m acima da estação, se a temperatura máxima exceder a
  superfície em mais de 0,2 °C e ocorrer acima de 30 m, marca-se `inversion=true` com
  profundidade e intensidade (`+ΔT`). O caso 12Z não apresentou inversão; uma mensagem 00Z
  sintética com 31,2 °C na superfície e 33,2 °C a 80 m é usada nos testes para validar a
  detecção.
- A sondagem é **diagnóstica** por padrão e aparece no diálogo com mini-gráfico T/Td × altitude.
  Quando há inversão, um aviso é adicionado aos avisos de build.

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
- **Modo `sounding` (experimental):** com `--lapse-mode sounding` /
  `ILHAS_LAPSE_MODE=sounding`, o Γ de um snapshot é o Γ da sondagem TEMP do Galeão
  (`Γsondagem`, seção 3.6) **somente** quando o horário de referência está entre o lançamento da
  sondagem e 12 h depois e 3,0 ≤ Γsondagem ≤ 9,5 °C/km. Fora dessa janela, ou sem sondagem
  disponível, usa-se o Γ fixo. Cada snapshot registra `lapse_rate_c_per_km` e `lapse_source`
  (`fixed`, `regression`, `sounding` ou `disabled`), e a linha de método do painel mostra o Γ
  efetivamente usado. O modo é experimental porque há apenas duas sondagens por dia, em um
  único ponto (Galeão), e o gradiente da camada superficial pode diferir do gradiente entre a
  superfície e 850 hPa; por isso o padrão permanece `fixed` em 6,5 °C/km. O LOO deve ser
  acompanhado: em 27/12/2026 o modo `sounding` melhorou o MAE às 18:00 (0,98 °C contra 1,23 °C
  do IDW puro) mas piorou às 09:00 (1,79 °C contra 1,62 °C), reforçando o caráter experimental.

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

## 6A. Cobertura da terra, NDVI e diagnóstico por bairro

O diagnóstico é **descritivo** e não altera o IDW. Ele cruza a anomalia térmica de cada
horário com três camadas abertas, todas alinhadas à grade de 250 m (`EPSG:31983`):

| Camada | Fonte / resolução | O que entra no raster de referência |
| --- | --- | --- |
| Uso e cobertura | Uso do Solo 2019 (data.rio/IPP, 1:10.000, 14.797 polígonos) | Frações de área urbana, arbórea, herbácea/agrícola, água, solo exposto e outros, obtidas por rasterização em 10 m e contagem exata de 25 × 25 subcélulas por célula. |
| Conferência | ESA WorldCover 2021 v200 (10 m) | Frações de construído, arbóreo e água; concordância r = 0,90 (urbano) e r = 0,86 (arbóreo) com o uso do solo municipal. Também é fallback se o ArcGIS falhar. |
| Vigor da vegetação | Sentinel-2 L2A (20 m, Earth Search/AWS) | NDVI = (B08 − B04)/(B08 + B04), máscara SCL {4, 5, 6}, mediana de até 12 cenas mensais em 12 meses; exige ≥ 50% de pixels válidos por célula em cada cena. |

O **MapBiomas** foi o candidato inicial, mas o bucket público respondeu HTTP 403 para acesso
anônimo em 27/12/2026; a tentativa fica registrada nos metadados e a fonte não é usada. O
detalhamento das fontes, classes e testes está em `docs/FONTES.md` (atualização v4).

**Raster de referência.** `data/reference/rio_cobertura_250m.npz` tem a mesma forma e eixos do
DEM (153 × 292). Canais: `urban_fraction`, `tree_fraction`, `herbaceous_fraction`,
`water_fraction`, `bare_fraction`, `other_fraction`, `ndvi_mean`, `ndvi_valid_fraction`,
`wc_built_fraction`, `wc_tree_fraction` e `wc_water_fraction`. O JSON de metadados guarda
fontes, datas, mapeamento de classes, concordância com o WorldCover, cenas NDVI usadas,
checksum e avisos. Gera-se com `uv run ilhas cobertura`; o build normal só lê o `.npz` (sem
rede).

**Estatística por bairro.** Para cada snapshot, as células de 250 m com centro dentro de cada
bairro são agregadas por média simples (células de igual área): temperatura média, anomalia
média, anomalia mínima/máxima, altitude média, frações de cobertura e NDVI. Células sem bairro
ou sem cobertura ficam fora das médias. O total de bairros com células é 167; nas correlações
entram apenas bairros com área ≥ 0,5 km² (159 no build de referência).

**Correlações.** Para cada horário calcula-se, entre bairros:

- Pearson e Spearman da anomalia média com `urban_fraction`, `tree_fraction`, `ndvi_mean` e
  `mean_elevation_m`;
- correlação parcial com cobertura controlando a altitude média do bairro
  (`r_xy·z = (r_xy − r_xz·r_yz) / sqrt((1 − r_xz²)(1 − r_yz²))`);
- anomalia média por estrato de célula: urbano ≥ 80% e < 40%; arbóreo ≥ 50% e < 10%;
- **resfriamento relativo**: para o dia mais recente que tenha ao menos um snapshot entre
  15–17 h e outro entre 20–23 h, `anomaly_drop = anomalia_tarde − anomalia_noite` por bairro
  (positivo = o bairro perde mais anomalia à noite, ou seja, resfria relativamente mais rápido);
  também é guardada a queda absoluta de temperatura. Sem as duas janelas, o campo fica ausente
  e o painel informa o motivo.

> **Leitura correta:** bairros vizinhos não são amostras independentes (autocorrelação
> espacial); por isso não são reportados p-valores, apenas tamanho de efeito. A altitude é
> confundidor forte (florestas estão nos maciços) e entra nas correlações parciais. Em
> 27/12/2026 o NDVI foi a variável mais consistente (correlação negativa, mais forte à
> tarde/noite), enquanto a correlação com a fração urbana mudou de sinal ao longo do dia
> (−0,41 na madrugada, +0,24 às 10:00, negativa à tarde/noite). Os valores são recalculados a
> cada build.

Os resultados ficam em `snapshots/{id}/bairros.json` (tabela e resumos), no manifesto do
snapshot (`diagnostics`) e em `context.diagnostics.night_cooling`. As camadas temáticas do mapa
(anomalia por bairro, cobertura urbana, arborização e NDVI) usam a mesma tabela; o seletor só
aparece quando a cobertura está disponível.

## 6B. Covariável na interpolação (experimental)

O modo `--covariate off|urban|ndvi|both` (padrão **off**) estende o modelo de resíduos:

```text
T(x) = α − Γ·z(x) + Σ β_k·f_k(x) + IDW(r)(x),    r_i = T_i − modelo(x_i)
```

- **Covariáveis:** `f_urban(x)` = fração urbana e `f_ndvi(x)` = NDVI, ambas suavizadas em
  disco de raio **500 m** (média móvel que ignora NaNs; grade de 13 células na resolução de
  250 m). A suavização é usada tanto na grade quanto nas estações, para coerência espacial.
- **Ajuste:** apenas em **estações reais** (cidade e borda; sensores de demonstração nunca
  entram em α ou β). Reduz-se `y_i = T_i + Γ·z_i` e ajusta-se `y = α + Σ β_k·z_fk`, com
  covariáveis padronizadas (média 0, desvio 1 nas estações de treino) e regularização ridge
  `λ = 1` (intercepto não penalizado). `α` é a média de `y` nas estações reais; o efeito das
  covariáveis na grade é limitado a **±4 °C**.
- **Salvaguardas (fallback para altitude + IDW, com motivo registrado):** menos de 8 estações
  reais; menos de 3 reais no município; covariável com desvio-padrão abaixo de 0,08 (urbano)
  ou 0,05 (NDVI); sinal estimado contra a expectativa física (β urbano ≥ 0, β NDVI ≤ 0);
  LOO indisponível. Cada snapshot guarda `covariate.active`, `reason`, termos, `r2`,
  coeficientes e o LOO.
- **Reconstrução:** os resíduos de todas as estações usadas no IDW (inclusive demo e borda)
  são calculados em relação ao modelo ajustado; a grade recebe `α − Γ·z(x) + efeito(x)`,
  limitado, mais o IDW dos resíduos. Com β = 0, o modelo é o mesmo do lapse atual, exceto que
  α passa a ser a média apenas das estações reais.
- **Validação LOO:** para cada estação avaliada, o modelo é **reajustado sem ela** (α e β com
  as demais estações reais) e a previsão é feita no ponto retirado; `validation.mae_c` passa a
  ser o LOO com covariável, `elevation_only_mae_c` é o LOO só com altitude e `baseline_mae_c`
  é o IDW puro. O campo `validation.covariate_adjusted` indica se a covariável foi aplicada.
- **Resultado do teste (20 snapshots de 27/12/2026):** `urban` ativo em 4/20 (sinal incoerente
  nos demais horários com ≥ 8 estações; fallback por falta de estações à tarde/noite);
  `ndvi` ativo em 4/20, mas com LOO pior que o modelo só com altitude em todos
  (1,42 vs 1,24; 1,25 vs 1,10; 1,03 vs 0,90; 1,11 vs 0,98 °C); `both` ativo em 0/20. Com
  10–13 pontos reais, o risco de sobreajuste é alto; por isso o modo permanece experimental,
  desligado por padrão, e não é usado para alterar o mapa oficial.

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

### 7.3 Validação espacial com LST (Landsat 8/9)

- **Papel:** validação independente e opcional (`uv run ilhas lst`), fora do build e do IDW.
  Mede **temperatura de superfície**, não temperatura do ar a 2 m; serve para confrontar o
  padrão espacial do mapa e da cobertura da terra.
- **Cena:** Landsat 8/9 Collection 2 Level-2, banda `ST_B10` (30 m), catálogo STAC do
  Planetary Computer; cenas de verão (dez–mar) dos últimos dois anos, ordenadas por nuvens,
  até 8 candidatas, escolhendo a primeira com ≥ 55% das células do município válidas.
- **Máscara e conversão:** `QA_PIXEL` remove nuvem, cirrus, nuvem dilatada, sombra e neve;
  água (bit 7) é excluída; `T(°C) = DN × 0,00341802 + 149 − 273,15`. A cena de referência
  (16/02/2025 12:52 UTC, ~09:52 local) teve 98,6% das células válidas. O COG veio com northing
  negativo rotulado como EPSG:32623; o pipeline o corrige para UTM 23S somando 10.000.000 m.
- **Comparação:** agrega-se a LST à grade de 250 m (média e fração válida ≥ 50%) e comparam-se
  **anomalias espaciais** (desvio da média municipal) com o snapshot do ar de relógio local
  mais próximo da passagem (aqui, 27/12/2026 10:00, diferença de 8 min) e com a cobertura.
- **Métricas:** Spearman/Pearson entre bairros (área ≥ 1 km² e ≥ 4 células válidas),
  correlação parcial controlando altitude, correlações em células de 250 m e contraste entre
  os 10 bairros mais quentes e os 10 mais frios (por ar e por LST).
- **Resultado (captura de 27/12/2026):** 138 bairros; LST × NDVI Spearman **−0,845** nos
  bairros (−0,850 em 18.988 células); LST × anomalia do ar **−0,008**; LST × urbano −0,273;
  LST × altitude −0,551. Os 10 bairros mais quentes no ar tiveram LST +4,20 °C contra
  +2,42 °C dos 10 mais frios (+1,78 °C). Conclusão: a LST corrobora o NDVI como indicador de
  superfície, mas não valida ponto a ponto a temperatura do ar (datas diferentes, rede esparsa,
  ar × superfície). O cartão aparece no diálogo “Fontes e método” quando há validação.
- **Limitações:** uma cena de verão não representa a climatologia; datas diferentes entre cena
  e snapshot; resolução nativa de 30 m (100 m no sensor); correlações espacialmente
  autocorrelacionadas. Detalhes em [VALIDACAO_LST.md](VALIDACAO_LST.md).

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
8. **TAF:** máxima/mínima previstas são previsão de aeródromo (graus inteiros, validade própria),
   não medição; podem estar defasadas em relação ao horário selecionado e só existem quando a
   REDEMET responde.
9. **Sondagem TEMP:** há apenas 00Z/12Z no Galeão; o gradiente superfície–850 hPa pode ser
   diferente do gradiente local da camada urbana, e inversões noturnas/da manhã reduzem a
   validade do lapse. O modo `sounding` é experimental e limitado a 12 h após o lançamento.

10. **Cobertura da terra:** as frações urbanas/arbóreas vêm do Uso do Solo **2019**
    (1:10.000) e o WorldCover é de 2021; o NDVI é uma mediana de 12 meses (2025–2026). O
    MapBiomas C10 não estava acessível (HTTP 403) e não foi usado. As camadas explicam o padrão
    espacial, mas não capturam mudanças recentes de uso do solo.
11. **Diagnóstico por bairro:** correlações entre bairros são descritivas e não provam
    causalidade; a autocorrelação espacial infla a aparente significância. O sinal da fração
    urbana varia ao longo do dia e o NDVI é a variável mais consistente. O resfriamento noturno
    só existe quando o build contém snapshots da tarde e da noite no mesmo dia.
12. **Covariável experimental:** com 10–13 estações reais, o ajuste de β é instável e o LOO
    pode piorar; o modo não é padrão, faz fallback com frequência e não deve ser interpretado
    como relação causal entre cobertura e temperatura do ar.
13. **Validação com LST:** mede temperatura de superfície de uma cena de verão de outra data;
    não é validação absoluta da temperatura do ar. A correlação geral com a anomalia do ar foi
    nula na captura; apenas o contraste entre extremos e a forte relação com o NDVI foram
    coerentes.
14. **WorldCover e NDVI:** o WorldCover é usado como conferência/fallback; o NDVI pode ter
    lacunas em células com poucas cenas válidas (nuvens/faixa) e não distingue árvore de
    gramado sozinho — por isso é lido junto com as frações do uso do solo.

## 9. Reprodutibilidade

```bash
uv sync
uv run ilhas dem          # opcional: regenera o DEM de referência a partir dos tiles
uv run ilhas cobertura    # opcional: regenera cobertura/NDVI (Uso do Solo 2019 + WorldCover + Sentinel-2)
uv run ilhas build        # coleta + processamento + manifesto
uv run ilhas lst          # opcional: validação espacial com LST do Landsat 8/9
uv run pytest -q          # 76 testes
```

- Cadastros, geometrias, DEM, cobertura/NDVI e LST de referência em `data/reference/` são
  versionados; dados brutos e processados não. Cada raster de referência tem checksum SHA-256
  e metadados JSON (`rio_dem_250m_meta.json`, `rio_cobertura_250m_meta.json`,
  `rio_lst_250m_meta.json`).
- Sensores de demonstração são determinísticos (curva diurna + deslocamentos fixos), mas o
  conjunto de snapshots depende dos dados reais coletados no momento do build.

## Referências e documentação de apoio

- Shepard, D. (1968). *A two-dimensional interpolation function for irregularly-spaced data*.
  Proceedings of the 1968 ACM National Conference (IDW).
- Atmosfera padrão / gradiente térmico vertical de 6,5 °C/km (referência ambiental usual).
- SRTM / Skadi Terrain Tiles: <https://registry.opendata.aws/terrain-tiles/>.
- REDEMET/DECEA — API e mensagem METAR: <https://ajuda.decea.mil.br/artigos/api-redemet-mensagem-metar>.
- REDEMET/DECEA — Aeródromos Status e Mensagem TAF:
  <https://ajuda.decea.mil.br/base-de-conhecimento/api-redemet-aerodromos-status/> e
  <https://ajuda.decea.mil.br/artigos/api-redemet-mensagem-taf>.
- REDEMET/DECEA — Mensagem TEMP (sondagem): <https://ajuda.decea.mil.br/artigos/api-redemet-mensagem-temp>.
- WMO — Código TEMP (FM 35) e tabelas de codificação de temperatura/altura (referenciadas em
  guias de decodificação de sondagens, ex.: Met Office Factsheet 13 e WXP).
- NOAA/NWS Aviation Weather Center — Data API: <https://aviationweather.gov/data/api/>.
- Open-Meteo — Documentação: <https://open-meteo.com/en/docs>.
- INMET — Portal e Tabela de Estações: <https://portal.inmet.gov.br/> e
  <https://tempo.inmet.gov.br/TabelaEstacoes/>.
- data.rio — Limites administrativos: <https://www.data.rio/>.
- Alerta Rio / Geo-Rio: <https://websempre.rio.rj.gov.br/estacoes/>.

- Uso do Solo 2019 (data.rio / IPP): <https://pgeo3.rio.rj.gov.br/arcgis/rest/services/Cartografia/Uso_do_Solo/MapServer/10>.
- ESA WorldCover 2021 v200: <https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/>.
- Sentinel-2 L2A / Earth Search: <https://earth-search.aws.element84.com/v1>.
- Landsat Collection 2 Level-2 / Planetary Computer: <https://planetarycomputer.microsoft.com/dataset/landsat-c2-l2>.
