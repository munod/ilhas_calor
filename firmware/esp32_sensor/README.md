# Firmware ESP32 — sensor fake para testar a ingestão

Firmware [PlatformIO](https://platformio.org/) (Arduino) para um **ESP32 clássico** (testado em
ESP32-D0WDQ6 com ponte USB CP210x). Gera leituras **fictícias** de temperatura/umidade e as
envia de duas formas:

1. **USB serial (sempre):** imprime linhas `ILHAS_SENSOR {json}` a 115200 bps; o script
   [`tools/serial_sensor_bridge.py`](../../tools/serial_sensor_bridge.py) lê a porta e faz o
   `POST /api/sensors/observations`.
2. **Wi-Fi direto (opcional):** se `WIFI_SSID` estiver preenchido em `src/secrets.h`, conecta
   ao Wi-Fi 2,4 GHz, sincroniza NTP e faz o `POST` com `X-Sensor-Token`. A linha serial continua
   sendo emitida.

> As leituras são sintéticas, mas o endpoint as trata como sensor próprio real
> (`is_demo=false`). Use só para teste e remova `esp32-01` de `data/sensors.csv` depois.

## Configuração

```bash
cp src/secrets.example.h src/secrets.h
# edite src/secrets.h: WIFI_SSID/WIFI_PASSWORD (ou deixe vazio para USB),
# API_URL, SENSOR_TOKEN (o mesmo ILHAS_SENSOR_TOKEN do .env do servidor),
# STATION_ID, STATION_NAME, STATION_LAT, STATION_LON, SEND_INTERVAL_SECONDS.
```

`src/secrets.h` e `.pio/` são ignorados pelo Git. O token nunca deve ser commitado.

## Compilar, gravar e testar

```bash
# compilar + gravar (a primeira vez baixa a toolchain ESP32; ~4 min)
uvx --from platformio pio run -d firmware/esp32_sensor -t upload --upload-port /dev/ttyUSB0

# monitor serial (opcional; Ctrl+C para sair)
uvx --from platformio pio device monitor -d firmware/esp32_sensor -p /dev/ttyUSB0 -b 115200

# enviar uma leitura pela ponte USB (o token vem de .env ou ILHAS_SENSOR_TOKEN)
uv run python tools/serial_sensor_bridge.py --count 1 --timeout 30

# contínuo
uv run python tools/serial_sensor_bridge.py
```

O servidor precisa estar com `ILHAS_SENSOR_TOKEN` definido (ou `ILHAS_SENSOR_TOKENS`) e
reiniciado. Confira `GET /api/health` → `sensor_ingest.enabled = true`.

## Wi-Fi direto

Preencha `WIFI_SSID` (rede 2,4 GHz), `WIFI_PASSWORD`, `API_URL` com o IP do servidor na rede
local e `SENSOR_TOKEN`; regrave. O ESP32 precisa alcançar o servidor na porta 8765 (firewall
liberado) e ter acesso a NTP. Se o Wi-Fi falhar, o modo serial continua funcionando.

Mais detalhes do endpoint, respostas, segurança e limpeza dos dados de teste em
[`docs/SENSORES.md`](../../docs/SENSORES.md).
