# Home-Assistant-Integration

Pixelwand nutzt **zwei Kanäle**: die WebSocket-API zum Lesen von States und Events,
MQTT Discovery zum Steuern des Displays aus HA heraus.

## Lesen (WebSocket-API)

- Authentifizierung mit einem Long-Lived Access Token (`config/secrets.yaml`).
- Beim Start `get_states`, danach `subscribe_events: state_changed` → lokaler State-Cache.
- Nur Entities, die in Szenen, Widgets oder Regeln vorkommen, werden gecacht.
  Die Liste wird automatisch aus der Konfiguration ermittelt.
- Diagrammdaten über `/api/history/period`, gecacht und periodisch aktualisiert.
- Bei Verbindungsabbruch automatisch neu verbinden; das Display zeigt bis dahin die letzten bekannten Werte.

- Verbindung über `wss://` mit Prüfung des Serverzertifikats. Eine eigene CA kann über `ca_file` hinterlegt werden.

## Steuern (MQTT Discovery)

Voraussetzung: ein MQTT-Broker, z. B. das Mosquitto-Add-on. Pixelwand erscheint als Gerät „LED-Matrix“.
Mehrere Displays sind möglich, jedes hat eine eigene `device_id`. Die Entity-Namen in Home Assistant
ergeben sich aus `device_name`; die Tabelle zeigt sie für den Namen „LED-Matrix“.

| Entity | Zweck |
|---|---|
| `light.led_matrix` | An/Aus, Helligkeit |
| `select.led_matrix_playlist` | Aktive Playlist |
| `select.led_matrix_scene` | Szene direkt anzeigen |
| `button.led_matrix_next` | Nächste Szene |
| `text.led_matrix_message` | Schnellnachricht |
| `number.led_matrix_max_power` | Strombegrenzung gesamt (W), je Netzteil zusätzlich `number.led_matrix_<psu>_max_power` |
| `switch.led_matrix_power_limit` | Strombegrenzung an/aus |
| `switch.led_matrix_identify` | Identifizierungsmodus für die Panels |
| `sensor.led_matrix_*` | Aktuelle Szene, Bildrate, wirksame Helligkeit, CPU-Temperatur, Leistung gesamt und je Netzteil |
| `sensor.led_matrix_certificate_expiry` | Ablaufdatum des MQTT-Client-Zertifikats |
| `update.led_matrix_pixelwand` | Pixelwand selbst: installierte und neueste Version, Installieren-Knopf (siehe [updates.md](updates.md)) |
| `update.led_matrix_plugin_<name>` | Je installiertem Store-Plugin: installierte und neueste Version, Installieren-Knopf |

### Topic-Struktur

| Topic | Richtung | Inhalt |
|---|---|---|
| `homeassistant/<component>/<device_id>/<object>/config` | Pixelwand → HA | Discovery (retained) |
| `pixelwand/<device_id>/availability` | Pixelwand → HA | `online` / `offline` (Last Will) |
| `pixelwand/<device_id>/state` | Pixelwand → HA | Zustand als JSON |
| `pixelwand/<device_id>/set/<object>` | HA → Pixelwand | Befehle |
| `pixelwand/<device_id>/notify` | HA → Pixelwand | Benachrichtigungen |
| `pixelwand/<device_id>/update` | Pixelwand → HA | Versionsstand von Pixelwand als JSON |
| `pixelwand/<device_id>/set/self_update` | HA → Pixelwand | `install` aktualisiert Pixelwand |
| `pixelwand/<device_id>/plugins/<plugin>` | Pixelwand → HA | Versionsstand eines Plugins als JSON |
| `pixelwand/<device_id>/set/plugin_update/<plugin-id>` | HA → Pixelwand | `install` spielt das Update ein |
| `homeassistant/status` | HA → Pixelwand | Birth-Message: Discovery nach HA-Neustart erneut senden |

## MQTT mit TLS und x.509

MQTT läuft **ausschließlich verschlüsselt (TLS ≥ 1.2, Port 8883)**. Jeder Client weist sich mit einem
**x.509-Client-Zertifikat** aus (mTLS). Benutzername und Passwort entfallen
([ADR-0006](adr/0006-mqtt-mtls.md)).

### Ablauf

```
 ┌──────────── eigene CA (offline oder step-ca) ────────────┐
 │  signiert: Broker-Zertifikat, Client-Zertifikate          │
 └───────┬──────────────────────┬────────────────────┬───────┘
         ▼                      ▼                    ▼
   Mosquitto (8883)        Home Assistant        pixelwand (Pi)
   require_certificate     MQTT-Integration      CN = pixelwand-<device_id>
   CN → Benutzer + ACL     mit Client-Zert.      Schlüssel bleibt auf dem Pi
```

1. **Eigene CA**, z. B. mit OpenSSL oder smallstep `step-ca`. ECDSA P-256 oder RSA 3072.
2. **Broker-Zertifikat** mit dem Hostnamen bzw. der IP des Brokers als SAN.
3. **Client-Zertifikat für pixelwand:** `pixelwand pki init` erzeugt den privaten Schlüssel
   **auf dem Pi** und eine CSR. Du signierst die CSR mit der CA. Der Schlüssel verlässt das Gerät nie.
4. **Client-Zertifikat für Home Assistant:** Die HA-MQTT-Integration unterstützt Client-Zertifikat,
   Schlüssel und CA in den erweiterten Optionen.
5. **Broker konfigurieren:** TLS-Listener, Client-Zertifikat erzwingen, CN als Benutzername, ACL je Client.

### Zertifikate mit den eingebauten Befehlen

Für eine einfache eigene CA reichen die Bordmittel. Die CA liegt idealerweise nicht auf dem Display.

```bash
# Auf dem Rechner mit der CA
pixelwand pki create-ca --dir ~/pixelwand-ca --password "…"

# Auf dem Pi: Schlüssel und Anfrage erzeugen (der Schlüssel bleibt dort)
sudo pixelwand pki init --cn pixelwand-wohnzimmer

# client.csr zur CA kopieren, dort signieren, client.crt zurück nach /etc/pixelwand/pki/
pixelwand pki sign client.csr --ca ~/pixelwand-ca --out client.crt --password "…"

# Broker-Zertifikat (Hostname bzw. IP des Brokers als SAN)
pixelwand pki init --cn mosquitto --dir ./broker
pixelwand pki sign broker/client.csr --ca ~/pixelwand-ca --out broker/broker.crt --server \
  --san homeassistant.local --san 192.168.1.10 --password "…"
# Der Broker bekommt broker/broker.crt, broker/client.key (als Schlüssel) und ca.crt

# Prüfen
pixelwand pki info /etc/pixelwand/pki/client.crt
pixelwand mqtt test
```

### Mosquitto (Beispiel)

Beim HA-Add-on über die Optionen (Zertifikate unter `/ssl`) oder eine eigene Konfiguration in
`/share/mosquitto`. Die genauen Optionsnamen in der Add-on-Doku prüfen.

```conf
listener 8883
cafile   /ssl/ca.crt
certfile /ssl/broker.crt
keyfile  /ssl/broker.key
tls_version tlsv1.2
require_certificate true
use_identity_as_username true
acl_file /share/mosquitto/acl
```

ACL (`/share/mosquitto/acl`), der Client darf nur seine eigenen Topics:

```conf
user pixelwand-wohnzimmer
topic readwrite pixelwand/wohnzimmer/#
topic write     homeassistant/+/wohnzimmer/#
topic read      homeassistant/status
```

### pixelwand-Konfiguration (`config/mqtt.yaml`)

```yaml
mqtt:
  host: homeassistant.local
  port: 8883
  device_id: wohnzimmer
  client_id: pixelwand-wohnzimmer       # entspricht dem CN des Zertifikats
  tls:
    ca_file:   /etc/pixelwand/pki/ca.crt
    cert_file: /etc/pixelwand/pki/client.crt
    key_file:  /etc/pixelwand/pki/client.key
    key_password: !secret mqtt_key_password   # optional
    min_version: TLSv1.2
    verify_hostname: true                     # nie abschalten; Ausnahme nur für Tests
  discovery_prefix: homeassistant
```

### Betrieb

- **Dateirechte:** `/etc/pixelwand/pki/` gehört dem Dienstbenutzer, Schlüssel mit `0600`.
  Plugin-Hosts haben keinen Zugriff.
- **Zertifikatswechsel ohne Neustart:** Ändern sich die Dateien, baut Pixelwand die Verbindung neu auf.
- **Ablaufüberwachung:** Der Sensor „Zertifikat gültig bis“ liefert das Ablaufdatum; eine Warnung
  richtest du als Automation in Home Assistant ein. `pixelwand pki info` zeigt es auf der Kommandozeile.
  Mit `step-ca` ist eine automatische Erneuerung (ACME/`step ca renew`) möglich.
- **Widerruf:** Ein kompromittiertes Gerät wird über die ACL gesperrt und, falls der Broker es
  unterstützt, über eine CRL.
- **Diagnose:** `pixelwand mqtt test` prüft Verbindung, Zertifikatskette, Hostname und ACL
  (Testnachricht auf das eigene Topic).

## Benachrichtigungen

Zwei gleichwertige Wege:

- MQTT-Topic `pixelwand/<device_id>/notify`
- HA-Event `pixelwand_notify` (z. B. aus einer Automation mit `event:`)

Payload:

```json
{
  "text": "Waschmaschine fertig",
  "icon": "washing",
  "color": "#00c8ff",
  "duration": 10,
  "priority": 5,
  "repeat": 2,
  "scene": null
}
```

| Feld | Bedeutung |
|---|---|
| `priority` | Höhere Werte unterbrechen niedrigere; gleiche Priorität wird in die Warteschlange gestellt |
| `scene` | Optional: statt Lauftext eine bestimmte Szene zeigen |
| `repeat` | Wie oft der Lauftext durchläuft |

## Beispiel-Automation

```yaml
automation:
  - alias: Waschmaschine fertig auf LED-Matrix
    triggers:
      - trigger: state
        entity_id: sensor.waschmaschine_status
        to: "fertig"
    actions:
      - action: mqtt.publish
        data:
          topic: pixelwand/wohnzimmer/notify
          payload: >
            {"text": "Waschmaschine fertig", "icon": "washing", "priority": 5}
```

## Später

- Eine eigene HA-Integration (HACS) als Alternative zu MQTT, mit nativen Services wie `pixelwand.notify`.
