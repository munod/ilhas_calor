# Operação e implantação

Guia prático para instalar, rodar, atualizar, monitorar e solucionar problemas do mapa. Para o
desenho interno, veja [ARQUITETURA.md](ARQUITETURA.md); para o método, [METODOLOGIA.md](METODOLOGIA.md).

## 1. Requisitos

- Linux, macOS ou WSL (o lock de build usa `fcntl.flock`; não há suporte nativo a Windows).
- Python 3.11+ gerenciado por [`uv`](https://docs.astral.sh/uv/).
- Node.js 20+ e npm (apenas para compilar o frontend).
- Acesso HTTP de saída para: `websempre.rio.rj.gov.br`, `api-redemet.decea.mil.br` ou
  `aviationweather.gov`, `apitempo.inmet.gov.br` (se houver token), `api.open-meteo.com` e
  `s3.amazonaws.com` (apenas ao regenerar o DEM). O mapa base usa
  `basemaps.cartocdn.com` no navegador do cliente.
- Porta TCP livre (padrão **8765**).

## 2. Instalação

```bash
git clone git@github.com:munod/ilhas_calor.git
cd ilhas_calor
uv sync
cp .env.example .env
chmod 600 .env
# edite .env e preencha apenas o que tiver (REDEMET_API_KEY, INMET_TOKEN etc.)

uv run ilhas build                 # dados + DEM + superfícies + manifesto
cd web && npm ci && npm run build && cd ..
uv run ilhas serve                 # http://127.0.0.1:8765
```

O arquivo `data/reference/rio_dem_250m.npz` já vem no repositório; `uv run ilhas dem` só é
necessário se ele for removido ou se você quiser refazê-lo (baixa ~26 MB de tiles).

Para acesso na rede local:

```bash
uv run ilhas serve --host 0.0.0.0 --port 8765
# descubra seu IP: hostname -I
# outros dispositivos: http://<ip-da-maquina>:8765
```

Se outro dispositivo não conectar, libere a porta no firewall da máquina (ex.:
`sudo ufw allow 8765/tcp`). O servidor é HTTP; para exposição fora da rede local, use proxy
reverso com TLS (seção 6) e autenticação.

### Desenvolvimento

Dois processos, com proxy do Vite para a API:

```bash
# terminal 1 — API em 8765
uv run ilhas serve

# terminal 2 — Vite em 5173
cd web && npm run dev     # http://localhost:5173
```

O `vite.config.ts` encaminha `/api` para `http://127.0.0.1:8765`. Para depurar o mapa no
navegador, abra `http://localhost:5173/#debug` e use `window.__ilhasMap`.

## 3. Variáveis de ambiente

Todas podem ficar em `.env` (não versionado) ou no ambiente do processo.

| Variável | Padrão | Descrição |
| --- | --- | --- |
| `REDEMET_API_KEY` | vazio | Chave da API oficial REDEMET/DECEA. Quando presente, é a fonte preferencial de METAR/SPECI. Sem ela, usa-se o fallback NOAA. |
| `INMET_TOKEN` | vazio | Token das observações horárias do INMET. Sem ele, as 6 estações catalogadas (4 no município + 2 de borda) ficam de fora. |
| `ILHAS_DEMO_SENSORS` | `true` | Inclui sensores sintéticos para completar 12 pontos no município. Use `false` em produção com rede real suficiente. |
| `ILHAS_LAPSE_RATE_C_PER_KM` | `6.5` | Γ da correção altimétrica. `0` desativa a correção. |
| `ILHAS_LAPSE_MODE` | `fixed` | `fixed` (Γ acima), `regression` (Γ empírico por snapshot, com salvaguardas) ou `sounding` (experimental: Γ da sondagem TEMP do Galeão por até 12 h após o lançamento; fallback fixo). |
| `ILHAS_COVARIATE_MODE` | `off` | Covariável experimental na interpolação: `off`, `urban`, `ndvi` ou `both`. Usa cobertura/NDVI em buffer de 500 m, só com estações reais e fallback para altitude + IDW; ver `docs/METODOLOGIA.md` (6B). |
| `ILHAS_CACHE_TTL_MINUTES` | `15` | TTL do cache bruto de METAR/REDEMET/NOAA e de Status/TAF (`/aerodromos/status`). |
| `ILHAS_SOUNDING_CACHE_MINUTES` | `360` | TTL do cache da sondagem TEMP do Galeão (00Z/12Z; 6 h por padrão). |
| `ILHAS_REFRESH_MINUTES` | `20` | Intervalo do refresh automático no servidor. `0` desativa. Valores positivos têm piso efetivo de 60 s. |
| `ILHAS_SENSOR_TOKEN` | vazio | Token compartilhado para `POST /api/sensors/observations` (`X-Sensor-Token` ou `Authorization: Bearer`). Vazio e sem `ILHAS_SENSOR_TOKENS` = ingestão desativada (`503`). |
| `ILHAS_SENSOR_TOKENS` | vazio | Tokens por estação: `esp32-01:token1,esp32-02:token2`. Pode coexistir com o compartilhado. |
| `ILHAS_SENSOR_RATE_LIMIT` | `120` | Máximo de leituras por minuto por token+estação (`0` desativa). |
| `ILHAS_LOG_LEVEL` | `INFO` | Nível dos logs: `DEBUG`, `INFO`, `WARNING`, `ERROR` ou `CRITICAL`. O flag `--debug` nos comandos força `DEBUG` (sem logar URLs/segredos). |
| `ILHAS_LOG_FILE` | `logs/ilhas.log` | Arquivo de log relativo a `ILHAS_DATA_DIR`. Vazio, `-`, `none` ou `off` deixam só o console. |
| `ILHAS_LOG_MAX_MB` | `10` | Tamanho máximo de cada arquivo antes da rotação por tamanho. |
| `ILHAS_LOG_BACKUPS` | `5` | Quantidade de backups mantidos (`.1` … `.5`). |
| `ILHAS_METAR_HOURS` | `18` | Janela de horas pedida às fontes de METAR. |
| `ILHAS_METAR_NOAA_ENABLED` | `true` | Permite o fallback NOAA sem chave. `false` restringe METAR à REDEMET. |
| `ILHAS_DATA_DIR` | `data` | Diretório de dados (referência, bruto, processado). |
| `ILHAS_WEB_DIR` | `web/dist` | Build estático servido pela API. |
| `ILHAS_CORS_ORIGINS` | vazio | Origens extras permitidas via CORS, separadas por vírgula (além de `localhost:5173` e `127.0.0.1:5173`). |

`INMET_TOKEN` e `REDEMET_API_KEY` aceitam também os aliases `ILHAS_INMET_TOKEN` e
`ILHAS_REDEMET_API_KEY`. O `.env.example` documenta todas as opções.

## 4. Comandos

```text
uv run ilhas dem [--offline]
    Baixa os tiles SRTM/Skadi (se preciso) e regenera data/reference/rio_dem_250m.npz + meta.
    --offline usa apenas tiles já existentes em data/raw/dem/skadi.

uv run ilhas cobertura [--offline] [--ndvi-scenes N]
    Gera data/reference/rio_cobertura_250m.npz + meta (Uso do Solo 2019, WorldCover 2021,
    NDVI Sentinel-2 L2A). --ndvi-scenes ajusta o máximo de cenas (padrão 12).

uv run ilhas lst [--offline] [--start AAAA-MM-DD] [--end AAAA-MM-DD]
    Busca uma cena Landsat 8/9 de verão, agrega LST a 250 m e compara com o snapshot do ar
    mais próximo e com a cobertura. Gera data/reference/rio_lst_* e o cartão no diálogo.

uv run ilhas build [opções]
    --offline                     não acessa a internet; usa caches locais
    --demo-sensors / --no-demo-sensors
    --grid METROS                 espaçamento da grade (50–2000; padrão 250)
    --power P                     expoente do IDW (0,5–6; padrão 2)
    --no-open-meteo               não consulta a referência Open-Meteo
    --no-cache                    ignora os TTLs (METAR/Status 15 min; sondagem 6 h) e força coleta
    --lapse-rate Γ                Γ em °C/km (0–12)
    --no-lapse                    equivale a Γ = 0
    --lapse-mode fixed|regression|sounding
                                  sounding = experimental (Γ da sondagem do Galeão por até 12 h)
    --covariate off|urban|ndvi|both
                                  covariável experimental (cobertura/NDVI; padrão off)

uv run ilhas serve [--host 0.0.0.0] [--port 8765] [--reload]
    Sobe a API, serve web/dist e agenda o refresh automático (se ILHAS_REFRESH_MINUTES > 0).

Todos os comandos aceitam --debug para logs em nível DEBUG (httpx/httpcore/rasterio
continuam em WARNING e segredos conhecidos são redigidos).
```

## 5. Rotinas de operação

### Atualizar os dados manualmente

```bash
uv run ilhas build
curl -s http://127.0.0.1:8765/api/health
```

O build é seguro para rodar com o servidor no ar (lock + troca atômica). O frontend detecta o
novo `generated_at` na próxima verificação (até 5 min) ou ao voltar para a aba. No modo
automático, não é necessário rodar o comando: o servidor reconstrói a cada 20 min.

### Forçar coleta nova de METAR, TAF e sondagem

```bash
uv run ilhas build --no-cache
```

Ignora os TTLs de METAR/Status (15 min) e da sondagem TEMP (6 h). Útil após trocar a chave
REDEMET ou para testar o modo `--lapse-mode sounding` com uma sondagem recém-lançada.

### Rodar sem internet

```bash
uv run ilhas build --offline
```

Requer caches em `data/raw` para as fontes desejadas (`alerta/`, `metar/`, `inmet/`,
`open_meteo/`). O DEM, a cobertura/NDVI e a LST de referência já estão em `data/reference`;
o build offline não baixa camadas de cobertura. Se não houver nenhuma observação real em
cache, o build falha sem substituir o mapa anterior.

### Regenerar cobertura da terra e NDVI

```bash
uv run ilhas cobertura              # online: Uso do Solo 2019 + WorldCover + Sentinel-2 (12 cenas)
uv run ilhas cobertura --offline    # recompõe a partir dos brutos em data/raw/cobertura
uv run ilhas build                  # inclui diagnóstico por bairro, camadas temáticas e covariável
```

O comando registra a sonda do MapBiomas (HTTP 403 em 27/12/2026) e usa o Uso do Solo 2019 do
data.rio/IPP como fonte principal, com o WorldCover 2021 como conferência/fallback. Para
corrigir o NDVI com outro número de cenas, use `--ndvi-scenes`. Sem
`data/reference/rio_cobertura_250m.npz`, o build continua funcionando, mas o card de
diagnóstico, o seletor de camada temática e o modo `--covariate` ficam desativados (com aviso).

### Validação com LST do Landsat

```bash
uv run ilhas build            # precisa de bairros.json do snapshot
uv run ilhas lst              # baixa a cena, gera referência e validação
uv run ilhas build            # publica o cartão context.lst_validation no manifesto
```

`--offline` reutiliza `data/raw/lst`; `--start`/`--end` restringem a janela de busca. A cena e
o snapshot do ar podem ser de datas diferentes: a comparação é de anomalia espacial. Detalhes e
limitações em [VALIDACAO_LST.md](VALIDACAO_LST.md).

### Ingestão de sensores e ESP32

```bash
# 1) configure o token no .env e reinicie o serve (ILHAS_SENSOR_TOKEN=...)
# 2) compile/grave o firmware fake (ESP32 clássico, /dev/ttyUSB0)
uvx --from platformio pio run -d firmware/esp32_sensor -t upload --upload-port /dev/ttyUSB0
# 3) envie uma leitura pela ponte USB (lê o token do .env; não imprime o token)
uv run python tools/serial_sensor_bridge.py --count 1 --timeout 30
# 4) confira
curl -s http://127.0.0.1:8765/api/health | python3 -m json.tool   # sensor_ingest.enabled=true
tail -n 3 data/sensors.csv
uv run ilhas build                                                # publica no mapa
```

O endpoint `POST /api/sensors/observations`, o firmware (USB e Wi-Fi direto), o aviso de que o
sensor fake entra como real e a limpeza após o teste estão em [SENSORES.md](SENSORES.md#9-firmware-esp32-sensor-fake-e-teste-pela-usb).
O token nunca aparece nos logs (redaction inclui tokens de sensor). Para testes manuais:

```bash
curl -sS -X POST http://127.0.0.1:8765/api/sensors/observations \
  -H "Content-Type: application/json" -H "X-Sensor-Token: $ILHAS_SENSOR_TOKEN" \
  -d '{"station_id":"teste-01","latitude":-22.9068,"longitude":-43.1729,"observed_at":"2026-12-28T23:05:54Z","temperature_c":31.0,"humidity_pct":62.0}'
```

### Testar a covariável experimental

```bash
uv run ilhas build --covariate ndvi      # ou urban / both; padrão off
uv run ilhas build --covariate off       # volta ao modelo oficial (altitude + IDW)
```

Cada snapshot em `manifest.snapshots[].covariate` registra se a covariável foi aplicada,
coeficientes, R², LOO e o motivo do fallback. Em 27/12/2026 o modo ficou ativo em poucos
horários e piorou o LOO com NDVI; mantenha `off` em produção até haver mais estações reais.

### Regenerar o DEM

```bash
uv run ilhas dem
```

Útil após mudar `DEM_TILES`/limites ou para conferir integridade dos tiles. O arquivo de
referência e o JSON de metadados (checksum, data, elevação mínima/máxima) são regravados.

### Verificar a segurança das chaves

```bash
git check-ignore -v .env          # deve apontar .gitignore
ls -l .env                        # permissão -rw------- (600)
# nunca use cat/grep para mostrar a chave em logs compartilhados
```

Para rotacionar uma chave: gere a nova no provedor, atualize `.env`, reinicie o `serve` e rode
`uv run ilhas build --no-cache` para validar a nova credencial.

### Logs e rastreabilidade

Os comandos (`dem`, `cobertura`, `lst`, `build`, `serve`) gravam logs no console **e** em
`data/logs/ilhas.log` (relativo a `ILHAS_DATA_DIR`; `data/logs/` não é versionado). Cada linha
tem horário UTC, nível, PID e logger:

```text
2026-12-27T23:47:57Z INFO [pid=4062329] ilhas_calor.pipeline: Build concluído em 11.47s: 20 snapshot(s), último=27/12/2026 20:15 (20261227T2015), fontes: alerta_rio=cache, ...
2026-12-27T23:48:11Z INFO [pid=4063279] uvicorn.access: 127.0.0.1:58700 - "GET /api/health HTTP/1.1" 200
```

- **Nível e rotação:** `ILHAS_LOG_LEVEL` (padrão `INFO`) e `--debug`; `ILHAS_LOG_FILE`
  (padrão `logs/ilhas.log`; vazio/`-`/`none`/`off` desativa); rotação por tamanho com
  `ILHAS_LOG_MAX_MB=10` × `ILHAS_LOG_BACKUPS=5`. Em `serve --reload`, o subprocesso também
  reconfigura os handlers ao importar a API.
- **O que é registrado:** início e fim do build (duração, fontes e modos), cada etapa de coleta,
  `Build falhou` com tipo/mensagem, avisos do build, snapshots em `DEBUG` (pontos, Γ, LOO,
  covariável), início/fim/falha do refresh automático (com traceback), requisições HTTP do
  Uvicorn e downloads de DEM/cobertura/LST.
- **Histórico de builds:** cada build (manual ou refresh) acrescenta uma linha JSON a
  `data/logs/builds.jsonl`: `timestamp`, `status` (`ok`/`error`), `duration_s`, `mode`,
  `demo_sensors`, `lapse_mode`, `covariate_mode`, `snapshots`, `latest_snapshot_id`,
  `generated_at`, `warnings_count`, `sources[]` (modo/estações) e `error` (em falhas).
  O arquivo é redigido e cresce por append; para limpar, remova-o com o servidor parado.
- **Saúde do refresh:** `GET /api/health` inclui `refresh` (última tentativa, último sucesso,
  duração, erro redigido, snapshot e `in_progress`) e `log_file`. Use isso em monitoramento;
  `last_error`/`last_success_at` refletem o processo atual e zeram ao reiniciar.
- **Segurança:** `httpx`/`httpcore`/`rasterio` ficam sempre em WARNING porque REDEMET usa
  `api_key` na query e o INMET coloca o token no caminho. Além disso, um filtro/formatador
  substitui por `***` qualquer ocorrência conhecida de `REDEMET_API_KEY`/`INMET_TOKEN` e
  parâmetros `api_key=`, `token=` ou `authorization=` — inclusive em tracebacks e no
  histórico de builds. Ainda assim, evite colar logs completos em issues públicas.
- **systemd:** o stdout continua indo para o journald (`journalctl -u ilhas-calor -f`); o
  arquivo em `data/logs/` é complementar. Para retenção longa, use também `logrotate` ou a
  política do journald.
- **Diagnóstico rápido:**
  ```bash
  tail -f data/logs/ilhas.log
  tail -n 5 data/logs/builds.jsonl
  curl -s http://127.0.0.1:8765/api/health | python3 -m json.tool
  uv run ilhas build --offline --debug   # detalha cada snapshot no log
  ```

## 6. Execução como serviço (systemd) e proxy reverso

Exemplo de unidade de usuário/systemd (ajuste `User`, `WorkingDirectory` e o caminho do `uv`,
obtido com `command -v uv`):

```ini
# /etc/systemd/system/ilhas-calor.service
[Unit]
Description=Ilhas de Calor Rio — mapa interativo
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=thiago
WorkingDirectory=/mnt/nvme/Projetos/Ilhas_calor
EnvironmentFile=/mnt/nvme/Projetos/Ilhas_calor/.env
ExecStart=/usr/local/bin/uv run ilhas serve --host 0.0.0.0 --port 8765
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now ilhas-calor
sudo systemctl status ilhas-calor
journalctl -u ilhas-calor -f
```

> Use **um worker** do Uvicorn (padrão). O refresh automático roda dentro do processo; com
> múltiplos workers, cada um agendaria um build. Se precisar de múltiplos workers, defina
> `ILHAS_REFRESH_MINUTES=0` e agende `cd /caminho/ilhas_calor && uv run ilhas build` em cron a
> cada 20 min (o lock em `data/.build.lock` serializa execuções).

Proxy reverso opcional com Nginx e TLS (para acesso fora da LAN):

```nginx
server {
    listen 443 ssl;
    server_name mapa.exemplo.org;
    # ssl_certificate ...; ssl_certificate_key ...;
    location / {
        proxy_pass http://127.0.0.1:8765;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

Se o frontend for servido em outro domínio, ajuste `ILHAS_CORS_ORIGINS`. Em produção externa,
adicione autenticação no proxy (o app não tem login).

## 7. Monitoramento

- `GET /api/health` retorna `status`, `version`, `refresh_minutes`, `generated_at` e
  `latest_snapshot_id`. Use-o em sondas de disponibilidade.
- O card de frescor no painel mostra “Dados recentes”, “Último disponível” ou “Pode estar
  desatualizado” (acima de 24 h) com base no horário de referência do snapshot.
- Os avisos de geração (`build.warnings` e `snapshots[].warnings`) aparecem no diálogo “Fontes
  e método”; erros de coleta de uma fonte não impedem o uso das demais.
- Métricas úteis no manifesto: `validation` (LOO), `max_distance_km`, `max_lag_minutes`,
  `city_real_station_count`, `demo_station_count` e `context.metar_provider`.

## 8. Diagnóstico de problemas

| Sintoma | Causa provável | Ação |
| --- | --- | --- |
| Tela “O mapa ainda não foi gerado” (API 503) | `data/processed/manifest.json` ausente ou troca em andamento. | `uv run ilhas build`; se persistir, verifique permissões de `data/`. |
| Frontend pede rebuild por “schema 1” | Build antigo anterior ao modo anomalia/lapse. | `uv run ilhas build` e recarregue. |
| `Erro: Endereço já em uso` | Outra instância na porta 8765. | `ss -ltnp \| grep 8765`; pare o processo ou use `--port`. |
| REDEMET `sem_chave` ou HTTP 401/403 | `REDEMET_API_KEY` ausente, inválida ou sem permissão. | Confira `.env`, reinicie o serviço e rode `build --no-cache`; o fallback NOAA continua funcionando com METAR, mas TAF/avisos e sondagem ficam ausentes. |
| REDEMET `online` mas NOAA `nao_usado` | Comportamento esperado quando a REDEMET é usada. | Nenhuma. |
| `redemet_taf`/`redemet_temp` `sem_chave` ou `indisponivel` | Chave REDEMET ausente/inválida ou API fora do ar. | O mapa continua com METAR (REDEMET/NOAA) e Alerta Rio; TAF e sondagem ficam ocultos. Verifique `.env` e `build.sources_status`. |
| Sondagem do Galeão não aparece no diálogo | `context.sounding` é `null` (sem chave/cache ou nenhuma sondagem completa ≤ agora). | Rode `build --no-cache` com chave válida; sondagens 00Z/12Z ficam completas ~15 min após o horário. |
| `--lapse-mode sounding` não altera Γ | Fora da janela de 12 h da sondagem, Γ fora de 3–9,5 °C/km ou sondagem ausente. | Comportamento esperado (fallback fixo); confira `snapshots[].lapse_source` e `context.sounding` no manifesto. |
| `Linha de método`/LOO mudam entre builds | Γ por snapshot pode variar em `regression`/`sounding`. | Use `fixed` para um Γ constante; os campos `lapse_rate_c_per_km` e `lapse_source` registram o usado. |
| INMET `sem_token` / 0 estações | `INMET_TOKEN` vazio ou inválido. | Preencha o token e reinicie; sem ele o mapa usa Alerta + METAR. |
| `Sem observações` no build | Todas as fontes falharam e não há cache. | Verifique rede/credenciais; teste `curl` nos endpoints; rode com `--offline` se houver cache. |
| `DEM de referência ausente` | `data/reference/rio_dem_250m.npz` foi removido. | `uv run ilhas dem` (ou `--no-lapse` temporariamente). |
| Build falha ao baixar tile SRTM | Sem internet e tile ausente. | Rode `uv run ilhas dem` com rede; ou use o DEM versionado. |
| Mapa sem rótulos de rua / fundo preto | CDN da CARTO indisponível ou bloqueada. | O app continua com faixas/estações; verifique rede do cliente ou configure proxy. |
| Rótulos de temperatura não aparecem | Zoom inicial abaixo de 9,6 (comum no celular). | Aproxime o mapa; pontos e popups continuam funcionando. |
| Dados desatualizados | Servidor sem refresh ou fontes fora do ar. | Veja `build.sources_status` no manifesto, `refresh.last_error` no `/api/health` e `data/logs/builds.jsonl`; rode `build` manualmente. |
| Falha no refresh automático | Exceção durante build em background. | `curl /api/health` (`refresh.last_error`), `grep "Build falhou" data/logs/ilhas.log`; o build anterior permanece publicado. |
| Aviso de malha com menos de 12 pontos | Menos de 12 estações reais no município. | Adicione sensores em `data/sensors.csv`, configure `INMET_TOKEN` ou mantenha demonstração explícita. |

## 9. Backup e recuperação

- **Versionado (Git):** código, testes, documentação, `data/reference/`, `data/sensors.example.csv`,
  `.env.example`, `uv.lock`, `web/package-lock.json`.
- **Não versionado:** `.env`, `data/raw/`, `data/processed/`, `data/logs/`, `data/sensors.csv`, `web/dist/`.
  Sensores próprios: formato, validação e rotina em [SENSORES.md](SENSORES.md); a API não recebe
  dados por HTTP, o CSV é lido a cada build.
- Recuperação de desastre: clone do repositório, recriar `.env` (cofre de senhas), `uv sync`,
  `npm ci && npm run build`, `uv run ilhas build`. Caches são descartáveis.
- Sensores próprios: mantenha uma cópia separada e versionada (fora do Git público, se
  necessário) de `data/sensors.csv`.

## 10. Checklist de implantação/atualização

1. `git pull --ff-only` e `uv sync` (e `npm ci` se `web/` mudou).
2. `uv run ilhas build` (ou `--no-cache` após trocar credenciais/sensores).
3. `uv run pytest -q` e `uv run ruff check src tests`; `cd web && npm run build`.
4. Reiniciar o serviço (`systemctl restart ilhas-calor` ou reiniciar `ilhas serve`).
5. Conferir `GET /api/health`, `/api/manifest` (`schema_version: 2`, `latest_snapshot_id`) e a
   página no navegador (modo absoluto e anomalia).
6. Conferir `context.metar_provider`, `context.aerodrome_bulletins`, `context.sounding`,
   `sources_status`, avisos e se há demonstração ativa. Em `sources_status`, `redemet_taf` e
   `redemet_temp` devem estar `online`/`cache` quando a chave REDEMET está configurada.
7. Confirmar que `.env` não foi adicionado ao Git (`git status`) e que a chave não aparece em
   `data/processed/` (incluindo `redemet/status` e `redemet/temp` não contêm a chave).
