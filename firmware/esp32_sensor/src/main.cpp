/*
 * Sensor fake ESP32 — Ilhas de Calor — Rio de Janeiro
 *
 * Gera leituras sintéticas de temperatura e umidade e:
 *   1) imprime uma linha JSON no USB serial (prefixo "ILHAS_SENSOR ") — sempre;
 *   2) se WIFI_SSID estiver definido e a rede conectar, envia a leitura por HTTP POST
 *      para API_URL com o header X-Sensor-Token.
 *
 * O modo USB (WIFI_SSID vazio) é o testado com tools/serial_sensor_bridge.py:
 * o ESP32 fornece as leituras e o PC faz o POST para a API local.
 *
 * ATENÇÃO: as leituras são FICTÍCIAS. O endpoint as trata como sensor próprio real
 * (is_demo=false); use apenas para teste e remova/limpe data/sensors.csv depois.
 */
#include <Arduino.h>
#include <WiFi.h>
#include <WiFiClient.h>
#include <HTTPClient.h>
#include <math.h>
#include <time.h>

#if __has_include("secrets.h")
#include "secrets.h"
#else
#error "Crie firmware/esp32_sensor/src/secrets.h a partir de secrets.example.h"
#endif

#ifndef WIFI_SSID
#define WIFI_SSID ""
#endif
#ifndef WIFI_PASSWORD
#define WIFI_PASSWORD ""
#endif
#ifndef API_URL
#define API_URL "http://192.168.12.75:8765/api/sensors/observations"
#endif
#ifndef SENSOR_TOKEN
#define SENSOR_TOKEN ""
#endif
#ifndef STATION_ID
#define STATION_ID "esp32-01"
#endif
#ifndef STATION_NAME
#define STATION_NAME "ESP32 fake (teste USB)"
#endif
#ifndef STATION_LAT
#define STATION_LAT -22.9068
#endif
#ifndef STATION_LON
#define STATION_LON -43.1729
#endif
#ifndef SEND_INTERVAL_SECONDS
#define SEND_INTERVAL_SECONDS 30
#endif
#ifndef SERIAL_BAUD
#define SERIAL_BAUD 115200
#endif
#ifndef LED_PIN
#define LED_PIN 2
#endif

struct FakeReading {
  float temperature_c;
  float humidity_pct;
};

static unsigned long sequence_number = 0;
static unsigned long last_send_ms = 0;
static bool first_send = true;
static bool clock_synced = false;
static float fake_temperature = 30.2f;
static float fake_humidity = 66.0f;

static void print_banner() {
  Serial.println();
  Serial.println("[ilhas] Sensor fake ESP32 iniciado");
  Serial.printf("[ilhas] station_id=%s name=%s lat=%.4f lon=%.4f intervalo=%ds\n",
                STATION_ID, STATION_NAME, (double)STATION_LAT, (double)STATION_LON,
                SEND_INTERVAL_SECONDS);
  if (strlen(WIFI_SSID) > 0) {
    Serial.println("[ilhas] modo: USB serial + Wi-Fi HTTP");
  } else {
    Serial.println("[ilhas] modo: somente USB serial (use tools/serial_sensor_bridge.py)");
  }
  Serial.printf("[ilhas] API=%s\n", API_URL);
}

static FakeReading next_fake_reading() {
  // Onda lenta (12 h) + ruído aleatório pequeno; valores plausíveis para o Rio.
  unsigned long seconds = millis() / 1000UL;
  float wave = sinf(2.0f * PI * (float)seconds / (12.0f * 3600.0f));
  float noise = ((float)(esp_random() % 101) - 50.0f) / 100.0f;  // -0,50..+0,50
  float target = 30.5f + 2.0f * wave;
  fake_temperature = constrain(fake_temperature * 0.85f + target * 0.15f + noise * 0.25f, 24.0f, 38.0f);
  fake_humidity = constrain(fake_humidity * 0.85f + (67.0f - 6.0f * wave) * 0.15f - noise * 1.5f, 35.0f, 95.0f);
  FakeReading reading;
  reading.temperature_c = roundf(fake_temperature * 10.0f) / 10.0f;
  reading.humidity_pct = roundf(fake_humidity * 10.0f) / 10.0f;
  return reading;
}

static void emit_serial(const FakeReading &reading) {
  char line[256];
  snprintf(line, sizeof(line),
           "ILHAS_SENSOR {\"station_id\":\"%s\",\"temperature_c\":%.1f,\"humidity_pct\":%.1f,"
           "\"seq\":%lu,\"uptime_s\":%lu}",
           STATION_ID, (double)reading.temperature_c, (double)reading.humidity_pct,
           sequence_number, (unsigned long)(millis() / 1000UL));
  Serial.println(line);
}

static bool connect_wifi() {
  if (strlen(WIFI_SSID) == 0) {
    return false;
  }
  if (WiFi.status() == WL_CONNECTED) {
    return true;
  }
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.printf("[ilhas] conectando ao Wi-Fi %s", WIFI_SSID);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 15000UL) {
    delay(400);
    Serial.print(".");
  }
  Serial.println();
  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf("[ilhas] Wi-Fi conectado, IP=%s\n", WiFi.localIP().toString().c_str());
    return true;
  }
  Serial.println("[ilhas] Wi-Fi indisponível; seguindo somente com serial");
  return false;
}

static bool sync_clock() {
  configTime(0, 0, "pool.ntp.br", "time.google.com");
  Serial.print("[ilhas] sincronizando relógio (NTP)");
  unsigned long start = millis();
  while (time(nullptr) < 1700000000L && millis() - start < 12000UL) {
    delay(400);
    Serial.print(".");
  }
  Serial.println();
  clock_synced = time(nullptr) >= 1700000000L;
  return clock_synced;
}

static String iso_utc_now() {
  time_t now = time(nullptr);
  struct tm tm_utc;
  gmtime_r(&now, &tm_utc);
  char buffer[24];
  strftime(buffer, sizeof(buffer), "%Y-%m-%dT%H:%M:%SZ", &tm_utc);
  return String(buffer);
}

static bool post_reading(const FakeReading &reading) {
  if (!connect_wifi()) {
    return false;
  }
  if (!clock_synced && !sync_clock()) {
    Serial.println("[ilhas] sem hora NTP; POST não enviado (modo serial segue ativo)");
    return false;
  }
  if (strlen(SENSOR_TOKEN) == 0) {
    Serial.println("[ilhas] SENSOR_TOKEN vazio; POST não enviado");
    return false;
  }
  String observed_at = iso_utc_now();
  char body[420];
  snprintf(body, sizeof(body),
           "{\"station_id\":\"%s\",\"name\":\"%s\",\"latitude\":%.6f,\"longitude\":%.6f,"
           "\"observed_at\":\"%s\",\"temperature_c\":%.1f,\"humidity_pct\":%.1f}",
           STATION_ID, STATION_NAME, (double)STATION_LAT, (double)STATION_LON,
           observed_at.c_str(), (double)reading.temperature_c, (double)reading.humidity_pct);

  WiFiClient client;
  HTTPClient http;
  http.setTimeout(8000);
  if (!http.begin(client, API_URL)) {
    Serial.println("[ilhas] HTTP begin falhou");
    return false;
  }
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Sensor-Token", SENSOR_TOKEN);
  int code = http.POST((uint8_t *)body, strlen(body));
  if (code > 0) {
    Serial.printf("[ilhas] POST HTTP %d: %s\n", code, http.getString().c_str());
  } else {
    Serial.printf("[ilhas] POST falhou: %s\n", http.errorToString(code).c_str());
  }
  http.end();
  return code == 200 || code == 201;
}

void setup() {
  pinMode(LED_PIN, OUTPUT);
  digitalWrite(LED_PIN, LOW);
  Serial.begin(SERIAL_BAUD);
  delay(1200);  // dá tempo ao host/bridge de abrir a porta após o reset
  randomSeed(esp_random());
  fake_temperature = 29.5f + (float)(esp_random() % 20) / 10.0f;
  fake_humidity = 60.0f + (float)(esp_random() % 15);
  print_banner();
  if (strlen(WIFI_SSID) > 0) {
    if (connect_wifi()) {
      sync_clock();
    }
  }
}

void loop() {
  unsigned long now_ms = millis();
  unsigned long interval_ms = (unsigned long)SEND_INTERVAL_SECONDS * 1000UL;
  if (first_send || now_ms - last_send_ms >= interval_ms) {
    first_send = false;
    last_send_ms = now_ms;
    sequence_number++;
    FakeReading reading = next_fake_reading();
    emit_serial(reading);
    digitalWrite(LED_PIN, HIGH);
    if (strlen(WIFI_SSID) > 0) {
      post_reading(reading);
    }
    digitalWrite(LED_PIN, LOW);
  }
  delay(20);
}
