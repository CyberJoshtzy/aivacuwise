/*
  AiVacuwise SMS Sender
  ESP32 DEVKIT (on expansion board) + A7670E 4G GSM module

  Wiring
    A7670E T  -> ESP32 GPIO16 (S pin of D16)
    A7670E R  -> ESP32 GPIO17 (S pin of D17)
    A7670E G  -> common GND (breadboard blue rail / any G pin)
    A7670E V  -> 5V 2A supply +   (supply - to the module's other G)
    Green LED -> GPIO25 through 220 ohm  (blinks twice when an SMS is sent)
    Red LED   -> GPIO26 through 220 ohm  (blinks 3 times and stays on when an SMS fails, or Wi-Fi/server/GSM has a problem)

  What it does
    1. Connects to Wi-Fi by itself: the laptop hotspot first (offline mode), then the
       home or barangay Wi-Fi. If the connection drops, it tries both again.
    2. Every 3 seconds asks the laptop server for the next message:
         GET  /sms/device/next           (header X-SMS-Key)
    3. Sends it as a normal SMS through the SIM card.
    4. Reports the result:
         POST /sms/device/{id}/result    {"ok":true} or {"ok":false,"error":"..."}

  Testing
    Open Tools > Serial Monitor at 115200 baud, line ending "Both NL & CR".
    The startup check prints the SIM status, network registration and signal.
    Anything you type in the Serial Monitor (for example AT+CSQ) is sent straight
    to the module, so you can test AT commands by hand.

  Before uploading, change the settings below (both Wi-Fi passwords and the SMS key).
*/

#include <WiFi.h>
#include <HTTPClient.h>

// ---------------- settings (change these) ----------------
// Tried in this order. The laptop is 192.168.100.200 on both, so SERVER_URL stays the same.
const char* WIFI_SSID_1     = "AiVacuwise-Offline";          // laptop hotspot (offline mode)
const char* WIFI_PASSWORD_1 = "YOUR_HOTSPOT_PASSWORD";
const char* WIFI_SSID_2     = "Converge_2.4GHz_Xp96";        // home or barangay Wi-Fi
const char* WIFI_PASSWORD_2 = "YOUR_WIFI_PASSWORD";
const char* SERVER_URL    = "http://192.168.100.200:8000";   // laptop server, no slash at the end
const char* SMS_KEY       = "SAME_AS_SMS_DEVICE_KEY_IN_.env";
// ----------------------------------------------------------

const int MODEM_RX = 16;   // ESP32 receives on GPIO16 (from module T)
const int MODEM_TX = 17;   // ESP32 sends on GPIO17 (to module R)
const int LED_GREEN = 25;
const int LED_RED = 26;
const unsigned long POLL_MS = 3000;

HardwareSerial modem(2);
unsigned long lastPoll = 0;
bool gsmReady = false;
int serverMisses = 0;                               // polls in a row where the laptop did not answer

// ---------- small helpers ----------
void red(bool on) { digitalWrite(LED_RED, on ? HIGH : LOW); }

void blinkRed(int times) {                          // a message could not be sent
  for (int i = 0; i < times; i++) {
    digitalWrite(LED_RED, HIGH); delay(150);
    digitalWrite(LED_RED, LOW);  delay(150);
  }
  digitalWrite(LED_RED, HIGH);                      // stays on until a message goes through
}

void blinkGreen(int times) {
  for (int i = 0; i < times; i++) {
    digitalWrite(LED_GREEN, HIGH); delay(150);
    digitalWrite(LED_GREEN, LOW);  delay(150);
  }
}

// Send an AT command and wait for one of the expected words. Returns everything the module said.
String at(const String& cmd, unsigned long timeoutMs = 2000, const char* want = "OK") {
  while (modem.available()) modem.read();          // clear old text
  if (cmd.length()) modem.println(cmd);
  String reply;
  unsigned long start = millis();
  while (millis() - start < timeoutMs) {
    while (modem.available()) reply += (char)modem.read();
    if (reply.indexOf(want) >= 0 || reply.indexOf("ERROR") >= 0) break;
    delay(5);
  }
  reply.trim();
  Serial.printf(">> %s\n%s\n", cmd.c_str(), reply.c_str());
  return reply;
}

// ---------- GSM ----------
bool checkGsm() {
  if (at("AT").indexOf("OK") < 0) {
    Serial.println("!! Module does not answer. Check power, T->16, R->17 and common GND.");
    return false;
  }
  at("ATE0");                                       // stop echo
  String sim = at("AT+CPIN?");
  if (sim.indexOf("READY") < 0) {
    Serial.println("!! SIM not ready. Check that the SIM is inserted the right way and has no PIN.");
    return false;
  }
  at("AT+CSQ");                                     // signal: 10 to 31 is fine, 99 = no signal
  String reg = at("AT+CREG?") + at("AT+CEREG?");
  bool registered = reg.indexOf(",1") >= 0 || reg.indexOf(",5") >= 0;   // 1 = home, 5 = roaming
  if (!registered) Serial.println("!! Not registered on the network yet. Check the antenna and wait.");
  at("AT+CMGF=1");                                  // text mode SMS
  at("AT+CSCS=\"GSM\"");
  return registered;
}

bool sendSms(const String& phone, const String& body, String& err) {
  at("AT+CMGF=1");
  String r = at("AT+CMGS=\"" + phone + "\"", 5000, ">");
  if (r.indexOf(">") < 0) { err = "module did not give the > prompt"; return false; }
  modem.print(body);
  modem.write(26);                                  // Ctrl+Z ends the message
  r = at("", 60000, "+CMGS");                       // wait up to 60 s for the network
  if (r.indexOf("+CMGS") >= 0) return true;
  err = r.length() ? r : "no reply from module";
  err.replace("\"", "'");
  err.replace("\r", " ");
  err.replace("\n", " ");
  return false;
}

// Replace letters that a plain text SMS cannot carry (n with tilde, curly quotes, dashes).
String plainText(const String& in) {
  String out;
  for (int i = 0; i < (int)in.length(); i++) {
    unsigned char c = in[i];
    if (c < 128) { out += (char)c; continue; }
    if (c == 0xC3 && i + 1 < (int)in.length()) {              // 2-byte letters like ñ, é
      unsigned char d = in[++i];
      if (d == 0xB1) out += 'n'; else if (d == 0x91) out += 'N';
      else if (d >= 0xA0 && d <= 0xA5) out += 'a'; else if (d >= 0xA8 && d <= 0xAB) out += 'e';
      else if (d >= 0xAC && d <= 0xAF) out += 'i'; else if (d >= 0xB2 && d <= 0xB6) out += 'o';
      else if (d >= 0xB9 && d <= 0xBC) out += 'u'; else out += '?';
      continue;
    }
    if (c == 0xE2 && i + 2 < (int)in.length()) {              // 3-byte quotes and dashes
      unsigned char d = in[i + 2]; i += 2;
      if (d == 0x98 || d == 0x99) out += '\''; else if (d == 0x9C || d == 0x9D) out += '"';
      else out += '-';
      continue;
    }
    // skip any other multi-byte character
    while (i + 1 < (int)in.length() && ((unsigned char)in[i + 1] & 0xC0) == 0x80) i++;
  }
  return out;
}

// A single SMS holds 160 characters. Longer messages are sent as parts "(1/2) ...", "(2/2) ...".
bool sendLongSms(const String& phone, const String& text, String& err) {
  String body = plainText(text);
  if (body.length() <= 160) return sendSms(phone, body, err);
  const int CHUNK = 150;                                     // leaves room for "(1/3) "
  int parts = (body.length() + CHUNK - 1) / CHUNK;
  int pos = 0;
  for (int n = 1; n <= parts && pos < (int)body.length(); n++) {
    int end = min(pos + CHUNK, (int)body.length());
    if (end < (int)body.length()) {                          // cut at a space, not mid-word
      int sp = body.lastIndexOf(' ', end);
      if (sp > pos + 100) end = sp;
    }
    String part = "(" + String(n) + "/" + String(parts) + ") " + body.substring(pos, end);
    part.trim();
    if (!sendSms(phone, part, err)) return false;
    pos = end;
    while (pos < (int)body.length() && body[pos] == ' ') pos++;
    delay(1000);
  }
  return true;
}

// ---------- Wi-Fi and server ----------
bool tryWifi(const char* ssid, const char* pass) {
  if (!ssid || !ssid[0]) return false;
  Serial.printf("Connecting to Wi-Fi %s ...\n", ssid);
  WiFi.disconnect();
  delay(200);
  WiFi.begin(ssid, pass);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) delay(250);   // up to 10 s
  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf("Wi-Fi OK (%s), ESP32 IP: ", ssid); Serial.println(WiFi.localIP());
    return true;
  }
  Serial.printf("   %s not available.\n", ssid);
  return false;
}

bool wifiUp() {
  if (WiFi.status() == WL_CONNECTED) return true;
  if (tryWifi(WIFI_SSID_1, WIFI_PASSWORD_1)) return true;   // laptop hotspot first
  if (tryWifi(WIFI_SSID_2, WIFI_PASSWORD_2)) return true;   // then home or barangay Wi-Fi
  Serial.println("!! Wi-Fi failed on both networks. Check the names and passwords (2.4 GHz only).");
  return false;
}

// Pull "key":value out of the small JSON the server sends.
String jsonValue(const String& json, const String& key) {
  int k = json.indexOf("\"" + key + "\"");
  if (k < 0) return "";
  int c = json.indexOf(':', k);
  int i = c + 1;
  while (i < (int)json.length() && json[i] == ' ') i++;
  if (json[i] == '"') {
    String out;
    for (int j = i + 1; j < (int)json.length(); j++) {
      char ch = json[j];
      if (ch == '\\' && j + 1 < (int)json.length()) {
        char n = json[++j];
        out += (n == 'n') ? '\n' : n;
      } else if (ch == '"') break;
      else out += ch;
    }
    return out;
  }
  int e = i;
  while (e < (int)json.length() && json[e] != ',' && json[e] != '}') e++;
  return json.substring(i, e);
}

void report(const String& id, bool ok, const String& err) {
  HTTPClient http;
  http.begin(String(SERVER_URL) + "/sms/device/" + id + "/result");
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-SMS-Key", SMS_KEY);
  String body = ok ? "{\"ok\":true}" : "{\"ok\":false,\"error\":\"" + err.substring(0, 150) + "\"}";
  int code = http.POST(body);
  Serial.printf("Reported message %s: %s (HTTP %d)\n", id.c_str(), ok ? "sent" : "failed", code);
  http.end();
}

bool poll() {                                       // true when a message was handled
  if (!wifiUp()) { red(true); return false; }
  HTTPClient http;
  http.begin(String(SERVER_URL) + "/sms/device/next");
  http.addHeader("X-SMS-Key", SMS_KEY);
  int code = http.GET();
  if (code <= 0) {                                  // no answer at all: the laptop may be on the other network
    http.end();
    red(true);
    if (++serverMisses >= 5) {                      // about 30 to 40 s: drop this Wi-Fi and try both again
      Serial.println("!! Laptop server not reachable on this Wi-Fi. Trying the networks again.");
      serverMisses = 0;
      WiFi.disconnect();
    }
    return false;
  }
  serverMisses = 0;
  if (code == 204) {                                // nothing to send
    http.end();
    red(!gsmReady);
    return false;
  }
  if (code != 200) {
    Serial.printf("!! Server answered HTTP %d. ", code);
    if (code == 401) Serial.println("SMS_KEY does not match SMS_DEVICE_KEY in .env.");
    else if (code == 503) Serial.println("SMS_DEVICE_KEY is not set in the laptop .env.");
    else Serial.println("Is the laptop server running and reachable?");
    http.end();
    red(true);
    return false;
  }
  String json = http.getString();
  http.end();
  String id = jsonValue(json, "id");
  String phone = jsonValue(json, "phone");
  String body = jsonValue(json, "body");
  Serial.printf("Sending SMS #%s to %s\n", id.c_str(), phone.c_str());

  if (!gsmReady) gsmReady = checkGsm();
  String err;
  bool ok = gsmReady && sendLongSms(phone, body, err);
  if (!gsmReady && err.length() == 0) err = "GSM module not ready";
  report(id, ok, err);
  if (ok) { red(false); blinkGreen(2); }            // green = sent
  else    { blinkRed(3); gsmReady = false; }        // red = failed; resend it from the website
  return true;
}

// ---------- main ----------
void setup() {
  pinMode(LED_GREEN, OUTPUT);
  pinMode(LED_RED, OUTPUT);
  red(true);                                        // red stays on until everything is ready
  Serial.begin(115200);
  modem.begin(115200, SERIAL_8N1, MODEM_RX, MODEM_TX);
  delay(1500);
  Serial.println("\n=== AiVacuwise SMS Sender ===");

  Serial.println("Waiting for the A7670E to start (up to 20 s)...");
  for (int i = 0; i < 10 && at("AT", 1000).indexOf("OK") < 0; i++) delay(1000);
  gsmReady = checkGsm();
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);                             // keep Wi-Fi awake so the server is always reachable
  bool wifi = wifiUp();

  if (gsmReady && wifi) { red(false); blinkGreen(2); Serial.println("READY: waiting for messages."); }
  else Serial.println("NOT READY: read the !! lines above. Red LED stays on.");
}

void loop() {
  // Serial Monitor -> module (type AT commands by hand)
  while (Serial.available()) modem.write(Serial.read());
  // module -> Serial Monitor
  while (modem.available()) Serial.write(modem.read());

  if (millis() - lastPoll >= POLL_MS) {
    lastPoll = millis();
    if (poll()) lastPoll = 0;                       // more may be waiting: ask again right away
  }
}
