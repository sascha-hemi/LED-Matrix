# ADR-0007: Updates für Pixelwand über signierte Pakete und einen privilegierten Helfer

- **Status:** Akzeptiert
- **Datum:** 2026-11-28

## Kontext

Pixelwand soll sich aus Home Assistant heraus aktualisieren lassen. Der Dienst startet als root (GPIO),
gibt die Rechte danach ab und führt Plugins von Dritten aus. Er darf deshalb weder seine eigene
Installation verändern noch bestimmen können, welcher Code als root installiert wird.

## Entscheidung

- Releases sind Python-Pakete (Wheels), eingetragen in einer mit minisign signierten Release-Liste
  samt SHA-256.
- Der Dienst prüft nur auf neue Versionen und legt eine Anforderungsdatei ab.
- Ein eigener systemd-Dienst (root, ausgelöst über eine Path-Unit) führt das Update aus. Er liest Quelle
  und Schlüssel ausschließlich aus `/etc/pixelwand/update.yaml` (root) und ignoriert den Inhalt der Anforderung.
- Vor dem Neustart wird die neue Version gegen die vorhandene Konfiguration getestet, nach dem Neustart
  45 Sekunden beobachtet. Bei Fehlern werden die gesicherten Paketordner wiederhergestellt.
- Installiert wird nur auf Anforderung, nie automatisch.

## Alternativen

- **`git pull` im Installationsordner:** keine Signaturprüfung, kein sauberes Zurückrollen, braucht
  Schreibrechte des Dienstes.
- **Dienst aktualisiert sich selbst:** ein kompromittiertes Plugin könnte Code einschleusen, der beim
  nächsten Start als root läuft.
- **Zwei vollständige Umgebungen (blau/grün):** sauberstes Zurückrollen, aber der Panel-Treiber müsste
  in jede Umgebung neu gebaut werden.
- **Image-Updates (A/B-Partitionen):** für ein Hobbyprojekt zu aufwendig.

## Konsequenzen

- Ein kompromittierter Dienst kann höchstens das Einspielen des neuesten, signierten Releases auslösen.
- Der private Signaturschlüssel ist der zentrale Vertrauensanker und muss sicher verwahrt werden.
- Abhängigkeiten werden beim Zurückrollen nicht zurückgesetzt.
- Ohne systemd gibt es die Beobachtung nach dem Neustart nicht.
