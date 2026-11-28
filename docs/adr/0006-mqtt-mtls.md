# ADR-0006: MQTT nur über TLS mit x.509-Client-Zertifikaten

- **Status:** Akzeptiert
- **Datum:** 2026-11-28

## Kontext

Über MQTT lassen sich das Display steuern, Inhalte einblenden und Strombegrenzungen ändern.
Ein unberechtigter Zugriff im LAN soll das nicht können. Passwörter im Klartext auf dem Gerät sind unerwünscht.

## Entscheidung

- MQTT ausschließlich über TLS ≥ 1.2 (Port 8883) mit Prüfung von Serverzertifikat und Hostname.
- Authentifizierung per x.509-Client-Zertifikat (mTLS). Der CN dient als Benutzername für die Broker-ACL.
- Der private Schlüssel wird auf dem Gerät erzeugt (CSR) und verlässt es nicht.
- Pro Gerät eigenes Zertifikat und eine ACL, die nur die eigenen Topics erlaubt.
- Zertifikatswechsel zur Laufzeit, Ablaufüberwachung als HA-Sensor.

## Alternativen

- **Benutzername/Passwort über TLS:** einfacher, aber das Passwort liegt auf dem Gerät und wird oft wiederverwendet.
- **Unverschlüsselt im LAN:** inakzeptabel, weil Befehle und Inhalte mitgelesen und gefälscht werden können.

## Konsequenzen

- Einmaliger Aufwand für eine eigene CA. Pixelwand liefert dafür Hilfsbefehle (`pixelwand pki`, `pixelwand mqtt test`).
- Home Assistant muss sich ebenfalls per Client-Zertifikat am Broker anmelden.
- Benutzername/Passwort bleibt als Rückfallebene konfigurierbar, ist aber nicht der Standard.
