# Sensores próprios

Documentação do caminho de **sensores próprios** (estações meteorológicas do operador) no
projeto Ilhas de Calor — Rio de Janeiro: formato de entrada, regras de qualidade, como os
dados entram no mapa e o que **não** existe hoje em termos de ingestão pela rede.

## 1. Resumo: como os dados chegam hoje

| Pergunta | Resposta |
| --- | --- |
| Como enviar leituras? | Por **`POST /api/sensors/observations`** (autenticado; ver seções 8 e 9) **ou** gravando um arquivo CSV em **`data/sensors.csv`** (ou no equivalente dentro de `ILHAS_DATA_DIR`). As duas formas compartilham o mesmo arquivo. |
| Existe endpoint HTTP para receber dados de sensores? | **Sim:** `POST /api/sensors/observations`, com token por sensor (`ILHAS_SENSOR_TOKEN` ou `ILHAS_SENSOR_TOKENS`), limite de taxa e gravação atômica em `data/sensors.csv`. A proposta da versão anterior foi implementada. |
| Quando as leituras entram no mapa? | A cada build: manual (`uv run ilhas build`) ou no refresh automático (padrão a cada 20 min). O CSV e as leituras recebidas pela API são relidos a cada build; não é preciso reiniciar o servidor. |
| Precisa de credencial? | Não. O arquivo é local. `INMET_TOKEN` e `REDEMET_API_KEY` são de fontes externas e não têm relação com sensores próprios. |
| Quem é tratado como “real”? | Todo sensor válido do CSV tem `is_demo=false`, `source="sensor"`, entra no IDW e no LOO como estação real. |
| Posso usar só sensores próprios? | Sim, desde que haja ao menos **3 sensores reais no município** com leitura em um horário (mínimo para gerar a superfície). |

Fluxo atual:

```text
sensor (campo) ──HTTP POST──► /api/sensors/observations ─┐
                                                         ├─► data/sensors.csv (lock)
operador/planilha ────────────► data/sensors.csv ────────┘
      → `ilhas build` (ou refresh de 20 min) → validação/QC → grade IDW + LOO
      → data/processed/ (manifesto, GeoJSONs) → API GET → mapa
```

As fontes externas (Alerta Rio, REDEMET, NOAA, INMET, Open-Meteo) são **coletadas pelo
projeto** (o servidor faz requisições de saída); nenhuma delas envia dados para um endpoint
nosso. A única entrada HTTP do projeto é o endpoint autenticado de sensores próprios.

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

## 8. Ingestão HTTP de sensores

### 8.1 Endpoint e autenticação

```http
POST /api/sensors/observations
Content-Type: application/json
X-Sensor-Token: <token>
```

Também é aceito `Authorization: Bearer <token>` no lugar de `X-Sensor-Token`. O token é
comparado em tempo constante (`hmac.compare_digest`) e nunca aparece em logs, respostas ou no
histórico. A API retorna JSON; o endpoint aparece no `/docs` (OpenAPI).

Configuração no `.env` do servidor (depois reinicie o `serve`):

- `ILHAS_SENSOR_TOKEN`: token **compartilhado** por todos os sensores; recomendado para testes
  com um ESP32. Gere um valor forte, por exemplo:
  `python3 -c "import secrets; print(secrets.token_urlsafe(24))"`.
- `ILHAS_SENSOR_TOKENS`: opcional, tokens **por estação** no formato
  `esp32-01:token1,esp32-02:token2`. Se ambos estiverem definidos, o token da estação ou o
  compartilhado são aceitos.
- `ILHAS_SENSOR_RATE_LIMIT`: máximo de leituras por minuto por token+estação (padrão `120`;
  `0` desativa o limite). Excedeu → `429` com `Retry-After`.
- Sem nenhum token configurado, o endpoint fica **desativado** (`503`).

O CORS continua permitindo apenas `GET` (o navegador não precisa postar; o ESP32/script não é
afetado por CORS).

### 8.2 Corpo da requisição

Uma leitura por requisição (objeto JSON; campos extras são rejeitados):

```bash
# $ILHAS_SENSOR_TOKEN é o token configurado no servidor (nunca cole o valor em logs)
curl -sS -X POST http://127.0.0.1:8765/api/sensors/observations \
  -H "Content-Type: application/json" \
  -H "X-Sensor-Token: $ILHAS_SENSOR_TOKEN" \
  -d '{
    "station_id": "esp32-01",
    "name": "ESP32 fake (teste USB)",
    "latitude": -22.9068,
    "longitude": -43.1729,
    "observed_at": "2026-12-28T23:05:54Z",
    "temperature_c": 31.0,
    "humidity_pct": 62.0
  }'
```

| Campo | Obrigatório | Regra |
| --- | --- | --- |
| `station_id` | Sim | 1–64 caracteres, padrão `^[A-Za-z0-9][A-Za-z0-9._-]*$`; vira `sensor:<station_id>` internamente. |
| `name` | Não | Até 120 caracteres; se ausente/vazio, usa o `station_id`. |
| `latitude` | Sim | `-90` a `90` (WGS84). |
| `longitude` | Sim | `-180` a `180` (WGS84). |
| `observed_at` | Sim | ISO 8601; com offset (`Z`, `-03:00`) ou sem offset (interpretado como `America/Sao_Paulo`). Não pode estar mais de **10 min no futuro**. |
| `temperature_c` | Sim | `-10` a `55` °C. |
| `humidity_pct` | Não | `0` a `100`; `null`/ausente é aceito. |

As mesmas regras de QC do CSV valem para o endpoint (ver seções 3 e 4): a leitura entra no mapa
no build seguinte, pelo horário de referência mais próximo dentro de ±8 min, como estação real
do município (`is_demo=false`), e conta para a meta de 12 e para o LOO. **Registre leituras perto
da hora cheia ou dos retratos do Alerta Rio** (ver seção 4).

### 8.3 Respostas e erros

| HTTP | Corpo / situação |
| --- | --- |
| `201 Created` | `{"status":"created","station_id":"esp32-01","observed_at":"2026-12-28T23:05:54Z","temperature_c":31.0,"humidity_pct":62.0,"duplicate":false}` — linha acrescentada. |
| `201 Created` (atualização) | `"status":"updated"` — mesma estação/instante com valores diferentes; a nova linha é acrescentada e o último valor vence na leitura. |
| `200 OK` | `"status":"duplicate"`, `"duplicate":true` — payload idêntico já existia; nada é escrito novamente (idempotente). |
| `401 Unauthorized` | Token ausente, formato inválido ou token errado/não autorizado para a estação. |
| `409 Conflict` | `data/sensors.csv` existente tem cabeçalho inválido (faltam colunas obrigatórias); corrija o arquivo. |
| `422 Unprocessable Entity` | JSON inválido/campo fora das regras, inclusive `observed_at` no futuro. |
| `429 Too Many Requests` | Limite por minuto excedido; veja `Retry-After` (segundos). |
| `503 Service Unavailable` | Nenhum token configurado no servidor (ingestão desativada). |

### 8.4 Armazenamento, concorrência e segurança

- A leitura aceita é acrescentada a **`data/sensors.csv`** (o mesmo arquivo da importação
  manual), com `observed_at` normalizado para UTC (`Z`), coordenadas com até 6 casas e
  temperatura/umidade com até 6 casas (limpas de zeros à direita). O CSV é criado com cabeçalho
  se não existir.
- A escrita usa lock exclusivo (`fcntl.flock` em `data/.sensors.lock`); o pipeline lê o CSV sob
  lock compartilhado, evitando linha truncada durante um build. Duplicatas idênticas não são
  escritas.
- **Segurança:** `ILHAS_SENSOR_TOKEN`/tokens por estação são incluídos na redaction de logs,
  histórico de builds e `/api/health`; não são impressos. Em produção, use HTTPS (proxy reverso)
  e tokens longos e únicos por sensor; o firmware de teste fala HTTP simples na rede local.
- `GET /api/health` expõe `sensor_ingest` (`enabled`, `auth`: `shared`/`per_station`/
  `shared+per_station`/`disabled`, `stations_configured`, `rate_limit_per_minute`,
  `max_future_minutes`) sem expor tokens.
- O endpoint recebe uma leitura por requisição; lotes não são suportados. Não há `GET` de
  leituras de sensores nem `DELETE`; a leitura continua pelo CSV e pelo mapa.

## 9. Firmware ESP32 (sensor fake) e teste pela USB

Este ambiente tinha um **ESP32 clássico** (`ESP32-D0WDQ6`, revisão v1.0, 4 MB, ponte USB
CP210x em `/dev/ttyUSB0`). O firmware em [`firmware/esp32_sensor/`](../firmware/esp32_sensor/)
foi compilado e gravado nele para testar o endpoint. As leituras são **fictícias**.

### 9.1 O que o firmware faz

- Gera temperatura (≈24–38 °C) e umidade (≈35–95%) com onda lenta + ruído aleatório do ESP32.
- **Sempre** imprime no serial USB (115200 bps) uma linha:
  ```text
  ILHAS_SENSOR {"station_id":"esp32-01","temperature_c":31.0,"humidity_pct":71.0,"seq":1,"uptime_s":2}
  ```
- Se `WIFI_SSID` estiver preenchido em `src/secrets.h`, conecta ao Wi-Fi 2,4 GHz, sincroniza o
  relógio por NTP e faz `POST` direto para `API_URL` com `X-Sensor-Token` (JSON completo, com
  `observed_at` UTC). Se o Wi-Fi não conectar, continua emitindo pelo serial.
- Pisca o LED da placa (GPIO 2) a cada leitura.

### 9.2 Modo testado: USB serial + ponte no PC

Sem credenciais de Wi-Fi, o PC faz o POST. A ponte é
[`tools/serial_sensor_bridge.py`](../tools/serial_sensor_bridge.py) (dependência de
desenvolvimento `pyserial`):

```bash
# 1) compile e grave o firmware (PlatformIO via uvx; leva alguns minutos na primeira vez)
uvx --from platformio pio run -d firmware/esp32_sensor -t upload --upload-port /dev/ttyUSB0

# 2) leia N leituras do ESP32 e envie para a API local
uv run python tools/serial_sensor_bridge.py --count 1 --timeout 30

# contínuo (Ctrl+C para parar):
uv run python tools/serial_sensor_bridge.py
```

- O `secrets.h` local (não versionado) foi criado a partir de `src/secrets.example.h` com o
  mesmo token do `.env` (`ILHAS_SENSOR_TOKEN`), `STATION_ID=esp32-01`, coordenadas no Centro do
  Rio e `SEND_INTERVAL_SECONDS=10`. O exemplo versionado usa 30 s.
- A ponte lê as linhas `ILHAS_SENSOR {...}`, acrescenta `observed_at` (UTC do host), `name`,
  `latitude` e `longitude` (flags `--name`, `--lat`, `--lon`; padrão Centro do Rio), e envia com
  `X-Sensor-Token`. O token é lido de `--token`, `ILHAS_SENSOR_TOKEN` ou `.env` e **não** é
  impresso. `--dry-run` mostra o payload sem enviar.
- Teste realizado em 28/12/2026: `POST 201 created` para `esp32-01`; a leitura apareceu em
  `data/sensors.csv`, no log (`Leitura de sensor recebida...`) e no snapshot de 20:00 como
  `source="sensor"` (“Sensor próprio”).

### 9.3 Modo Wi-Fi direto (sem ponte)

Edite `firmware/esp32_sensor/src/secrets.h`:

```c
#define WIFI_SSID "SUA_REDE_2G4"
#define WIFI_PASSWORD "SUA_SENHA"
#define API_URL "http://192.168.12.75:8765/api/sensors/observations"  // IP do servidor na LAN
#define SENSOR_TOKEN "o-mesmo-token-do-.env"
```

Regrave com o comando do item 9.2. O ESP32 precisa alcançar o IP do servidor na porta 8765
(libere o firewall se necessário) e a rede precisa ser 2,4 GHz. O relógio vem de NTP
(`pool.ntp.br`/`time.google.com`); sem NTP o firmware não envia POST e continua no serial.

### 9.4 Aviso importante sobre o sensor fake

O endpoint não tem como distinguir uma leitura fictícia de uma real: o ESP32 entra como
**sensor próprio real** (`is_demo=false`), no IDW e no LOO, e pode alterar o mapa e as métricas.
Use apenas para testar o endpoint e, ao terminar:

- pare a ponte/firmware (ou deixe o ESP32 desconectado) e remova a(s) linha(s) do `esp32-01` de
  `data/sensors.csv`; ou
- remova `data/sensors.csv` se ele só contém dados de teste;
- rode `uv run ilhas build` para republicar o mapa sem as leituras fictícias.

Os sensores de demonstração internos (`source="demo"`) são diferentes: continuam marcados como
sintéticos e não se confundem com sensores próprios.

## 10. Arquivos relacionados

- [`src/ilhas_calor/sources/sensors.py`](../src/ilhas_calor/sources/sensors.py) — parser e
  validação do CSV.
- [`src/ilhas_calor/sensors_store.py`](../src/ilhas_calor/sensors_store.py) — escrita atômica,
  lock e idempotência do CSV; limitador de taxa.
- [`src/ilhas_calor/api.py`](../src/ilhas_calor/api.py) — rota `POST /api/sensors/observations`.
- [`firmware/esp32_sensor/`](../firmware/esp32_sensor/) — firmware PlatformIO do sensor fake.
- [`tools/serial_sensor_bridge.py`](../tools/serial_sensor_bridge.py) — ponte USB serial → API.
- [`docs/METODOLOGIA.md`](METODOLOGIA.md) — rede observacional, QC, LOO e limitações.
- [`docs/OPERACAO.md`](OPERACAO.md) — variáveis, rotinas e logs.
- [`docs/API.md`](API.md) — contrato da API, incluindo o endpoint de ingestão.
