#pragma once

// Copie para src/secrets.h e preencha. src/secrets.h é ignorado pelo Git.

// Wi-Fi 2,4 GHz (o ESP32 clássico não conecta em 5 GHz).
// Deixe WIFI_SSID vazio para usar o modo "somente USB" com tools/serial_sensor_bridge.py.
#define WIFI_SSID ""
#define WIFI_PASSWORD ""

// Endpoint de ingestão (precisa ser alcançável pelo ESP32 na rede local).
#define API_URL "http://192.168.12.75:8765/api/sensors/observations"

// Token configurado no servidor em ILHAS_SENSOR_TOKEN (ou o token da estação em ILHAS_SENSOR_TOKENS).
#define SENSOR_TOKEN "troque-por-um-token-forte"

// Identificação e localização do sensor fake (use coordenadas dentro do município).
#define STATION_ID "esp32-01"
#define STATION_NAME "ESP32 fake (teste USB)"
#define STATION_LAT -22.9068
#define STATION_LON -43.1729

// Intervalo entre leituras (segundos). 30 s é suficiente para testes do endpoint.
#define SEND_INTERVAL_SECONDS 30
#define SERIAL_BAUD 115200
#define LED_PIN 2
