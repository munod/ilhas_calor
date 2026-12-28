# Sensores próprios

Documentação do caminho de **sensores próprios** (estações meteorológicas do operador) no
projeto Ilhas de Calor — Rio de Janeiro: formato de entrada, regras de qualidade, como os
dados entram no mapa e o que **não** existe hoje em termos de ingestão pela rede.

## 1. Resumo: como os dados chegam hoje

| Pergunta | Resposta |
| --- | --- |
| Como enviar leituras? | Gravando um arquivo CSV em **`data/sensors.csv`** (ou no equivalente dentro de `ILHAS_DATA_DIR`). |
| Existe endpoint HTTP para receber dados de sensores? | **Não.** A API do projeto é somente leitura (`GET`); não há `POST`/`PUT`/`PATCH` para sensores. Ver seção 8. |
| Quando o CSV é lido? | A cada build: manual (`uv run ilhas build`) ou no refresh automático do servidor (padrão a cada 20 min). Não é necessário reiniciar o servidor para o CSV ser relido. |
| Precisa de credencial? | Não. O arquivo é local. `INMET_TOKEN` e `REDEMET_API_KEY` são de fontes externas e não têm relação com sensores próprios. |
| Quem é tratado como “real”? | Todo sensor válido do CSV tem `is_demo=false`, `source="sensor"`, entra no IDW e no LOO como estação real. |
| Posso usar só sensores próprios? | Sim, desde que haja ao menos **3 sensores reais no município** com leitura em um horário (mínimo para gerar a superfície). |

Fluxo atual:

```text
sensor (campo) → operador consolida leituras → data/sensors.csv
      → `ilhas build` (ou refresh de 20 min) → validação/QC → grade IDW + LOO
      → data/processed/ (manifesto, GeoJSONs) → API GET → mapa
```

As fontes externas (Alerta Rio, REDEMET, NOAA, INMET, Open-Meteo) são **coletadas pelo
projeto** (o servidor faz requisições de saída); nenhuma delas envia dados para um endpoint
nosso. O mesmo vale para sensores próprios: hoje não há canal de entrada HTTP.

## 2. Formato do CSV

Arquivo texto UTF-8 (aceita BOM), delimitado por **vírgula**, com cabeçalho na primeira linha
e uma leitura por linha (formato longo).

Exemplo mínimo:

```csv
station_id,name,latitude,longitude,observed_at,temperature_c,humidity_pct
iraja-01,Irajá,-22.8340,-43.3233,2026-12-27T16:00:00-03:00,33.8,62
tijuca-01,Tijuca,-22.9250,-43.2350,2026-12-27T16:00:00-03:00,29.6,78
```

Exemplo versionado (valores fictícios): [`data/sensors.example.csv`](../data/sensors.example.csv).

| Coluna | Obrigatória | Tipo / unidade | Observações |
| --- | --- | --- | --- |
| `station_id` | Sim | texto | Identificador estável do sensor (ex.: `iraja-01`). Internamente vira `sensor:iraja-01`. |
| `name` | Sim | texto | Nome exibido no popup. Se vazio, usa o `station_id`. |
| `latitude` | Sim | graus decimais WGS84 | `-90` a `90`; use ponto como separador decimal (ex.: `-22.8340`). |
| `longitude` | Sim | graus decimais WGS84 | `-180` a `180`; use ponto decimal (ex.: `-43.3233`). |
| `observed_at` | Sim | ISO 8601 | Com offset (`-03:00` ou `Z`), ou sem offset — nesse caso vale `America/Sao_Paulo`. Ex.: `2026-12-27T16:00:00-03:00`. |
| `temperature_c` | Sim | °C | Deve estar entre **−10 e 55 °C**. Resolução típica 0,1 °C. |
| `humidity_pct` | Não | % | Se ausente ou fora de `0–100`, é ignorada (`null`); a temperatura continua válida. |

Regras de leitura:

- Colunas extras são ignoradas.
- Números aceitam vírgula decimal quando o campo está entre aspas (ex.: `"33,8"`); o parser
  troca `,` por `.`. O formato recomendado é ponto decimal.
- **Duplicatas** da mesma estação no mesmo instante (`station_id` + `observed_at` em UTC): vale
  a **última linha válida** do arquivo.
- Linhas inválidas são ignoradas com aviso, sem interromper o build.
- Cabeçalhos obrigatórios ausentes invalidam o arquivo inteiro (`mode: "erro"`).
- **Todos os sensores do CSV são tratados como `role="city"`** e entram nas métricas LOO. Não
  há coluna para marcar estação de borda; instale os sensores dentro do município do Rio de
  Janeiro. (Estações fora do município hoje distorceriam a contagem de “pontos no município”.)

## 3. Validação e controle de qualidade

Implementado em [`src/ilhas_calor/sources/sensors.py`](../src/ilhas_calor/sources/sensors.py)
e no QC do pipeline.

| Situação | Comportamento |
| --- | --- |
| Arquivo inexistente | Não é erro: status `ausente`, 0 sensores. O mapa segue com as demais fontes. |
| Cabeçalho obrigatório faltando | Status `erro`; nenhuma linha do arquivo é usada; aviso no manifesto e no log. |
| `station_id` vazio | Linha descartada com aviso (`linha N: station_id vazio`). |
| Latitude/longitude ausente ou fora do intervalo | Linha descartada com aviso. |
| `temperature_c` ausente, não numérica ou fora de −10…55 °C | Linha descartada com aviso. |
| `observed_at` inválido | Linha descartada com aviso. |
| `humidity_pct` inválida | Umidade fica `null`; a linha permanece. |
| Duplicata mesma estação/instante | Mantém a última leitura válida. |
| Leitura fora da janela de ±8 min de um horário de referência | Não entra em nenhum snapshot (ver seção 4). |

Os avisos ficam em `build.warnings` e em `build.sources_status[id="sensor"].errors` no
manifesto, e são gravados no log (`data/logs/ilhas.log`).

## 4. Como a leitura entra no mapa

1. **Horários de referência:** o build usa todos os horários cheios presentes nas observações
   reais (incluindo as leituras do CSV) mais o último retrato completo do Alerta Rio. O
   `observed_at` do sensor define a hora cheia correspondente (ex.: `20:07` → referência
   `20:00`).
2. **Casamento temporal:** cada sensor entra no horário de referência mais próximo dentro de
   **±8 min** (`sensor_window_minutes = 8`, fixo). Leituras a mais de 8 min de qualquer
   referência são ignoradas. Exemplo: sem um retrato extra do Alerta Rio às 20:15, uma leitura
   das 20:12 não é usada (fica a 12 min de 20:00); com o retrato das 20:15, entra nele (3 min).
   Na prática, registre as leituras **perto da hora cheia** (ex.: 5 min antes/depois) ou nos
   mesmos minutos dos retratos do Alerta Rio.
3. **Cobertura mínima:** o snapshot só existe se houver pelo menos 3 estações reais no
   município (`min_stations_for_surface`). Com apenas sensores próprios, são necessários ao
   menos 3 sensores válidos no horário.
4. **Papel no IDW e no LOO:** sensores próprios são estações reais do município; entram na
   interpolação e na validação leave-one-out. O popup mostra `source_label = "Sensor próprio"`,
   bairro, altitude, umidade (quando informada) e o valor observado.
5. **Sensores de demonstração:** se `ILHAS_DEMO_SENSORS=true` (padrão) e houver menos de 12
   estações reais no município, sensores sintéticos completam até 12. A partir de 12 reais
   (incluindo sensores próprios), os sintéticos não são usados naquele horário. Para desligar
   de vez: `ILHAS_DEMO_SENSORS=false` no `.env` ou `--no-demo-sensors` no build.
6. **Histórico no CSV:** todos os horários cheios presentes no CSV viram referências de
   snapshot. Mantenha no arquivo apenas o período que você quer publicar (por exemplo, o dia
   corrente/janela recente); um CSV com meses de histórico gera dezenas/centenas de snapshots
   e deixa o build lento.
7. **Leitura do arquivo:** o CSV é lido a cada build; não há cache próprio de sensores. Durante
   o build, o arquivo é lido uma vez no início (`load_sensor_observations`).

Valores fora dos limites de temperatura (−10…55 °C) e geometria já são descartados na
importação; o pipeline ainda aplica o mesmo QC geral às observações.

## 5. Fluxo operacional

```bash
# 1) Crie o CSV a partir do exemplo (o arquivo real não é versionado)
cp data/sensors.example.csv data/sensors.csv
# edite data/sensors.csv com as leituras reais

# 2) Gere o mapa
uv run ilhas build                      # coleta online; lê data/sensors.csv
# ou, se já houver caches locais suficientes:
uv run ilhas build --offline

# 3) Confira o que entrou
python3 - <<'PY'
import json
m = json.load(open("data/processed/manifest.json"))
print([s for s in m["build"]["sources_status"] if s.get("id") == "sensor"])
for snap in m["snapshots"][-3:]:
    print(snap["id"], snap["source_counts"])
PY
```

- O status do sensor no manifesto tem `id: "sensor"`, `mode` (`ausente`, `csv` ou `erro`),
  `file`, `stations_with_temperature`, `observations` e `message`/`errors`.
- **Não é preciso reiniciar o servidor** depois de editar o CSV: o próximo build (refresh
  automático de 20 min ou `uv run ilhas build`) relê o arquivo. Para publicar imediatamente,
  rode o build manualmente.
- Para colocar um sensor no servidor em produção, mantenha o caminho `data/sensors.csv` (ou
  ajuste `ILHAS_DATA_DIR`) e garanta que o processo do `serve` tenha permissão de leitura.
- Em caso de erro, veja `data/logs/ilhas.log`, `data/logs/builds.jsonl` e
  `build.sources_status` no manifesto.

## 6. Boas práticas de instalação e dados

Sugestões usuais para uma estação de temperatura do ar representativa (não são impostas pelo
código):

- Sensor de temperatura abrigado em **escudo de radiação** ventilado, a cerca de **1,5–2 m**
  do solo, sobre superfície permeável/gramada e longe de paredes, asfalto, ar-condicionado ou
  refletores próximos.
- Fixe o sensor em um local representativo do bairro e registre as coordenadas exatas
  (latitude/longitude em WGS84, 4–6 casas decimais).
- Use `station_id` estável e único, minúsculo e sem espaços (ex.: `iraja-01`); o nome pode ser
  alterado sem quebrar o histórico, o `station_id` não.
- Envie `observed_at` com offset explícito (`-03:00` no horário de Brasília ou `Z` em UTC);
  sem offset o projeto assume `America/Sao_Paulo`. Evite misturar horários locais e UTC no
  mesmo arquivo.
- Calibre o sensor periodicamente e mantenha uma resolução de 0,1 °C; evite médias de janelas
  muito longas que escondam picos horários.
- Não inclua dados pessoais ou credenciais no CSV; o arquivo não é versionado
  (`data/sensors.csv` no `.gitignore`).

## 7. Sensores de demonstração (sintéticos)

Para exercitar a interface sem uma malha física completa, o projeto inclui 7 sensores
sintéticos (`source="demo"`, `is_demo=true`): Irajá, Madureira, Campo Grande, Ilha do
Governador, Copacabana, Tijuca e Santa Teresa. Eles têm curva diurna determinística e
deslocamentos fixos; **não são medições reais**, aparecem com anel amarelo e aviso no popup, e
não entram no LOO nem no ajuste da covariável.

- Só são adicionados se `ILHAS_DEMO_SENSORS=true` (padrão) e se houver menos de 12 estações
  reais no município; completam até 12 pontos **no município**.
- Com 12 ou mais observações reais no município (por exemplo, 5 Alerta Rio + 5 METAR + 4 INMET
  ou sensores próprios), eles não são usados automaticamente.
- Para nunca usá-los: `ILHAS_DEMO_SENSORS=false` no `.env` ou `uv run ilhas build
  --no-demo-sensors`.
- Os sensores do CSV são sempre reais; nunca são confundidos com demo.

## 8. Existe endpoint para receber dados de sensores?

**Não.** Verificado no código em 28/12/2026:

- `src/ilhas_calor/api.py` registra apenas rotas `GET` (`/api/health`, `/api/manifest`,
  `/api/snapshots/{id}/{artifact}`, `/api/bairros.geojson`, `/api/municipio.geojson`,
  `/docs` e `/openapi.json`) e monta o frontend estático. Não há `POST`, `PUT` nem `PATCH`.
- O CORS está limitado a `allow_methods=["GET"]`; não há autenticação de escrita.
- O único caminho de entrada de sensores próprios é o arquivo `data/sensors.csv`, lido pelo
  pipeline a cada build. O servidor não recebe upload de CSV.
- As APIs externas (INMET, REDEMET, Alerta Rio, Open-Meteo) são fontes **coletadas** pelo
  pipeline; nenhuma envia dados para o projeto.

Portanto, um sensor que tente enviar leituras por HTTP hoje não encontrará rota de ingestão.
Se no futuro for desejado um endpoint de recebimento, será preciso implementar (proposta, ainda
**não implementada**):

1. `POST /api/sensors/observations` (ou similar) com autenticação por token por sensor,
   payload JSON com `station_id`, `observed_at`, `temperature_c`, `humidity_pct`, `latitude`,
   `longitude`.
2. Validação e idempotência (mesma estação/instante) e armazenamento persistente (por exemplo,
   `data/sensors.csv` com lock ou SQLite).
3. Limite de taxa, tratamento de erros, logs sem segredos e testes de contrato.

Até lá, a integração recomendada é gerar/atualizar `data/sensors.csv` por um script ou
coletor local e deixar o build/refresh publicar os dados.

## 9. Arquivos relacionados

- [`src/ilhas_calor/sources/sensors.py`](../src/ilhas_calor/sources/sensors.py) — parser e
  validação do CSV.
- [`src/ilhas_calor/sources/demo_sensors.py`](../src/ilhas_calor/sources/demo_sensors.py) —
  sensores sintéticos.
- [`src/ilhas_calor/pipeline.py`](../src/ilhas_calor/pipeline.py) — casamento temporal (±8 min),
  preenchimento de demonstração e geração dos snapshots.
- [`docs/METODOLOGIA.md`](METODOLOGIA.md) — rede observacional, QC, LOO e limitações.
- [`docs/OPERACAO.md`](OPERACAO.md) — variáveis, rotinas e logs.
- [`docs/API.md`](API.md) — contrato da API somente leitura.
