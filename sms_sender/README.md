# SMS Alert Sender (ESP32 + A7670E)

Arduino code for the device that sends AiVacuwise text alerts through a SIM card.
The laptop server queues messages; this device picks them up over the local Wi-Fi
every 3 seconds, sends them as SMS and reports back. No internet is needed.

## Wiring
| From | To |
|---|---|
| A7670E T | ESP32 GPIO16 (S pin of D16) |
| A7670E R | ESP32 GPIO17 (S pin of D17) |
| A7670E G, ESP32 G, LED short legs | common GND (breadboard blue rail) |
| A7670E V | 5V 2A supply + (supply - to the GND rail) |
| Green LED (sent) | GPIO25 through 220 ohm |
| Red LED (problem) | GPIO26 through 220 ohm |

The ESP32 needs its own power (USB-C). The 5V 2A supply powers only the A7670E.

## Setup
1. Laptop `.env`: `SMS_ENABLED=1` and `SMS_DEVICE_KEY=<long random text>`, then `sudo systemctl restart aivacuwise`.
2. Arduino IDE: board package "esp32 by Espressif", board "DOIT ESP32 DEVKIT V1".
3. In `aivacuwise_sms_sender.ino` set `WIFI_PASSWORD_1` (laptop hotspot `AiVacuwise-Offline`), `WIFI_SSID_2` and `WIFI_PASSWORD_2` (home or barangay Wi-Fi), `SERVER_URL` and `SMS_KEY` (same as `SMS_DEVICE_KEY`). The device tries the hotspot first, then the other Wi-Fi, and switches by itself if the laptop moves to the other network. Do not commit your real passwords or key.
4. Upload, open the Serial Monitor at 115200 baud and wait for `READY: waiting for messages.`
5. On the website open **SMS Alerts** and send a test message to your own number.

Messages longer than 160 characters are sent as parts marked (1/2), (2/2).
