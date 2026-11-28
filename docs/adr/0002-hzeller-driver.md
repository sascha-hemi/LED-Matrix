# ADR-0002: hzeller/rpi-rgb-led-matrix als Panel-Treiber

- **Status:** Akzeptiert
- **Datum:** 2026-11-28

## Kontext

HUB75-Panels müssen vom Pi aus ständig gemultiplext und per PWM angesteuert werden. Das ist zeitkritisch.

## Entscheidung

Wir nutzen [hzeller/rpi-rgb-led-matrix](https://github.com/hzeller/rpi-rgb-led-matrix) über die Python-Bindings.

## Alternativen

- **Eigener Treiber:** viel Aufwand, kein Mehrwert.
- **Adafruit-Varianten:** basieren auf hzeller, sind aber weniger flexibel.
- **Pi 5 / PIO-basierte Treiber:** noch nicht ausgereift.

## Konsequenzen

- Unterstützt 3 parallele Ketten, beliebige Pixel-Mapper (`Remap`) und Double-Buffering.
- Bindet die Hardware an Pi 4 / CM4 (kein Pi 5).
- Braucht Root für die Initialisierung; die Bibliothek gibt die Rechte danach selbst ab.
