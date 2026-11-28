# ADR-0003: Virtuelle Leinwand mit konfigurierbarem Panel-Layout

- **Status:** Akzeptiert
- **Datum:** 2026-11-28

## Kontext

Anzahl, Anordnung und Rotation der Panels sowie die Zahl der Ausgänge sollen frei wählbar sein,
ohne dass Szenen oder Plugins davon wissen müssen.

## Entscheidung

Alle Szenen zeichnen auf eine virtuelle Leinwand. Die Layout-Konfiguration (Ausgang, Kettenindex,
Position, Rotation, Spiegelung je Panel) wird in hzeller-Optionen und eine Indextabelle übersetzt,
mit der jeder Frame per numpy in den physischen Framebuffer umsortiert wird.
Weitere Outputs (Simulator, Web-Vorschau, DDP) bekommen dieselbe Leinwand.

## Alternativen

- **Szenen kennen die Panels:** einfacher am Anfang, aber jedes neue Layout bricht Szenen.
- **`Remap`-Pixel-Mapper von hzeller:** kann keine Spiegelung und hängt von der Bibliotheksversion ab.
  Das Umsortieren per numpy kostet bei 25.000 Pixeln nur Mikrosekunden.

## Konsequenzen

- Plugins sind layoutunabhängig; ein Layoutwechsel ist reine Konfiguration.
- Szenen müssen mit verschiedenen Leinwandgrößen umgehen können (`min_canvas` im Manifest).
- Multi-Node-Displays lassen sich später durch Aufteilen der Leinwand ergänzen.
