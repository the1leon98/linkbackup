# linkbackup

[![CI](https://github.com/the1leon98/linkbackup/actions/workflows/ci.yml/badge.svg)](https://github.com/the1leon98/linkbackup/actions/workflows/ci.yml)

Hardlink-based versioned folder backups for Windows and Linux. Python 3.11+, no runtime dependencies.

![How hardlink snapshots work](docs/images/hardlinks.svg)

## Screenshots

**Three backups in a row:** the first run copies everything, later runs only copy what changed
and hardlink the rest. / *Drei Backups nacheinander: Der erste Lauf kopiert alles, danach wird
nur Geändertes kopiert.*

![linkbackup backup](docs/images/backup.png)

**Each snapshot looks like a complete folder, but only the first one really uses space**
(`du` counts hardlinked data once). / *Jeder Snapshot ist ein vollständiger Ordner, belegt aber
kaum zusätzlichen Platz.*

![linkbackup list, du and tree](docs/images/list.png)

**`verify` detects damaged files, `restore` never overwrites without `--force`.** /
*`verify` erkennt beschädigte Dateien, `restore` überschreibt nichts ohne `--force`.*

![linkbackup verify and restore](docs/images/verify-restore.png)

<sub>Screenshots show real output of the tool from a demo run (Linux, simulated dates).</sub>

## English summary

`linkbackup` backs up a few important folders into timestamped snapshots on a target drive.
Every run creates a complete snapshot. Files that did not change since the previous snapshot
are hardlinked instead of copied, so they take no additional space (same idea as
`rsync --link-dest` or Apple Time Machine). Every snapshot is a normal folder you can browse.

Hardlinks need a file system that supports them: NTFS (Windows) or ext4 and similar (Linux).
FAT32 and exFAT do not. By default `linkbackup` stops with an explanation on such a target.

Install and first run:

```
pip install .
copy linkbackup.example.toml linkbackup.toml     (Linux: cp)
# edit linkbackup.toml: set target and sources
linkbackup backup --dry-run
linkbackup backup
linkbackup list
linkbackup restore latest --to C:/Restore
```

Commands: `backup`, `list`, `prune`, `restore`, `verify`. Exit codes: 0 OK, 1 error or files
failed, 2 configuration error. Relative paths in the config file are resolved against the
folder that contains the config file. A file that cannot be read keeps its version from the
previous snapshot and is reported as failed. The full documentation is below in German.

## Deutsch

### Was das Tool tut

`linkbackup` sichert wenige, oft geänderte Ordner versioniert auf ein Ziellaufwerk, zum Beispiel
einen USB-Stick. Jeder Lauf erzeugt einen **Snapshot**, also eine vollständige Momentaufnahme
aller konfigurierten Quellordner. Dateien, die sich seit dem letzten Snapshot nicht geändert
haben, werden nicht erneut kopiert, sondern per **Hardlink** auf die Datei im vorherigen Snapshot
verlinkt. Ein Hardlink ist ein zweiter Name für dieselben Daten auf dem Datenträger. Die Datei
belegt deshalb nur einmal Platz, erscheint aber in jedem Snapshot als normale Datei.

![Hardlink-Snapshots als Schaubild](docs/images/hardlinks.svg)

Im Schaubild ist `KW48.md` unverändert. Sie ist in allen drei Snapshots dieselbe Datei auf dem
Datenträger (gleiche Farbe) und belegt nur einmal Platz. `KW49.md` wurde am 2. Dezember geändert.
Deshalb gibt es sie zweimal: die alte Version im ersten Snapshot, die neue in den beiden
späteren. Wird ein Snapshot gelöscht, bleiben die Daten erhalten, solange ein anderer Snapshot
sie noch verwendet.

Weitere Eigenschaften:

- Die Quellordner werden nie verändert.
- Ein Lauf arbeitet zuerst in einem Ordner `<Zeitstempel>.incomplete`. Erst am Ende wird er
  umbenannt und gilt dann als gültiger Snapshot. Abgebrochene Läufe werden nie als Basis
  benutzt und beim nächsten Lauf entfernt.
- Fertige Snapshots sind schreibgeschützt, weil eine Änderung an einer verlinkten Datei alle
  Snapshots beträfe, die sie enthalten.
- Eine Sperrdatei (`linkbackup.lock`) verhindert, dass zwei Läufe gleichzeitig arbeiten.
- Ein Manifest pro Snapshot (`manifest.json`) enthält Pfad, Größe, Änderungszeit und SHA-256
  jeder Datei. Damit kann `verify` Beschädigungen erkennen.

Aufbau auf dem Ziel:

```
E:/Backups/
  2026-12-01_18-00-00/
    ausbildung/ ...
    manifest.json
  2026-12-03_18-00-00/
    ...
  2026-12-03_19-00-00.incomplete/    laufender oder abgebrochener Lauf
  linkbackup.lock
  linkbackup.log
```

### Installation

Voraussetzung ist Python 3.11 oder neuer. Im Projektordner:

```
pip install .
```

Danach steht der Befehl `linkbackup` zur Verfügung. Alternativ funktioniert
`python -m linkbackup`.

### Schnellstart

1. Beispielkonfiguration kopieren und anpassen (Pfade in TOML am besten mit `/` schreiben, also `C:/Users/...`):

   ```
   copy linkbackup.example.toml linkbackup.toml
   ```

2. Trockenlauf, der nichts schreibt:

   ```
   linkbackup backup --dry-run
   ```

3. Echtes Backup, danach Snapshots ansehen und prüfen:

   ```
   linkbackup backup
   linkbackup list
   linkbackup verify
   ```

4. Wiederherstellen in einen leeren Ordner:

   ```
   linkbackup restore latest --to C:/Wiederherstellung
   ```

### Befehle

Die Option `--config DATEI` steht **vor** dem Befehl, zum Beispiel
`linkbackup --config D:/linkbackup.toml backup`. Ohne Angabe wird `linkbackup.toml` im
aktuellen Ordner gelesen. `linkbackup --version` zeigt die Version.

| Befehl | Wirkung |
|---|---|
| `backup [--dry-run]` | Erzeugt einen neuen Snapshot aller Quellen und räumt danach automatisch alte Snapshots auf (`prune`). Mit `--dry-run` wird nur angezeigt, wie viele Dateien kopiert und verlinkt würden und welche Snapshots entfernt würden. |
| `list` | Zeigt alle Snapshots mit Name, Dateianzahl und Größe der neu hinzugekommenen Daten. |
| `prune [--dry-run]` | Löscht die ältesten Snapshots über `keep` hinaus. Mit `--dry-run` wird nur angezeigt, was entfernt würde. |
| `restore SNAPSHOT --to ORDNER [--source NAME] [--force]` | Kopiert einen Snapshot (`SNAPSHOT` ist ein Name aus `list` oder `latest`) in den Zielordner. `--source` stellt nur eine Quelle wieder her. Ohne `--force` bricht der Befehl ab, wenn dort Dateien überschrieben würden. Der Zielordner darf nicht im Backup-Ziel liegen. Fehlt eine Datei aus dem Manifest im Snapshot, wird nichts wiederhergestellt. Wiederhergestellte Dateien sind nicht schreibgeschützt. |
| `verify [SNAPSHOT \| --all]` | Berechnet die SHA-256 aller Dateien neu und vergleicht mit dem Manifest. Ohne Angabe wird der neueste Snapshot geprüft, mit `--all` jeder. Meldet fehlende und beschädigte Dateien. |

Beispielausgabe von `backup`:

```
Snapshot 2026-12-03_18-00-00: 3 copied (1.2 MB), 412 linked, 0.8s
```

Warnungen (zum Beispiel übersprungene symbolische Links oder nicht lesbare Dateien) erscheinen
auf der Fehlerausgabe und, bei `backup`, zusätzlich in `linkbackup.log` im Zielordner. Bricht
ein `backup` ab, steht auch die Fehlermeldung im Log.

Ist eine Datei nicht lesbar (zum Beispiel weil sie in Word geöffnet ist), übernimmt der neue
Snapshot ihre Version aus dem vorherigen Snapshot. Die Datei wird trotzdem als fehlgeschlagen
gemeldet (Exit-Code 1), aber durch das anschließende Aufräumen geht ihre letzte gute Kopie nicht
verloren. Kann eine unveränderte Datei nicht verlinkt werden, wird sie stattdessen neu kopiert.

Ist das Manifest eines Snapshots beschädigt oder fehlt es, zeigt `list` den Snapshot als
„manifest unreadable“, `verify` meldet ihn als fehlerhaft, und `backup` kopiert alle Dateien
neu, statt ihn als Basis zu verwenden.

### Konfiguration

`linkbackup.toml` (Vorlage: [`linkbackup.example.toml`](linkbackup.example.toml)):

```toml
target = "E:/Backups"          # Wohin gesichert wird
keep = 10                      # Anzahl Snapshots, die behalten werden (1–1000)
allow_full_copy = false        # true = ohne Hardlinks vollständige Kopien anlegen (z. B. FAT32/exFAT)

[[sources]]
name = "ausbildung"            # eindeutig, wird Ordnername im Snapshot
path = "C:/Users/<name>/Documents/Ausbildung"
exclude = ["*.tmp", "~$*", "node_modules", ".git"]
```

- `target`: Zielordner für die Snapshots.
- Relative Pfade in `target` und `path` gelten relativ zum Ordner der Konfigurationsdatei, nicht
  zum aktuellen Arbeitsordner.
- `keep`: Anzahl der Snapshots, die behalten werden (1 bis 1000, Standard 10). Die Obergrenze
  kommt von NTFS, das höchstens 1023 Hardlinks pro Datei erlaubt.
- `allow_full_copy`: Standard `false`. Unterstützt das Ziel keine Hardlinks, bricht das Tool
  dann mit einer Erklärung ab. Mit `true` erstellt es stattdessen vollständige Kopien und warnt.
  Das kann den Datenträger schnell füllen.
- `[[sources]]`: Eine oder mehrere Quellen. `name` muss eindeutig sein (ohne Unterscheidung von
  Groß- und Kleinschreibung) und wird der Ordnername im Snapshot, `path` ist der Quellordner. `exclude` ist eine Liste von Mustern
  (`fnmatch`), die auf Datei- und Ordnernamen angewendet werden.

Beim Start wird alles geprüft: Pfade existieren, Namen sind eindeutig, `keep` liegt im erlaubten
Bereich, und das Ziel liegt nicht innerhalb einer Quelle. Bei Fehlern gibt das Tool eine
Meldung aus und endet mit Exit-Code 2.

### Wichtig: NTFS statt FAT32/exFAT

Hardlinks funktionieren nur auf Dateisystemen, die sie unterstützen: **NTFS** unter Windows,
ext4 und ähnliche unter Linux. **FAT32 und exFAT unterstützen keine Hardlinks.** Die meisten
USB-Sticks sind ab Werk mit FAT32 oder exFAT formatiert. Auf einem solchen Stick bricht
`linkbackup` mit einer Erklärung ab (oder erstellt mit `allow_full_copy = true` bei jedem Lauf
volle Kopien).

Stick als NTFS formatieren (Windows):

> **WARNUNG: Das Formatieren löscht ALLE Daten auf dem Stick unwiderruflich.**
> Sichere vorher alles, was du behalten willst, und prüfe den Laufwerksbuchstaben genau.

1. Stick anschließen und im Explorer unter „Dieser PC“ den Laufwerksbuchstaben notieren.
2. Rechtsklick auf den Stick, „Formatieren…“.
3. Bei „Dateisystem“ **NTFS** wählen, „Schnellformatierung“ aktiviert lassen.
4. Mit „Starten“ bestätigen.

Alternativ in einer Eingabeaufforderung (ersetze `E:` durch den richtigen Buchstaben, auch das
löscht alle Daten):

```
format E: /FS:NTFS /Q
```

Hinweis: Vor dem Abziehen den Stick über „Hardware sicher entfernen“ auswerfen.

### Automatisch ausführen mit der Windows-Aufgabenplanung

`linkbackup` hat keinen eingebauten Zeitplaner. Unter Windows übernimmt das die
Aufgabenplanung. Der Befehl `linkbackup` muss dafür im `PATH` liegen, sonst den vollen Pfad
zur `linkbackup.exe` verwenden. Die Konfigurationsdatei mit absolutem Pfad angeben.

Per Eingabeaufforderung, täglich um 18:00 Uhr:

```
schtasks /Create /TN "linkbackup" /SC DAILY /ST 18:00 /TR "linkbackup --config C:\Users\<name>\linkbackup.toml backup"
```

Prüfen, sofort starten, löschen:

```
schtasks /Query /TN "linkbackup"
schtasks /Run /TN "linkbackup"
schtasks /Delete /TN "linkbackup"
```

Oder über die Oberfläche: „Aufgabenplanung“ öffnen, „Einfache Aufgabe erstellen…“, Name und
Zeitplan wählen, als Aktion „Programm starten“, bei „Programm/Skript“ `linkbackup` und bei
„Argumente hinzufügen“ `--config C:\Users\<name>\linkbackup.toml backup` eintragen.

Ist der Stick zur geplanten Zeit nicht angeschlossen, meldet `linkbackup` einen Fehler und
endet mit einem Exit-Code ungleich 0. Das Ergebnis ist in der Aufgabenplanung unter „Letztes
Ausführungsergebnis“ sichtbar.

### Exit-Codes

| Code | Bedeutung |
|---|---|
| 0 | Alles in Ordnung |
| 1 | Fehler, zum Beispiel Ziel ohne Hardlink-Unterstützung, laufende Sperre, unbekannter Snapshot beim Wiederherstellen, oder einzelne Dateien konnten nicht gesichert werden bzw. `verify` fand fehlende oder beschädigte Dateien |
| 2 | Konfigurationsfehler |

### Bekannte Grenzen

- Änderungen werden über **Größe und Änderungszeit** erkannt (wie bei rsync), nicht über den
  Dateiinhalt. Eine Datei, die sich bei gleicher Größe und gleicher Änderungszeit ändert, wird
  nicht neu gesichert.
- Verlinkt wird nur „gleiche Datei, gleicher Pfad wie im letzten Snapshot“. Es gibt keine
  Deduplizierung über verschiedene Dateien hinweg.
- Symbolische Links werden übersprungen (mit Warnung).
- Sehr lange Windows-Pfade (mehr als 260 Zeichen) funktionieren nur, wenn die Windows-Einstellung
  „Long Paths“ aktiviert ist.
- Keine Verschlüsselung, Kompression, grafische Oberfläche oder Cloud-Ziele.
- Ein Snapshot ist keine Sicherung gegen Defekt des Datenträgers: Fällt der Stick aus, sind alle
  Snapshots weg, denn verlinkte Dateien existieren nur einmal. Wichtige Daten zusätzlich auf
  einem zweiten Datenträger sichern.

### Entwicklung und Tests

```
pip install -e ".[dev]"
pytest -v
```

Die Tests arbeiten nur in temporären Ordnern. Die CI (GitHub Actions) führt sie unter Ubuntu und
Windows mit Python 3.11, 3.12 und 3.13 aus.

Module unter `src/linkbackup/`: `cli.py` (Argumente, Ausgabe, Exit-Codes), `config.py`
(TOML laden und prüfen), `snapshot.py` (Backup-Ablauf, Hardlink-Test), `store.py` (Namen,
Manifest, Sperre, Kopieren), `prune.py`, `restore.py`, `verify.py`.

### Lizenz

MIT, siehe [LICENSE](LICENSE).
