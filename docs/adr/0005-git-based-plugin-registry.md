# ADR-0005: Git-basierter, signierter Plugin-Index

- **Status:** Akzeptiert
- **Datum:** 2026-11-28

## Kontext

Der Store braucht ein Verzeichnis verfügbarer Plugins mit Versionen, Vorschauen und Integritätsprüfung,
möglichst ohne eigenen Server-Betrieb.

## Entscheidung

- Plugins liegen in eigenen Git-Repositories, Releases enthalten `.mxp`-Pakete.
- Ein Index-Repository listet die Plugins; Aufnahme per Pull Request.
- CI validiert, berechnet SHA-256-Hashes, signiert eine `index.json` (minisign) und veröffentlicht sie statisch (GitHub Pages).
- Clients prüfen Signatur und Hashes. Mehrere Quellen, auch private oder lokale, sind möglich.

## Alternativen

- **Eigener Store-Server mit Datenbank:** mehr Funktionen (Bewertungen, Statistiken), aber Betriebsaufwand.
- **PyPI:** deckt Content-Plugins und Vorschauen nicht ab, keine Kuratierung.

## Konsequenzen

- Kein Serverbetrieb, transparente Kuratierung über Pull Requests.
- Bewertungen und Download-Statistiken sind nicht ohne Weiteres möglich (später über einen optionalen Dienst).
