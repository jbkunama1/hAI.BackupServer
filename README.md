# 🗄️ hAI.BackupServer

[![Buy me a coffee](https://img.shields.io/badge/Buy%20Me%20A%20Coffee-ffdd00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black)](https://www.buymeacoffee.com/highfish)

[![GHCR Build](https://github.com/jbkunama1/hAI.BackupServer/actions/workflows/ghcr.yml/badge.svg)](https://github.com/jbkunama1/hAI.BackupServer/actions/workflows/ghcr.yml)
[![Docker](https://img.shields.io/badge/Docker-GHCR-2496ED?style=flat-square&logo=docker&logoColor=white)](docker-compose.yml)
[![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)](app/main.py)
[![Telegram](https://img.shields.io/badge/Bot-Telegram-26A5E4?style=flat-square&logo=telegram&logoColor=white)](docs/TELEGRAM.md)
[![MCP](https://img.shields.io/badge/MCP-SSE-8b5cf6?style=flat-square)](mcp_server/README.md)
[![License](https://img.shields.io/badge/License-MIT-facc15?style=flat-square)](LICENSE)
[![Stars](https://img.shields.io/github/stars/jbkunama1/hAI.BackupServer?style=flat-square&logo=github)](https://github.com/jbkunama1/hAI.BackupServer/stargazers)
[![Issues](https://img.shields.io/github/issues/jbkunama1/hAI.BackupServer?style=flat-square)](https://github.com/jbkunama1/hAI.BackupServer/issues)

> Zentrales Backup-Control-Center für Docker- und Linux-Hosts: Web-Adminmenü, automatisch generierte Backup-Scripte, universelles Enroll-Script, Monitoring mit Historie, Telegram-Admin-Bot, REST-API und MCP.

`self-hosted` · `docker` · `backup` · `fastapi` · `bash` · `tar` · `monitoring` · `telegram-bot` · `mcp` · `portainer` · `ghcr`

---

## ✨ Features

| Bereich | Funktion |
|---|---|
| 🖥️ Adminmenü | Dashboard, Monitoring-Historie, Host-Verwaltung, Einrichtungs-Anleitung, Einstellungen, Audit-Log |
| 🚀 Enrollment | `enroll.sh`: erkennt Container und Datenpfade, registriert den Host, richtet Script + Cron ein |
| 🧩 Bootstrap | Host manuell anlegen und individuelles Installationsscript laden – parallel zu Enroll nutzbar |
| 📦 Backup | Container-Daten, Images nur bei lokal gebauten Images, PostgreSQL-Dumps, Crontab |
| 🐧 Linux-Hosts | Pfade ohne Docker (`/etc`, `/opt/*`, `/home/*`, `/root`), lokale MariaDB/PostgreSQL-Dumps, Paketliste und Systeminfo |
| 🔎 Scan | `enroll.sh --scan` untersucht den Host und schlägt vor, was gesichert werden sollte; Auswahl per Häkchen im Adminmenü |
| 🔁 Nachscan | Jeder Lauf meldet Container und neue Ordner; neue Container werden automatisch mitgesichert (abschaltbar), neue Pfade und verschwundene Container per Telegram gemeldet |
| 🧹 Aufräumen | Alte NAS-Ordner in `name_ip/alt_…` übernehmen, `previous/` und alten Altbestand löschen, alte Backup-Scripte/Cronjobs auf Clients sichern und entfernen – alles nur nach Bestätigung (Web, Telegram, highfish-menu) |
| ✂️ Regeln | `!muster` ausschließen, `~log/:90` nur die letzten 90 Tage, `#ordner/:2` nur die 2 neuesten Dateien |
| 🛡️ Schutz | Abbruch ohne NAS-Mount, Lock gegen Überlappung, Warnung statt falschem „OK“ |
| 📊 Monitoring | Läufe mit Historie, Zustände (OK, Warnung, Fehler, überfällig, unklar, pausiert) |
| 🤖 Telegram | Fehler sofort, Erfolge als Tagesdigest, Adminmenü mit Bestätigungen |
| 🔌 MCP / API | Sieben MCP-Tools und REST-API für Agenten |
| 📂 Filebrowser | Backup-Ziel im Browser durchsuchen |

Das frühere Repository hAI.FullBackupScript ist hier aufgegangen: Das Client-Script ist [`app/templates/full_backup_template.sh.j2`](app/templates/full_backup_template.sh.j2), die Restore-Anleitung liegt unter [`docs/RESTORE.md`](docs/RESTORE.md). Die Sicherung läuft **auf dem jeweiligen Host**, der Orchestrator verwaltet Profile, erzeugt daraus je Gerät ein eigenes Script und sammelt die Reports.

## 🌐 Architektur

```mermaid
flowchart LR
    Admin["🧑‍💻 Browser / Admin"] --> API["🗄️ Orchestrator · 8080"]
    TG["📱 Telegram"] <--> Bot["🤖 Bot (optional)"]
    Bot --> API
    Agent["🧠 KI / MCP-Gateway"] --> MCP["🔌 MCP SSE · 8090"]
    MCP --> API
    API --> Data["⚙️ hosts.yml + SQLite"]
    Host["🖥️ Docker-/Linux-Host"] -->|enroll.sh / bootstrap| API
    Host -->|Läufe melden · Host-Token| API
    Host -->|Backup-Daten| NAS["💾 NAS / Backup-Ziel"]
    FB["📂 Filebrowser · 4455"] --> NAS
    classDef control fill:#0f766e,stroke:#5eead4,color:#fff
    classDef client fill:#1d4ed8,stroke:#93c5fd,color:#fff
    classDef storage fill:#7c3aed,stroke:#c4b5fd,color:#fff
    class API,MCP,Bot control
    class Admin,Agent,Host,FB,TG client
    class Data,NAS storage
```

Drei getrennte Berechtigungen: **Admin** (Basic Auth), **Host** (eigenes Token, nur eigenes Script und eigene Reports) und **Enrollment** (Token, nur Registrierung). Clients erhalten nie das Admin-Passwort.

## 🚀 Quickstart (GHCR)

```bash
git clone https://github.com/jbkunama1/hAI.BackupServer.git
cd hAI.BackupServer
cp .env.example .env        # mindestens BASIC_AUTH_PASSWORD setzen
cp app/config/hosts.yml.example app/config/hosts.yml   # optional, wird sonst automatisch angelegt

docker network inspect highfishNetwork >/dev/null 2>&1 || docker network create highfishNetwork
docker compose --env-file .env pull
docker compose --env-file .env up -d
```

| Dienst | Adresse (Beispiel) |
|---|---|
| Web-UI / Adminmenü | `http://192.168.178.26:8080` |
| API-Dokumentation | `http://192.168.178.26:8080/docs` |
| MCP (SSE) | `http://192.168.178.26:8090/sse` |
| Filebrowser | `http://192.168.178.26:4455` |

Images: `ghcr.io/jbkunama1/hai.backupserver-{orchestrator,mcp,telegram}:latest` (AMD64 + ARM64). Der [Publish-Workflow](.github/workflows/ghcr.yml) veröffentlicht nur, wenn alle Tests bestehen. Private GHCR-Pakete brauchen Registry-Zugang; für anonymes Pullen muss das Paket public sein.

## 🐳 Portainer

1. `highfishNetwork` auf dem Docker-Host sicherstellen.
2. Stacks → Add stack → Repository: `https://github.com/jbkunama1/hAI.BackupServer`, `refs/heads/main`, `docker-compose.yml`.
3. Umgebungsvariablen aus [`.env.example`](.env.example) eintragen (Pflicht: `BASIC_AUTH_PASSWORD`).
4. Deploy; bei Updates **Pull and redeploy** mit Image-Aktualisierung.

`hosts.yml` und `backupserver.db` liegen auf dem Host unter `CONFIG_HOST_DIR` (Standard `/opt/hai-backupserver/config`). Früher war es `./app/config` im Commit-Ordner von Portainer, der bei jedem neuen Commit neu angelegt wird. Vor dem ersten Redeploy mit dieser Version deshalb einmalig umziehen:

```bash
mkdir -p /opt/hai-backupserver/config
cp -a /data/compose/<stack-id>/<commit>/app/config/. /opt/hai-backupserver/config/   # Pfad: docker inspect backup-orchestrator
```

Die Templates stammen aus dem Image; es gibt keinen Template-Bind-Mount.

## 🖥️ Hosts anbinden

**Voraussetzung auf jedem Client:** tar, gzip, curl, findmnt (Docker nur, wenn Container gesichert werden) und die Freigabe **bereits gemountet** – kein Script richtet einen Mount ein. Standard für alle Geräte ist die Samba-Freigabe `highfishNAS25` auf ssh26 (liegt dort auf der USB-Platte `/mnt/USBHDD_SERVERBACKUP`):

```fstab
//192.168.178.26/highfishNAS25 /mnt/highfishNAS25 cifs credentials=/root/.smb-highfishNAS25,iocharset=utf8,vers=3.1.1,nofail,noauto,x-systemd.automount 0 0
```

Die Datei `/root/.smb-highfishNAS25` (`chmod 600`) enthält `username=` und `password=` – nie ins Repository. Prüfen: `ls /mnt/highfishNAS25/Sicherung && findmnt -T /mnt/highfishNAS25/Sicherung` muss die Freigabe zeigen, nicht `/`. Jeder Host schreibt nach `Sicherung/<name>_<ip>`, z. B. `highfishFHEM15_15`.

**A) Enroll (empfohlen)** – `ENROLL_TOKEN` am Server setzen, dann auf dem Host:

```bash
curl -fsS http://192.168.178.26:8080/enroll.sh -o enroll.sh && less enroll.sh
sudo ./enroll.sh --dry-run     # zeigt nur, was erkannt wird
sudo ./enroll.sh               # fragt Token und Container ab
```

**B) Manuell** – Host im Adminmenü anlegen, dann auf dem Host:

```bash
curl -fsS -u admin http://192.168.178.26:8080/bootstrap/HOST_ID -o bootstrap.sh
less bootstrap.sh && sudo bash bootstrap.sh --run-now
```

Beide legen `/etc/cron.d/hai-backup-<ID>` an (idempotent) und nutzen ein Host-Token. Details: [Enrollment](docs/ENROLLMENT.md) · [Rollout](docs/ROLLOUT.md).

### Profil je Gerät

Im Adminmenü unter **Bearbeiten** pflegst du pro Gerät Zielordner, eigene Uhrzeit, Container, Zusatzpfade und lokale Datenbanken. Eine Zeile pro Eintrag:

```text
Container:    highfish15_fhem;/opt/fhem;~log/:90
              pihole;/opt/pihole/etc;!listsCache/;!pihole-FTL.db
              hai-epg;/mnt/.../_data;-image
Zusatzpfade:  /etc;!pihole/listsCache/;!pihole/pihole-FTL.db
              /home/BACKUP/FHEMBackup;#./:2
              /root;!.cache/;!node_modules/
```

| Regel | Wirkung |
|---|---|
| `!muster` | nicht sichern; `ordner/` trifft den Ordner überall, `/x` nur oben im gesicherten Pfad |
| `~ordner/:90` | in diesem Unterordner nur Dateien der letzten 90 Tage |
| `#ordner/:2` | nur die 2 neuesten Dateien; `#./:2` gilt für den Pfad selbst |
| `-image` | Container-Image nicht exportieren (bei GHCR/Docker-Hub-Images, die sich neu laden lassen) |

`enroll.sh` setzt diese Regeln für Pi-hole (`listsCache/`, `pihole-FTL.db`) und FHEM (`log/` 90 Tage, FHEM-Backups nur die 2 neuesten) automatisch und exportiert Images nur, wenn sie lokal gebaut wurden.

## 📊 Monitoring

Jeder Lauf meldet Start und Ergebnis per HTTP (nicht über das NAS). Zustellprobleme werden lokal gespoolt und nachgereicht; Doppelmeldungen sind unschädlich.

| Zustand | Bedeutung |
|---|---|
| ✅ OK · ⚠️ Warnung · 🔴 Fehler | Ergebnis des letzten Laufs (fehlender Container = Warnung, nie „OK“) |
| ⏳ Läuft · ❓ Unklar | Aktiv bzw. gestartet, aber nie abgeschlossen |
| 🕑 Überfällig | Letzter Lauf älter als Intervall + Karenz |
| ❔ Keine Meldung | Neuer Host in der Einrichtungsfrist – nicht „nie gelaufen“ |
| ⏸️ Pausiert | Wartungsmodus |

Details und Grenzen: [Monitoring](docs/MONITORING.md).

## 🧹 Aufräumen

Seite **Aufräumen** im Web, Menüpunkt **🧹 Aufräumen** im Telegram-Bot und `highfish-backupserver` auf ssh28. Es wird nie ohne Bestätigung verschoben oder gelöscht; jede Aktion steht im Audit-Log.

| Vorschlag | Wann | Aktion |
|---|---|---|
| Alten Ordner übernehmen | z. B. `highfish_11`, sobald genau ein eingerichtetes Gerät auf `_11` endet | verschieben nach `<name_ip>/alt_highfish_11` |
| Zwischenstand löschen | `previous/` älter als 7 Tage | löschen |
| Altbestand löschen | `alt_*` 180 Tage nach der Übernahme | löschen |
| Alte Scripte auf Clients | Nachscan findet Backup-Cronjobs außerhalb von hAI.BackupServer | beim nächsten Lauf: Scripte, Crontab und Cron-Dateien als `alt_client_<zeit>.tar.gz` sichern, Cronjobs auskommentieren, Scripte löschen |

Dafür hängt der Orchestrator das Backup-Ziel (`BACKUP_ROOT`, Standard `/mnt/highfishNAS25/Sicherung`) unter `/backup` ein. Der Tagesdigest nennt offene Vorschläge.

## 🤖 Telegram-Bot (optional)

`TELEGRAM_BOT_TOKEN` (von @BotFather) und `TELEGRAM_ALLOWED_USER_IDS` setzen, `COMPOSE_PROFILES=telegram` aktivieren, dem Bot im Privatchat `/admin` senden. Default-Deny für Befehle und Buttons; mutierende Aktionen mit Bestätigung und Audit-Log. **Fehler sofort, Erfolge gebündelt als Tagesdigest** (08:00 Europe/Berlin) inklusive Hosts ohne Meldung. Token niemals in Chats oder Commits teilen. Siehe [Telegram](docs/TELEGRAM.md).

## 🔧 Konfiguration

| Variable | Default | Zweck |
|---|---|---|
| `BASIC_AUTH_USER` / `BASIC_AUTH_PASSWORD` | `admin` / **Pflicht** | Admin-Zugang (Web-UI, API) |
| `ORCHESTRATOR_HOST` | `192.168.178.26` | Adresse in generierten Scripten |
| `CRON_SCHEDULE` | `0 1 * * 0` | Start-Zeitplan (sonntags 01:00); jeder weitere Host ohne eigenen Plan bekommt 30 Minuten später sein Fenster |
| `ENROLL_TOKEN` | leer = aus | Token für `enroll.sh` |
| `CONFIG_HOST_DIR` | `/opt/hai-backupserver/config` | Host-Ordner für `hosts.yml` und Datenbank |
| `BACKUP_ROOT` | `/mnt/highfishNAS25/Sicherung` | Backup-Ziel, das der Filebrowser zeigt |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_ALLOWED_USER_IDS` | leer = Bot inaktiv | Bot-Zugang |
| `DIGEST_TIME` / `DIGEST_TZ` | `08:00` / `Europe/Berlin` | Tagesdigest |
| `DB_PATH`, `CONFIG_DIR`, `GENERATED_DIR` | unter `/app/config` bzw. `/app/generated` | Speicherorte |

Monitoring-Schwellen (Intervall, Karenz, Einrichtungsfrist, NAS-Dateisystemtypen) stellst du im Adminmenü unter **Einstellungen** ein.

## 🛡️ Sicherheit & Grenzen

- HTTP Basic Auth und Tokens laufen unverschlüsselt über HTTP: im LAN vertretbar, extern HTTPS/VPN vorschalten, Ports nicht ins Internet öffnen.
- `hosts.yml` enthält die Host-Tokens im Klartext – nur für Administratoren lesbar halten und mit sichern.
- Backup-Scripte auf den Clients enthalten ein Host-Token (Modus 700, nur root).
- Alle Eingaben werden validiert, Script-Werte per `shlex.quote` gequotet, Formulare sind CSRF-geschützt.
- „OK“ heißt: Alle konfigurierten Schritte liefen fehlerfrei. Es beweist nicht, dass die Konfiguration vollständig ist oder dass ein Restore funktioniert – **Restore-Tests bleiben Pflicht**.
- Dateikopien laufender Anwendungen sind nicht automatisch konsistent; für Datenbanken `db_containers` nutzen.
- Kein „Backup jetzt starten“ aus Web oder Bot: Das würde Fernausführung auf Clients erfordern.

## 🧪 Tests

```bash
pip install -r requirements.txt -r telegram_bot/requirements.txt pytest httpx
python -m pytest -q
```

Geprüft werden Validierung, SQLite-Speicher (parallele Schreibzugriffe, Migration), Zustandslogik, Enrollment, die generierten Bash-Scripte mit gemocktem Docker/NAS/curl und echtem tar, der Bot und die Templates. Die HTTP-API-Tests laufen in der CI. Ein End-to-End-Test auf deinen echten Hosts ersetzt das nicht.

## 🗺️ Roadmap

| Status | Baustein |
|---|---|
| ✅ | Adminmenü, Enroll + Bootstrap, SQLite-Monitoring, Telegram-Bot, MCP, GHCR mit Test-Gate |
| 🟡 offen | Fernauslösung eines Backups (bräuchte einen sicheren Client-Agenten) |
| 🟡 offen | Mehrere Datenpfade je Container bequemer im Formular, Restore-Assistent |
| 🟡 offen | Eigene MCP-Tools für Reports und Pause |

## 📚 Dokumentation

[Architektur](docs/ARCHITECTURE.md) · [Rollout](docs/ROLLOUT.md) · [Enrollment](docs/ENROLLMENT.md) · [Monitoring](docs/MONITORING.md) · [Telegram](docs/TELEGRAM.md) · [MCP-Integration](docs/mcp_integration.md) · [Restore-Anleitung](docs/RESTORE.md)

## 📄 Lizenz

MIT – siehe [LICENSE](LICENSE). Keine Gewährleistung für Datensicherheit. Ein Backup ist erst durch einen erfolgreichen Restore-Test praktisch überprüft.

## Termux-Geräte (Android)

Termux-Hosts haben kein root und können die Freigabe nicht einhängen. `enroll.sh` erkennt Termux automatisch über `$PREFIX`.

- Das Skript liegt unter `$PREFIX/opt/hai-backup`. Der Zeitplan steht in der Benutzer-Crontab, `crond` wird per `sv-enable crond` aktiviert.
- Gesichert werden `$HOME` (ohne `llm_models/`, `llama.cpp/`, `go/`, `.cargo/`, `.cache/`, `.npm/`, `storage/`, Logs), `$PREFIX/etc` und `$PREFIX/var/service`. Dazu kommen Paket- und Dienstlisten.
- Das Skript packt die Sicherung lokal und lädt sie per `POST /api/hosts/{id}/upload` hoch (Host-Token, Kopf `X-Run-Status`). Der Server legt sie unter `<name>_<ip>/current` ab und behält `previous`, bis ein Lauf erfolgreich war.
- Die Größengrenze stellt die Umgebungsvariable `UPLOAD_MAX_MB` ein (Standard 4096).

## Zeitplan (wöchentlich, gestaffelt)

Standard ist eine Sicherung pro Woche, sonntags ab 01:00. Damit nicht alle Geräte gleichzeitig sichern, vergibt der Server jedem Host ohne eigenen Zeitplan ein Fenster in Anmelde-Reihenfolge, jeweils 30 Minuten versetzt (01:00, 01:30, 02:00 …). Ein eigener Zeitplan im Host-Formular hat Vorrang.

Das Backup-Skript gleicht bei jedem Lauf seine Cron-Zeile mit dem Server ab (`/etc/cron.d/hai-backup-<id>` bzw. Crontab unter Termux) und ersetzt nur die fünf Zeitfelder. Neue Zeitpläne kommen so ohne erneutes Enroll auf die Geräte.

Bei wöchentlichem Plan das erwartete Intervall in den Einstellungen auf 192 Stunden setzen.
