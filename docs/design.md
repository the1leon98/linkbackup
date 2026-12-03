# Design: `linkbackup` – versionierte Ordner-Backups mit Hardlinks

Stand: 2026-12-03 · Version 1.0.0

## 1. Zweck und Warum

Ein fertiges, allgemein nutzbares Kommandozeilen-Tool, das **wenige wichtige Ordner, die sich oft ändern**, versioniert sichert.
Es ist in erster Linie ein **Portfolio-Projekt**: Es soll zeigen, dass der Autor Dateisysteme versteht, sauber arbeitet (Tests, CI, Doku) und ein Tool wirklich fertigstellt.
Ein konkreter Eigenbedarf besteht im Moment nicht. Deshalb muss das Tool über eine Konfigurationsdatei für beliebige Ordner und Ziele einsetzbar sein.

## 2. Ziele, Nicht-Ziele, Anti-Ziele

**Ziele**
- Mehrere Quellordner in einem Lauf sichern.
- Jeder Lauf erzeugt einen **Snapshot**, also eine vollständige Momentaufnahme. Unveränderte Dateien werden per **Hardlink** auf den vorherigen Snapshot verlinkt und belegen keinen zusätzlichen Platz (Prinzip wie Apple Time Machine bzw. `rsync --link-dest`).
- Alte Snapshots automatisch aufräumen (behalte die letzten *N*).
- Snapshots auflisten, prüfen (Prüfsummen) und wiederherstellen.
- Läuft unter **Windows** (Hauptziel) und Linux.

**Nicht-Ziele (bewusst weggelassen)**
- Grafische Oberfläche, Verschlüsselung, Kompression, Cloud-Ziele.
- Eingebauter Zeitplaner. Die README erklärt stattdessen die Windows-Aufgabenplanung.
- Deduplizierung über verschiedene Dateien hinweg. Verlinkt wird nur „gleiche Datei, gleicher Pfad wie im letzten Snapshot“.

**Anti-Ziele (wäre ein Misserfolg, auch wenn es „funktioniert“)**
- Das Tool verändert oder löscht etwas in den **Quellordnern**.
- Ein abgebrochener Lauf gilt später als gültiger Snapshot.
- Fehler gehen still unter, oder der Stick läuft unbemerkt voll.
- Wiederherstellen überschreibt vorhandene Dateien ohne ausdrückliche Erlaubnis.

## 3. Rahmenbedingungen

- **Python ≥ 3.11**, damit `tomllib` für die Konfigurationsdatei eingebaut ist. Zur Laufzeit gibt es **keine externen Abhängigkeiten**. Für die Entwicklung kommt nur `pytest` dazu.
- **Hardlinks funktionieren nur auf NTFS** (Windows) bzw. ext4 & Co. (Linux), **nicht auf FAT32/exFAT**. Die meisten USB-Sticks sind FAT32 oder exFAT formatiert.
- NTFS erlaubt höchstens **1023 Hardlinks pro Datei**. Deshalb gilt `keep ≤ 1000`.
- Unter Windows braucht `os.link` auf NTFS **keine Administratorrechte**.

## 4. Betrachtete Ansätze

| Ansatz | Vorteil | Nachteil |
|---|---|---|
| A: komplette Ordnerkopie pro Version | sehr einfach | hoher Platzbedarf |
| B: ZIP-Archiv pro Version | läuft überall, komprimiert | Wiederherstellen nur über Entpacken |
| **C: Snapshots mit Hardlinks** ✅ | sehr platzsparend, jede Version ist direkt durchsuchbar, technisch anspruchsvoll (gut fürs Portfolio) | braucht NTFS/ext4, ist komplexer |

**Gewählt: C.** Wie wir mit Zielen ohne Hardlink-Unterstützung umgehen, steht in 5.4.

## 5. Design

### 5.1 Bedienung (CLI)

```
linkbackup backup  [--config DATEI] [--dry-run]
linkbackup list    [--config DATEI]
linkbackup restore SNAPSHOT --to ZIELORDNER [--source NAME] [--force]
linkbackup verify  [SNAPSHOT | --all]
linkbackup prune   [--dry-run]
```

- Standard-Konfigurationsdatei ist `linkbackup.toml` im aktuellen Ordner, mit `--config` überschreibbar.
- `backup` ruft am Ende automatisch `prune` auf.
- **Exit-Codes:** `0` = OK · `1` = Fehler bzw. einzelne Dateien nicht gesichert · `2` = Konfigurationsfehler.

### 5.2 Konfiguration (`linkbackup.toml`)

```toml
target = "E:/Backups"          # Wohin gesichert wird
keep = 10                      # Anzahl Snapshots, die behalten werden (1–1000)
allow_full_copy = false        # siehe 5.4

[[sources]]
name = "ausbildung"            # eindeutig, wird Ordnername im Snapshot
path = "C:/Users/<name>/Documents/Ausbildung"
exclude = ["*.tmp", "~$*", "node_modules", ".git"]
```

Beim Start wird alles geprüft: Pfade existieren, Namen sind eindeutig, `keep` liegt im erlaubten Bereich, und das Ziel liegt **nicht innerhalb** einer Quelle. Bei Fehlern gibt das Tool eine verständliche Meldung aus und endet mit Exit-Code 2.

### 5.3 Aufbau auf dem Ziel

```
E:/Backups/
├── 2026-12-01_18-00-00/
│   ├── ausbildung/ …
│   ├── projekte/ …
│   └── manifest.json
├── 2026-12-03_18-00-00/
│   └── …
├── 2026-12-03_19-00-00.incomplete/   ← laufender oder abgebrochener Lauf
├── linkbackup.lock
└── linkbackup.log
```

`manifest.json` enthält pro Datei: relativer Pfad, Größe, Änderungszeit (`mtime`), SHA-256.

### 5.4 Ablauf von `backup`

1. Konfiguration laden und prüfen. Lock-Datei anlegen, damit nie zwei Läufe gleichzeitig arbeiten. Existiert sie schon, bricht das Tool mit einer Meldung ab.
2. **Hardlink-Test:** Im Ziel eine Testdatei anlegen und verlinken.
   - Klappt das nicht und `allow_full_copy = false`: Abbruch mit einer Erklärung („Ziel ist vermutlich FAT32/exFAT. Formatiere es als NTFS oder setze `allow_full_copy = true`.“).
   - Mit `allow_full_copy = true`: Das Tool gibt eine Warnung aus und erstellt vollständige Kopien.
3. Alte `*.incomplete`-Ordner löschen. Den **neuesten vollständigen** Snapshot als Basis wählen.
4. Neuen Ordner `<Zeitstempel>.incomplete` anlegen und jede Quelle durchlaufen:
   - Ausschlussmuster anwenden (`fnmatch` auf Datei- und Ordnernamen).
   - Symbolische Links überspringen, mit Warnung.
   - Datei mit **gleichem Pfad, gleicher Größe und gleicher `mtime`** im Basis-Snapshot vorhanden? Dann → `os.link`, und die Prüfsumme wird aus dem alten Manifest übernommen.
   - Sonst → kopieren (`shutil.copy2`, erhält Zeitstempel) und dabei die SHA-256 berechnen.
   - Datei nicht lesbar, z. B. weil sie in Word geöffnet ist? Dann Warnung, weitermachen und im Log sowie am Ende melden.
5. Manifest schreiben, Dateien im Snapshot **schreibgeschützt** setzen (Schutz vor versehentlichem Ändern, das alle verlinkten Versionen beträfe). Dann den Ordner in den endgültigen Namen **umbenennen**. Erst dieser letzte Schritt macht den Snapshot gültig.
6. `prune` ausführen, Lock entfernen, Zusammenfassung ausgeben: neue/geänderte/verlinkte Dateien, belegter Platz, Dauer.

`--dry-run` zeigt nur an, was passieren würde, und schreibt nichts.

### 5.5 Weitere Befehle

- **`list`**: Snapshots mit Datum, Dateianzahl und Größe der neu hinzugekommenen Daten.
- **`restore`**: Kopiert einen Snapshot (oder eine einzelne Quelle daraus) in den Zielordner. Ohne `--force` bricht er ab, wenn dort schon Dateien liegen würden. Wiederhergestellte Dateien sind **nicht** schreibgeschützt.
- **`verify`**: Berechnet die SHA-256 neu und vergleicht sie mit dem Manifest. Meldet fehlende oder beschädigte Dateien (Exit-Code 1).
- **`prune`**: Löscht die ältesten vollständigen Snapshots über `keep` hinaus. Dabei wird vorher der Schreibschutz entfernt, sonst verweigert Windows das Löschen.

### 5.6 Projektstruktur

```
linkbackup/
├── src/linkbackup/
│   ├── __main__.py      # erlaubt `python -m linkbackup`
│   ├── cli.py           # Argumente (argparse), Ausgabe, Exit-Codes
│   ├── config.py        # TOML laden und prüfen
│   ├── snapshot.py      # backup-Logik, Hardlink-Test, Manifest
│   ├── restore.py
│   ├── verify.py
│   └── prune.py
├── tests/               # pytest, arbeitet nur in temporären Ordnern
├── docs/
├── .github/workflows/ci.yml   # Tests auf Windows + Linux, Python 3.11–3.13
├── pyproject.toml       # installierbar mit `pip install .`
├── linkbackup.example.toml
├── README.md
└── LICENSE              # MIT
```

### 5.7 Tests (Auswahl, was abgedeckt sein muss)

- Unveränderte Datei → ist im neuen Snapshot ein Hardlink (gleiche Datei-ID, `st_nlink > 1`).
- Geänderte oder neue Datei → echte Kopie. Gelöschte Quelldatei → fehlt im neuen Snapshot, bleibt im alten erhalten.
- Abgebrochener Lauf (`.incomplete`) wird nie als Basis genutzt und beim nächsten Lauf entfernt.
- `prune` behält genau *N* Snapshots, auch wenn sie schreibgeschützt sind.
- `restore` stellt Inhalte bitgenau wieder her und verweigert das Überschreiben ohne `--force`.
- `verify` erkennt eine manipulierte Datei.
- Ungültige Konfigurationen führen zu Exit-Code 2 mit klarer Meldung.
- Ziel ohne Hardlink-Unterstützung wird simuliert: Abbruch bzw. Vollkopie je nach Einstellung.

## 6. Designentscheidungen

1. Ziele ohne Hardlinks: **Standard ist Abbruch** mit Erklärung, Vollkopie nur per Opt-in. Ein stilles Umschalten könnte den Stick unbemerkt füllen.
2. Änderungserkennung über **Größe + Änderungszeit** (schnell, wie bei rsync). Ein vollständiger Inhaltsvergleich ist eine mögliche spätere Erweiterung.
3. Ein Snapshot pro Lauf für **alle** Quellen gemeinsam.
4. Snapshots werden schreibgeschützt gesetzt.
5. Code, Kommentare und Commit-Nachrichten **auf Englisch**, die README ist **zweisprachig** (Englisch/Deutsch).

## 7. Ergänzungen nach dem Review (v1.0.0)

- **Nicht lesbare Datei:** Die Version aus dem vorherigen Snapshot wird weitergetragen, damit `prune` die letzte gute Kopie nicht löscht. Der Lauf endet trotzdem mit Exit-Code 1.
- **Defekter Hardlink** (z. B. Basisdatei von Hand gelöscht, NTFS-Grenze von 1023 Links): Warnung und Rückfall auf eine normale Kopie statt Abbruch.
- **Beschädigtes Manifest:** `list` und `verify` melden es, statt abzustürzen. Das nächste Backup kopiert dann alles neu.
- **Sicheres Löschen:** `prune` benennt einen Snapshot erst in `.incomplete` um und löscht ihn danach. Ein abgebrochenes Löschen hinterlässt so nie einen scheinbar gültigen Teil-Snapshot.
- **Wiederherstellen** arbeitet anhand des Manifests und verweigert Ziele innerhalb des Backup-Ordners.
- **Relative Pfade** in der Konfiguration beziehen sich auf den Ordner der Konfigurationsdatei.
- Abgebrochene Läufe werden in `linkbackup.log` protokolliert.
