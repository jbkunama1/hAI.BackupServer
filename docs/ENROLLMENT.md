# Enrollment

`enroll.sh` ist ein universelles Script ohne Zugangsdaten. Es erkennt Container, zeigt sie zur Bestätigung an,
registriert den Host und richtet Script und Cronjob ein.

## Ablauf

1. Serverseitig `ENROLL_TOKEN` setzen (lange Zufallszeichenfolge, `openssl rand -hex 24`); ohne Token ist Enrollment aus.
2. Auf dem Host: Script laden, ansehen, `--dry-run`, dann ausführen. Das Token wird abgefragt oder aus der Umgebungsvariable `ENROLL_TOKEN` gelesen – nicht als Argument übergeben.
3. Das Script erkennt alle Container (auch gestoppte) und deren Bind-/Volume-Verzeichnisse per `docker inspect`.
   Ausgeschlossen werden sensible Pfade (`/`, `/etc`, `/root`, `/proc`, `/sys`, `/dev`, Docker-Socket, Pfade mit „secret“) und Nicht-Verzeichnisse. PostgreSQL-Container werden zusätzlich für `pg_dumpall` vorgeschlagen.
4. Der Server legt den Host an (stabile ID aus Hostname, Identität über Hash der `machine-id`) und liefert ein **Host-Token**.
5. Das Script lädt das Backup-Script, prüft die Syntax (`bash -n`) und installiert `/opt/backup/full_backup_<ID>.sh` (Modus 700) sowie `/etc/cron.d/hai-backup-<ID>`.

## Host-Scan

Neben Docker untersucht `enroll.sh` den Host selbst und schlägt mit Größe und Empfehlung vor:

| Bereich | Vorschlag |
|---|---|
| `/etc` | immer; bei Pi-hole ohne `pihole/listsCache/` und `pihole/pihole-FTL.db` |
| `/root`, `/home/*` | ohne `.cache/`, `node_modules/`, `.npm/`, `__pycache__/`, Papierkorb |
| `/opt/*`, `/srv/*` | eigene Software und Daten (ohne `containerd`, `docker`) |
| `/usr/local/bin`, `/sbin`, `/etc` | nur wenn nicht leer |
| `/var/www`, `/var/spool/cron/crontabs`, `/var/lib/tailscale` | wenn vorhanden |
| Arbeitsordner eigener systemd-Dienste | aus `WorkingDirectory=` in `/etc/systemd/system/*.service` |
| MariaDB/MySQL, PostgreSQL ohne Docker | Dump statt Dateikopie |

Was schon über einen Container gesichert wird, taucht nicht doppelt auf. Pfade über 5 GB werden nicht automatisch empfohlen. Das komplette Ergebnis landet als **Inventar** auf der Host-Detailseite; dort lässt sich die Auswahl per Häkchen ändern. Ein erneutes Enroll aktualisiert nur das Inventar, nicht die Konfiguration (außer mit `--update-config`).

Images werden nur exportiert, wenn sie lokal gebaut wurden (kein Registry-Digest). Für GHCR- und Docker-Hub-Images genügt der Name in `<container>_image.txt`.

## Automatischer Nachscan

Jeder Backup-Lauf meldet vor dem Auto-Update an `POST /api/hosts/<ID>/inventory` (Host-Token), welche Container laufen und welche Ordner unter `/opt`, `/srv` und `/home` es gibt.

| Fund | Reaktion |
|---|---|
| Neuer Container | mit „Neue Container automatisch aufnehmen“ (Standard bei neuen Hosts) sofort im Profil inkl. Pi-hole/FHEM-Regeln und Postgres-Dump; Auto-Update bringt ihn ins Script, gesichert wird ab dem nächsten Lauf. Ohne Schalter nur Meldung |
| Beim Enroll abgewählter Container | bleibt draußen (der Server merkt sich alle schon gesehenen Container) |
| Neuer Ordner | Markierung „neu“ im Inventar + Telegram-Hinweis, aber **nie** automatisch gesichert |
| Container verschwunden | Telegram-Hinweis; im Lauf zusätzlich eine Warnung |

Jede Änderung wird nur einmal gemeldet. Abschalten pro Host: `HAI_RESCAN=false` in der Umgebung des Cronjobs.

## Optionen

`--help`, `--scan` (nur Bericht), `--dry-run` (Bericht + JSON), `--yes`, `--host-name NAME`, `--no-docker`, `--no-scan`, `--update-config`, `--run-now`

## Wiederholtes Ausführen

Derselbe Host bleibt derselbe Eintrag (gleiche ID, gleiches Token, kein doppelter Cronjob). Manuell angepasste Container-Konfiguration wird **nicht** überschrieben, außer mit `--update-config`.

## Nicht enthalten

- Kein NAS-Mount und keine NAS-Zugangsdaten – der Zielpfad muss bereits gemountet sein.
- Keine Fernsteuerung: Der Server führt keine Befehle auf Clients aus.

