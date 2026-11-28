# ADR-0004: Code-Plugins in eigenen Prozessen

- **Status:** Akzeptiert
- **Datum:** 2026-11-28

## Kontext

Plugins aus einem Store sind fremder Code. Sie dürfen das Display nicht zum Absturz bringen,
sich gegenseitig keine Abhängigkeiten zerschießen und nicht unkontrolliert auf HA oder das Netz zugreifen.

## Entscheidung

- Content-Plugins (ohne Code) lädt der Kern direkt.
- Jedes Code-Plugin läuft in einem eigenen **Plugin-Host-Prozess** mit eigenem
  Abhängigkeitsordner. Unprivilegierter Benutzer und systemd-Sandboxing folgen (noch offen).
- Frames werden über **Shared Memory** übergeben, Steuerung und Datenzugriff laufen über **JSON-RPC** (Pipes).
- HA-, Netzwerk- und Dateizugriffe gehen über einen Berechtigungs-Proxy im Kern, gemäß Manifest.

## Alternativen

- **Alles im Hauptprozess:** einfach, aber ein fehlerhaftes Plugin legt alles lahm, und es gibt keine Rechtekontrolle.
- **WebAssembly:** beste Isolation, aber Python-Plugins wären dort heute unpraktisch. Als zweite Laufzeit später vorgesehen.
- **Container pro Plugin:** zu schwer für einen Pi.

## Konsequenzen

- Hohe Robustheit; Abstürze werden mit Neustart und Backoff behandelt.
- Etwas mehr Speicher pro Plugin (ein Python-Prozess je Plugin, ca. 20–40 MB).
- Die SDK-API muss serialisierbar bleiben, was gleichzeitig eine saubere, stabile Schnittstelle erzwingt.
