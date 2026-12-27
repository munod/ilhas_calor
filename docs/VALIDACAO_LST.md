# Validação espacial com LST (Landsat 8/9)

Este documento registra a validação **opcional** do padrão espacial do mapa com temperatura de
superfície (LST). Ela não entra no IDW, no build padrão nem nas métricas LOO: é uma
corroboração independente da camada de cobertura da terra e um teste de plausibilidade dos
hotspots.

> **LST ≠ temperatura do ar a 2 m.** O satélite mede a pele da superfície (telhados, asfalto,
> copa das árvores), que responde à radiação solar e tem inércia térmica diferente do ar. A
> comparação é feita entre **anomalias espaciais** (desvio da média municipal) e não entre
> valores absolutos.

## Como rodar

```bash
uv run ilhas cobertura        # gera a referência de cobertura/NDVI (uma vez, com internet)
uv run ilhas build            # gera os snapshots e o diagnóstico por bairro
uv run ilhas lst              # baixa uma cena Landsat de verão e valida contra o build atual
uv run ilhas build            # inclui o cartão de validação no manifesto
```

`--offline` reutiliza a cena em `data/raw/lst`; `--start AAAA-MM-DD` e `--end AAAA-MM-DD`
restringem a busca. A cena escolhida, o raster de 250 m e o JSON da validação ficam em
`data/reference/rio_lst_250m.npz`, `rio_lst_250m_meta.json` e `rio_lst_validation.json`.

## Cena e pré-processamento (captura de 27/12/2026)

- **Fonte:** Landsat 9 Collection 2 Level-2 (`ST_B10`, temperatura de superfície, 30 m),
  via catálogo STAC do Microsoft Planetary Computer; WRS path/row **217/076**.
- **Seleção:** cenas de verão (dez–mar) dos últimos dois anos, ordenadas por cobertura de
  nuvens; até 8 candidatas processadas; escolhe-se a primeira com ≥ 55% das células do
  município com LST válida (ou a melhor).
- **Cena escolhida:** `LC09_L2SP_217076_20250216_02_T1`, 16/02/2025 12:52 UTC
  (~09:52 local), nuvens 0,37%, **98,6%** das células do município com LST válida.
- **Máscara:** `QA_PIXEL` remove preenchimento, nuvem dilatada, cirrus, nuvem, sombra de nuvem e
  neve; pixels de **água** (bit 7) também são excluídos para focar no calor urbano em terra.
- **Conversão:** `T(°C) = DN × 0,00341802 + 149,0 − 273,15`.
- **Correção de CRS:** o COG dessa cena vinha com northing negativo rotulado como EPSG:32623;
  o pipeline desloca o eixo Y em +10.000.000 m e o trata como UTM 23S (EPSG:32723), coerente
  com o bounding box da cena. A agregação usa a transformação da janela recortada.
- **Grade:** a mesma grade de 250 m do IDW (153 × 292, EPSG:31983), com média por célula e
  fração válida; células com < 50% de pixels válidos são descartadas na comparação.

## Comparação com o ar

O snapshot do ar escolhido é o de relógio local mais próximo do horário de passagem (aqui,
**27/12/2026 10:00**, diferença de 8 min). Como a cena é de **16/02/2025**, as datas não
coincidem: a comparação é de **padrão espacial**, não de mesmo dia.

Foram usados 138 bairros com área ≥ 1 km² e pelo menos 4 células (1 km²) com LST válida.

| Métrica (bairros, n = 138) | Valor |
| --- | --- |
| LST × anomalia do ar — Spearman | **−0,008** |
| LST × anomalia do ar — Pearson | +0,026 |
| LST × anomalia do ar — parcial controlando altitude | −0,090 |
| LST × cobertura urbana (Spearman) | −0,273 |
| LST × cobertura arbórea (Spearman) | +0,216 |
| LST × NDVI (Spearman) | **−0,845** |
| LST × altitude (Spearman) | −0,551 |

Na grade de 250 m (18.988 células válidas): LST × urbano = −0,165; LST × arbóreo = +0,195;
LST × NDVI = **−0,850**; LST × altitude = −0,348.

**Contraste entre extremos (10 bairros):**

- Os 10 bairros com maior anomalia de ar no snapshot têm anomalia média de LST **+4,20 °C**,
  contra **+2,42 °C** nos 10 com menor anomalia (diferença de +1,78 °C).
- Os 10 bairros com maior anomalia de LST têm anomalia média de ar **+0,93 °C**, contra
  **+0,31 °C** nos 10 de menor LST.

## Interpretação

1. **A LST é fortemente coerente com a vegetação:** o NDVI explica a maior parte do padrão
   superficial (Spearman ≈ −0,85), como esperado fisicamente (copa vegetada evapotranspira e
   aquece menos que asfalto/telhado). Isso corrobora o uso do NDVI como variável de cobertura
   no diagnóstico por bairro.
2. **O padrão do ar não reproduz a LST ponto a ponto:** a correlação geral é praticamente
   nula. As datas diferentes (fevereiro/2025 vs dezembro/2026), a rede de apenas 10 pontos
   reais, a brisa marinha e a diferença entre ar a 2 m e pele da superfície impedem uma
   correspondência mais forte. O sinal fraco não invalida o mapa do ar, mas mostra que a LST
   **não deve ser usada para calibrar ou interpolar** a temperatura do ar.
3. **Há algum alinhamento nos extremos:** os bairros mais quentes no ar também têm LST acima
   da média dos mais frios (+1,78 °C), mas a relação é ruidosa e não deve ser interpretada
   como validação absoluta.
4. **Cobertura urbana tem sinal negativo na LST**, provavelmente porque a fração urbana
   municipal inclui áreas costeiras de baixa densidade e porque o NDVI (que separa melhor
   superfície vegetada de impermeável) domina o contraste térmico. Não usar esse coeficiente
   como efeito causal do urbano.
5. **Consequência para o modo de covariável:** o NDVI tem o sinal físico esperado (mais
   vegetação → menos calor) e é a covariável mais promissora; ainda assim, o LOO do modo
   experimental piorou nos horários em que foi ativado (ver `docs/METODOLOGIA.md`), então o
   padrão continua sendo o IDW com lapse e sem covariável.

## Limitações

- Uma única cena de verão não representa a climatologia; outra data pode ter padrão diferente.
- A cena é de 2025 e o snapshot do ar de 2026; a comparação de anomalias espaciais reduz,
  mas não elimina, o efeito da diferença de data e de condições meteorológicas.
- A resolução térmica nativa é 30 m (100 m no sensor), agregada para 250 m; corpos d'água
  foram excluídos.
- Correlações entre bairros e entre células são descritivas e espacialmente autocorrelacionadas.
- O pipeline corrige o CRS do arquivo COG (`ST_B10`) conforme observado; se o provedor
  publicar uma cena com outra convenção, o processamento deve ser revisto.
