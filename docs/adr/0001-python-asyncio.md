# ADR-0001: Python und asyncio als Implementierungssprache

- **Status:** Akzeptiert
- **Datum:** 2026-11-28

## Kontext

Die Software muss Rendering, HA-WebSocket, MQTT, Web-UI und Plugin-Verwaltung gleichzeitig
bedienen. Viele Szenen und Plugins sollen schnell entstehen, auch von Dritten.

## Entscheidung

Python 3.11+ mit asyncio für den Kern. Pixelarbeit läuft über Pillow und numpy, also in C.

## Alternativen

- **Rust:** beste Performance und Sicherheit, aber deutlich langsamere Entwicklung und eine höhere Hürde für Plugin-Autoren.
- **Go:** gute Nebenläufigkeit, aber schwächeres Ökosystem für Bildverarbeitung.
- **C++:** passt zur hzeller-Bibliothek, aber hoher Wartungsaufwand.

## Konsequenzen

- Schnelle Entwicklung, großes Ökosystem (aiohttp, aiomqtt, FastAPI, pydantic).
- Der Panel-Refresh ist nicht betroffen: Er läuft im C++-Thread von hzeller außerhalb des GIL.
- Rechenintensive Effekte müssen vektorisiert werden (numpy), im Einzelfall mit numba oder als C-Extension.
