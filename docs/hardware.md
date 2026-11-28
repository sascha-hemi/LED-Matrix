# Hardware

## Referenzaufbau

| Komponente | Modell | Hinweise |
|---|---|---|
| Rechner | Raspberry Pi 4 / CM4 | Pi 5 wird von hzeller (RP1) nicht unterstützt. CM4 braucht ein Carrier-Board mit 40-Pin-Header. |
| Controller | Joy-IT RB-MATRIXCTRL | 3× HUB75, Level-Shifter 3,3 → 5 V, Lüfter, versorgt den Pi mit |
| Panels | Joy-IT LED-Matrix01 | 64×64, P3, 1/32 Scan, 192×192 mm, 5 V, max. 40 W |

## Verkabelung

- **E-Leitung:** Das LED-Matrix01 führt Adresse E auf HUB75-Pin 8. Den Jumper auf dem RB-MATRIXCTRL auf **8** setzen.
- **Ausgänge:** Panel 1/2/3 auf dem Board entsprechen den parallelen Ketten 0/1/2.
- Panels einer Kette werden über die Flachbandkabel von OUT nach IN verbunden.

## Stromversorgung

| Panels | Max. Leistung | Max. Strom bei 5 V |
|---|---|---|
| 1 | 40 W | 8 A |
| 6 | 240 W | 48 A |

- Jedes Panel einzeln einspeisen, nicht über die Kette durchschleifen.
- Leitungsquerschnitt passend wählen (bei 8 A je Panel mind. 1,5 mm² auf kurzer Strecke).
- Massen von Netzteilen und Pi verbinden.
- In der Praxis liegt der Verbrauch deutlich unter dem Maximum.
- **Netzteile sind frei wählbar:** Anzahl, Leistung und Zuordnung zu den Panels werden in
  `display.yaml` eingetragen. Pixelwand begrenzt dann pro Netzteil und gesamt auf die
  eingestellten Werte. Die Limits lassen sich jederzeit ändern
  (siehe [configuration.md](configuration.md#strombegrenzung)).
- Als Limit etwa 80–90 % der Nennleistung des Netzteils einstellen.

## Bring-up (Meilenstein M0)

1. Raspberry Pi OS Lite 64-bit installieren.
2. Onboard-Audio deaktivieren (stört das PWM-Timing):
   `dtparam=audio=off` in `/boot/firmware/config.txt` und `snd_bcm2835` blacklisten.
3. Einen Kern für den Refresh reservieren: `isolcpus=3` in `/boot/firmware/cmdline.txt`.
4. hzeller-Bibliothek bauen und mit einem Panel testen:
   `--led-rows=64 --led-cols=64 --led-gpio-mapping=regular --led-slowdown-gpio=3`
5. Auf 6 Panels erweitern: `--led-chain=2 --led-parallel=3`, Anordnung mit `--led-pixel-mapper` prüfen.
6. Mit `--led-show-refresh` die Refresh-Rate messen und `--led-pwm-bits` /
   `--led-pwm-lsb-nanoseconds` abstimmen.
7. Ermittelte Werte in `config/display.yaml` übernehmen.

## Offen

- Das GPIO-Mapping des RB-MATRIXCTRL (`regular` oder eigenes) ist laut Joy-IT-Anleitung noch zu prüfen.
