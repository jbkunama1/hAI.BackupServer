# Restore-Anleitung

Übernommen aus dem früheren Repository hAI.FullBackupScript und an das Zielformat des BackupServers angepasst.

## Aufbau eines Backups

Jeder Host schreibt nach `/mnt/highfishNAS25/Sicherung/<name>_<ip>/current/`. Das ist die Samba-Freigabe `highfishNAS25` auf ssh26, die dort auf `/mnt/USBHDD_SERVERBACKUP` liegt. Mit aktivierter Versionierung heißt der Ordner nicht `current`, sondern nach dem Zeitstempel des Laufs.

Ordner werden als `tar.gz` gesichert, je Ordner ein Archiv. So bleiben Symlinks, Rechte und Eigentümer erhalten, auch auf einer Samba-Freigabe. Neben `current/` liegt `logs/` mit dem Protokoll der letzten 30 Läufe. `previous/` gibt es nur, wenn der letzte Lauf Fehler hatte: Das ist der Stand davor.

| Inhalt | Bedeutung |
|---|---|
| `paths_map.txt` | Zuordnung Archiv ← Originalpfad, zuerst lesen |
| `<container>_data.tar.gz`, `<container>_data_2.tar.gz` … | Datenordner eines Containers |
| `<container>_image.tar.gz` | Image-Export, nur bei lokal gebauten Images |
| `<container>_image.txt` | Image-Name, z. B. `ghcr.io/jbkunama1/hai.epg:latest`, zum erneuten Pullen |
| `<container>_dump_*.sql.gz` | `pg_dumpall` eines Postgres-Containers |
| `files/<pfad>.tar.gz` | Pfade ohne Docker, z. B. `files/etc.tar.gz`, `files/opt/fhem.tar.gz` |
| `db_mariadb.sql.gz`, `db_postgres.sql.gz` | Dumps lokaler Datenbanken |
| `system/` | Paketliste, aktivierte Dienste, Platten, `docker ps` |
| `my_crontab_<ID>.backup` | Crontab von root |

## 1. Container wiederherstellen

```bash
B=/mnt/highfishNAS25/Sicherung/<name>_<ip>/current
cat "$B/paths_map.txt"

# Image aus der Registry (Normalfall) ...
docker pull "$(cat "$B/<container>_image.txt")"
# ... oder aus dem Export (lokal gebaute Images)
gunzip -c "$B/<container>_image.tar.gz" | docker load

# Daten zurückspielen: Container vorher stoppen
docker stop <container>
tar -xzpf "$B/<container>_data.tar.gz" -C <originalpfad>/
docker start <container>
```

Am einfachsten startest du den Stack danach wieder über Portainer (Git-Stack, Pull and redeploy).

## 2. Pfade ohne Docker wiederherstellen

```bash
# Erst ansehen, dann zurückspielen. /etc nie blind komplett überschreiben, sondern gezielt einzelne Ordner.
tar -tzvf "$B/files/opt/fhem.tar.gz" | less
tar -xzpf "$B/files/opt/fhem.tar.gz" -C /opt/fhem/
tar -xzpf "$B/files/etc.tar.gz" -C /etc/ ./samba        # nur /etc/samba
```

Ausgeschlossene Inhalte wie `listsCache/`, die FTL-Datenbank von Pi-hole oder FHEM-Logs älter als 90 Tage sind bewusst nicht im Backup. Pi-hole lädt die Listen mit `pihole -g` neu.

## 3. Datenbanken

```bash
# Postgres-Container
gunzip -c "$B/<db>_dump_<zeit>.sql.gz" | docker exec -i <db> psql -U postgres
# Lokales MariaDB
gunzip -c "$B/db_mariadb.sql.gz" | mariadb
# Lokales PostgreSQL
gunzip -c "$B/db_postgres.sql.gz" | runuser -u postgres -- psql
```

## 4. System neu aufsetzen

```bash
# Paketauswahl übernehmen (Debian/DietPi)
apt-mark manual $(cat "$B/system/packages-manual.txt")    # oder: dpkg --set-selections < packages.txt && apt-get dselect-upgrade
crontab "$B/my_crontab_<ID>.backup"
```

Danach `fstab` aus `files/etc.tar.gz` übernehmen (`tar -xzf "$B/files/etc.tar.gz" -O ./fstab`). Dabei vor allem die NAS-Zeile für `/mnt/highfishNAS25` einrichten und anschließend mit `enroll.sh` den Host erneut registrieren. Wegen der `machine-id` kann der Host dabei eine neue ID erhalten.

## 5. Restore-Test

Mindestens einmal pro Quartal auf einem Testgerät einen echten Restore durchspielen. Ein „OK“ im Dashboard heißt nur, dass alle konfigurierten Schritte fehlerfrei liefen. Ob die Daten wirklich zurückkommen, zeigt erst ein Restore-Test.
