#!/bin/bash
###############################################################################
# hAI.BackupServer - universelles Enroll-Script
# Untersucht diesen Host (Docker-Container, Konfiguration, eigene Software,
# Heimverzeichnisse, lokale Datenbanken), registriert ihn am Orchestrator und
# richtet das Backup-Script samt Cronjob ein. Enthaelt KEINE Zugangsdaten.
###############################################################################
set -euo pipefail

ORCH_URL=@@ORCH_URL@@
TARGET_DIR="${HAI_TARGET_DIR:-/opt/backup}"
CRON_DIR="${HAI_CRON_DIR:-/etc/cron.d}"
SCAN_ROOT="${HAI_SCAN_ROOT:-}"          # nur fuer Tests: Wurzel des untersuchten Dateisystems
BIG_KB=$((5 * 1024 * 1024))            # ab 5 GB nicht automatisch empfehlen

usage() {
  cat <<'EOF'
Verwendung: sudo ./enroll.sh [Optionen]

  --help, -h          Diese Hilfe
  --scan              Nur untersuchen und Bericht + Vorschlag anzeigen (sendet nichts)
  --dry-run           Wie --scan, zusaetzlich die JSON-Nutzlast ausgeben
  --yes, -y           Alle Rueckfragen mit den Empfehlungen beantworten
  --host-name NAME    Hostname statt "hostname -s" verwenden
  --no-docker         Docker-Container nicht untersuchen
  --no-scan           Nur Docker untersuchen (keine Pfade ausserhalb von Containern)
  --update-config     Bei erneutem Enroll die Konfiguration auf dem Server ueberschreiben
  --run-now           Nach der Installation sofort einen Backup-Lauf starten

Das Enroll-Token wird aus der Umgebungsvariable ENROLL_TOKEN gelesen oder
verdeckt abgefragt. Nicht als Argument uebergeben (Shell-History / ps).
Wiederholtes Ausfuehren ist sicher: derselbe Host bleibt derselbe Eintrag.
Das Script richtet KEINEN NAS-Mount ein - der Zielpfad muss bereits gemountet sein.
EOF
}

YES=false; DRY=false; SHOW_JSON=false; RUN_NOW=false; UPDATE_CFG=false; HOST_NAME_ARG=""
USE_DOCKER=true; USE_SCAN=true
while [ $# -gt 0 ]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --yes|-y) YES=true ;;
    --scan) DRY=true ;;
    --dry-run) DRY=true; SHOW_JSON=true ;;
    --run-now) RUN_NOW=true ;;
    --update-config) UPDATE_CFG=true ;;
    --no-docker) USE_DOCKER=false ;;
    --no-scan) USE_SCAN=false ;;
    --host-name) HOST_NAME_ARG="${2:-}"; shift ;;
    *) echo "Unbekannte Option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done
[ "$DRY" = "true" ] && YES=true

# Termux (Android, ohne root): keine Freigabe, keine /etc/cron.d - Sicherung per Upload zum Server
IS_TERMUX=false
case "${PREFIX:-}" in */com.termux/*) IS_TERMUX=true ;; esac
[ "${HAI_FORCE_TERMUX:-0}" = "1" ] && IS_TERMUX=true
if [ "$IS_TERMUX" = "true" ]; then
  TARGET_DIR="${HAI_TARGET_DIR:-${PREFIX:-/data/data/com.termux/files/usr}/opt/hai-backup}"
  USE_DOCKER=false
  TERMUX_HOME="$HOME"
  SCAN_ROOT=""   # Termux scannt immer das echte HOME/PREFIX
fi

die() { echo "FEHLER: $*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || die "Benoetigtes Programm fehlt: $1"; }
json_escape() { printf '%s' "$1" | tr '\n\t\r' '   ' | tr -d '\000-\037' | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'; }
jarr() { local out="" x; for x in "$@"; do out="${out:+$out,}\"$(json_escape "$x")\""; done; printf '[%s]' "$out"; }
ask() {  # ask "Frage" default(j|n)
  [ "$YES" = "true" ] && { [ "$2" = "j" ]; return; }
  local a; read -r -p "$1 [$( [ "$2" = "j" ] && echo J/n || echo j/N )] " a || true
  case "${a:-}" in [jJyY]*) return 0 ;; [nN]*) return 1 ;; *) [ "$2" = "j" ] ;; esac
}
forbidden() {
  case "$1" in
    /|/etc|/root|/boot|/run|/var|/var/run|/usr|/bin|/sbin|/lib|/lib64|/home) return 0 ;;
    /proc*|/sys*|/dev*|*docker.sock|*secret*) return 0 ;;
  esac
  return 1
}
size_kb() {
  local k
  k="$(timeout 30 du -skx "${SCAN_ROOT}$1" 2>/dev/null | cut -f1 | head -n1 || true)"
  printf '%s' "$k" | grep -Eq '^[0-9]+$' || k=0
  echo "$k"
}
human() { local k="${1:-0}"; if [ "$k" -ge 1048576 ]; then echo "$((k / 1048576)) GB"; elif [ "$k" -ge 1024 ]; then echo "$((k / 1024)) MB"; else echo "${k} KB"; fi; }
active() { command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet "$1" 2>/dev/null; }

[ "$DRY" = "true" ] || [ "$IS_TERMUX" = "true" ] || [ "${HAI_SKIP_ROOT_CHECK:-0}" = "1" ] || [ "$(id -u)" -eq 0 ] || die "Bitte als root ausfuehren (sudo)."
if [ "$IS_TERMUX" = "true" ]; then for c in curl tar gzip sha256sum crontab; do need "$c"; done
else for c in curl tar gzip findmnt sha256sum; do need "$c"; done; fi
if [ "$USE_DOCKER" = "true" ] && ! command -v docker >/dev/null 2>&1; then
  echo "Hinweis: docker nicht gefunden - Host wird ohne Container gesichert."
  USE_DOCKER=false
fi

HOST_NAME="${HOST_NAME_ARG:-$(hostname -s 2>/dev/null || hostname 2>/dev/null || echo termux)}"
if [ "$IS_TERMUX" = "true" ] && [ -z "$HOST_NAME_ARG" ]; then  # Android: hostname ohne root fest "localhost"
  if [ -s "$HOME/.hostname" ]; then HOST_NAME="$(head -n1 "$HOME/.hostname" | tr -d " \r\t")"
  elif [ "$HOST_NAME" = "localhost" ] || [ -z "$HOST_NAME" ]; then HOST_NAME="termux-$(getprop ro.product.model 2>/dev/null | tr -c "A-Za-z0-9_.\n-" "-" | head -c 40)"
  fi
fi
printf '%s' "$HOST_NAME" | grep -Eq '^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$' || die "Ungueltiger Hostname '${HOST_NAME}' (--host-name verwenden)."
if [ -r /etc/machine-id ] && [ -s /etc/machine-id ]; then FPR_SRC="$(cat /etc/machine-id)"; else FPR_SRC="$HOST_NAME"; fi
FPR="$(printf '%s' "$FPR_SRC" | sha256sum | cut -c1-32)"
IP="$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^192\.168\.' | head -n1 || true)"
[ -n "$IP" ] || IP="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
IP_SUFFIX="${IP##*.}"
printf '%s' "$IP_SUFFIX" | grep -Eq '^[0-9]{1,3}$' || IP_SUFFIX=""

CJSON=""; DJSON=""; PJSON_ALL=""; IJSON=""; NATIVE=(); SEEN=()
COVERED=()     # bereits ueber Container gesicherte Pfade
REPORT=()

# ---------------------------------------------------------------- Docker --
if [ "$USE_DOCKER" = "true" ]; then
  echo "== Erkenne Container auf ${HOST_NAME} =="
  while IFS= read -r name; do
    [ -n "$name" ] || continue
    if ! printf '%s' "$name" | grep -Eq '^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$'; then echo "  uebersprungen (Name ungueltig): $name"; continue; fi
    SEEN+=("$name")
    image="$(docker inspect --format '{{.Config.Image}}' "$name" 2>/dev/null || true)"
    digests="$(docker image inspect --format '{{len .RepoDigests}}' "$image" 2>/dev/null || echo 0)"
    save_image=true; [ "${digests:-0}" != "0" ] && save_image=false      # aus Registry ladbar -> kein Image-Export
    paths=(); PJSON=""; ex=(); md=(); kn=()
    while IFS='|' read -r mtype msrc mdst; do
      [ -n "${msrc:-}" ] || continue
      case "$mtype" in bind|volume) ;; *) continue ;; esac
      if forbidden "$msrc"; then echo "    ausgeschlossen (sensibel): $msrc"; continue; fi
      [ -d "$msrc" ] || { echo "    ausgeschlossen (kein Verzeichnis): $msrc"; continue; }
      case "$image" in
        *fhem*) case "$msrc" in *[Bb][Aa][Cc][Kk][Uu][Pp]*)
          # FHEM-eigene Backup-Tars: nur die 2 neuesten als Zusatzpfad sichern
          PJSON_ALL="${PJSON_ALL:+$PJSON_ALL,}{\"path\":\"$(json_escape "$msrc")\",\"keep_newest\":[\"./:2\"]}"
          REPORT+=("$msrc|dienst|$(size_kb "$msrc")|j|FHEM-Backups, nur die 2 neuesten")
          COVERED+=("$msrc"); continue ;; esac ;;
      esac
      paths+=("$msrc"); COVERED+=("$msrc")
      PJSON="${PJSON:+$PJSON,}\"$(json_escape "$msrc")\""
    done < <(docker inspect --format '{{range .Mounts}}{{.Type}}|{{.Source}}|{{.Destination}}{{"\n"}}{{end}}' "$name" 2>/dev/null)
    case "$image" in
      *pihole*) ex+=("listsCache/" "pihole-FTL.db") ;;
      *fhempy*) ;;
      *fhem*) md+=("log/:90") ;;
    esac
    echo "- ${name}  (${image:-?}) Pfade: ${paths[*]:-keine}  Image sichern: ${save_image}"
    if ask "  Container ${name} sichern?" j; then
      CJSON="${CJSON:+$CJSON,}{\"name\":\"$(json_escape "$name")\",\"volume_paths\":[${PJSON}],\"save_image\":${save_image},\"excludes\":$(jarr "${ex[@]}"),\"max_days\":$(jarr "${md[@]}"),\"keep_newest\":$(jarr "${kn[@]}")}"
      case "$image" in *postgres*)
        if ask "  ${name} ist PostgreSQL - zusaetzlich per pg_dumpall sichern?" j; then
          DJSON="${DJSON:+$DJSON,}{\"name\":\"$(json_escape "$name")\",\"db_user\":\"postgres\"}"
        fi ;;
      esac
    fi
  done < <(docker ps -a --format '{{.Names}}')
fi

# ------------------------------------------------------------ Host-Scan --
covered() { local p="$1" c; for c in "${COVERED[@]:-}"; do [ -n "$c" ] && case "$p/" in "$c"/*) return 0 ;; esac; done; return 1; }
add_item() {  # add_item PFAD ART EMPFOHLEN(j|n) HINWEIS [f = Groesse nicht pruefen]
  local p="$1" kind="$2" rec="$3" note="$4" force="${5:-}" kb
  [ -e "${SCAN_ROOT}${p}" ] || return 0
  covered "$p" && return 0
  kb="$(size_kb "$p")"; kb="${kb:-0}"
  if [ "$rec" = "j" ] && [ -z "$force" ] && [ "$kb" -gt "$BIG_KB" ]; then rec="n"; note="${note:+$note, }gross - bitte pruefen"; fi
  REPORT+=("$p|$kind|$kb|$rec|$note")
  return 0
}
default_rules() {  # Regeln je Pfad (JSON-Teil ohne Klammern)
  case "$1" in
    "${TERMUX_HOME:-/nie/}")
      printf '"excludes":["llm_models/","llama.cpp/","go/",".cargo/",".cache/",".npm/",".ollama/models/","storage/","node_modules/","__pycache__/","*.log"]' ;;
    /etc)
      if [ -d "${SCAN_ROOT}/etc/pihole" ]; then printf '"excludes":["pihole/listsCache/","pihole/pihole-FTL.db"]'; fi ;;
    /root|/home/*)
      printf '"excludes":[".cache/","node_modules/",".npm/","__pycache__/",".local/share/Trash/"]' ;;
    /opt/fhem|*/fhem)
      printf '"max_days":["log/:90"]' ;;
  esac
}

if [ "$USE_SCAN" = "true" ] && [ "$IS_TERMUX" = "true" ]; then
  echo "== Untersuche Termux auf ${HOST_NAME} =="
  add_item "$HOME" home j "Termux-Heimverzeichnis: Scripte und Einstellungen (ohne Modelle, Builds, Caches, Logs)" f
  add_item "${PREFIX}/etc" system j "Termux-Konfiguration (sshd, Profile)"
  add_item "${PREFIX}/var/service" dienst j "termux-services (Dienste und Logs-Einstellungen)"
elif [ "$USE_SCAN" = "true" ]; then
  echo "== Untersuche Host ${HOST_NAME} =="
  add_item /etc system j "Systemkonfiguration (fstab, Netz, Dienste, Samba, Cron)"
  add_item /root home j "Heimverzeichnis root (ohne Caches)"
  for d in "${SCAN_ROOT}"/home/*/; do [ -d "$d" ] || continue; d="${d%/}"; add_item "${d#"$SCAN_ROOT"}" home j "Heimverzeichnis (ohne Caches)"; done
  for d in "${SCAN_ROOT}"/opt/*/; do
    [ -d "$d" ] || continue; d="${d%/}"; b="${d##*/}"
    case "$b" in containerd|docker|backup|hostedtoolcache|az|microsoft|google|pipx|actionarchivecache|runner*) continue ;; esac
    add_item "${d#"$SCAN_ROOT"}" opt j "Eigene Software/Daten unter /opt"
  done
  for d in "${SCAN_ROOT}"/srv/*/; do [ -d "$d" ] || continue; d="${d%/}"; add_item "${d#"$SCAN_ROOT"}" srv j "Daten unter /srv"; done
  for d in /usr/local/bin /usr/local/sbin /usr/local/etc; do
    [ -n "$(ls -A "${SCAN_ROOT}${d}" 2>/dev/null)" ] && add_item "$d" local j "Selbst installierte Programme"
  done
  add_item /var/www web j "Webseiten"
  add_item /var/spool/cron/crontabs system j "Crontabs der Benutzer"
  add_item /var/lib/tailscale dienst j "Tailscale-Zustand"
  for u in "${SCAN_ROOT}"/etc/systemd/system/*.service; do
    [ -f "$u" ] && [ ! -L "$u" ] || continue
    wd="$(sed -n 's/^WorkingDirectory=-\{0,1\}//p' "$u" | head -n1)"
    case "$wd" in ""|/|/root|/home|/tmp*|/var|/usr*) continue ;; esac
    add_item "$wd" dienst j "Arbeitsordner von ${u##*/}"
  done
  if active mariadb || active mysql; then NATIVE+=("mariadb"); echo "- Lokale MariaDB/MySQL gefunden -> Dump vorgeschlagen"; fi
  if active postgresql || { command -v systemctl >/dev/null 2>&1 \
       && systemctl list-units --type=service --state=running --no-legend 'postgresql@*' 2>/dev/null | grep -q .; }; then
    NATIVE+=("postgres"); echo "- Lokales PostgreSQL gefunden -> Dump vorgeschlagen"
  fi
fi

# ------------------------------------------------------ Auswahl / Bericht --
if [ "${#REPORT[@]}" -gt 0 ]; then
  echo "== Vorschlag fuer Pfade ausserhalb von Containern =="
  printf '  %-45s %-8s %10s  %s\n' "PFAD" "ART" "GROESSE" "HINWEIS"
fi
for r in "${REPORT[@]:-}"; do
  [ -n "$r" ] || continue
  IFS='|' read -r p kind kb rec note <<<"$r"
  printf '  %-45s %-8s %10s  %s%s\n' "$p" "$kind" "$(human "$kb")" "$note" "$( [ "$rec" = "j" ] && echo ' [empfohlen]' )"
  IJSON="${IJSON:+$IJSON,}{\"path\":\"$(json_escape "$p")\",\"kind\":\"${kind}\",\"size_kb\":${kb:-0},\"recommended\":$( [ "$rec" = "j" ] && echo true || echo false ),\"note\":\"$(json_escape "$note")\"}"
  case ",${PJSON_ALL}," in *"\"path\":\"$(json_escape "$p")\""*) continue ;; esac
  if ask "  ${p} sichern?" "$rec"; then
    rules="$(default_rules "$p")"
    PJSON_ALL="${PJSON_ALL:+$PJSON_ALL,}{\"path\":\"$(json_escape "$p")\"${rules:+,$rules}}"
  fi
done
NJSON="$(jarr "${NATIVE[@]}")"
[ "${#NATIVE[@]}" -eq 0 ] && NJSON="[]"

TJSON=""
[ "$IS_TERMUX" = "true" ] && TJSON="\"platform\":\"termux\",\"transport\":\"upload\","
PAYLOAD="{\"host_name\":\"$(json_escape "$HOST_NAME")\",\"fingerprint\":\"${FPR}\",\"ip_suffix\":\"${IP_SUFFIX}\",\"update_config\":${UPDATE_CFG},\"containers\":[${CJSON}],\"db_containers\":[${DJSON}],\"extra_paths\":[${PJSON_ALL}],\"native_dbs\":${NJSON},\"seen_containers\":$(jarr "${SEEN[@]}"),\"auto_add_containers\":true,\"auto_update\":true,${TJSON}\"inventory\":[${IJSON}]}"
if [ "$DRY" = "true" ]; then
  echo "== Nur Untersuchung - nichts gesendet. Ziel waere ${ORCH_URL}/api/enroll =="
  [ -n "$IP_SUFFIX" ] && echo "Zielordner auf dem NAS: ${HOST_NAME}_${IP_SUFFIX}"
  [ "$SHOW_JSON" = "true" ] && echo "$PAYLOAD"
  exit 0
fi
[ "$YES" = "true" ] || ask "Host jetzt am Orchestrator registrieren und Backup einrichten?" j || { echo "Abgebrochen."; exit 0; }

TOKEN="${ENROLL_TOKEN:-}"
if [ -z "$TOKEN" ]; then read -r -s -p "Enroll-Token: " TOKEN; echo; fi
[ -n "$TOKEN" ] || die "Kein Enroll-Token angegeben."

umask 077
HDR="$(mktemp)"; TMP="$(mktemp)"; BODY="$(mktemp)"
trap 'rm -f "$HDR" "$TMP" "$BODY"' EXIT
printf 'X-Enroll-Token: %s\n' "$TOKEN" > "$HDR"
printf '%s' "$PAYLOAD" > "$BODY"
RESP="$(curl -fsS -m 30 -X POST -H "@${HDR}" -H 'Content-Type: application/json' --data-binary "@${BODY}" "${ORCH_URL}/api/enroll?format=env")" \
  || die "Enrollment fehlgeschlagen (Token falsch oder Server nicht erreichbar)."
HOST_ID="$(printf '%s\n' "$RESP" | sed -n 's/^HOST_ID=\([A-Za-z0-9_-]\{1,32\}\)$/\1/p' | head -n1)"
HOST_TOKEN="$(printf '%s\n' "$RESP" | sed -n 's/^HOST_TOKEN=\([A-Za-z0-9_-]\{20,128\}\)$/\1/p' | head -n1)"
CRON_SCHEDULE="$(printf '%s\n' "$RESP" | sed -n 's/^CRON_SCHEDULE=\([0-9*/, -]\{1,60\}\)$/\1/p' | head -n1)"
[ -n "$HOST_ID" ] && [ -n "$HOST_TOKEN" ] || die "Unerwartete Serverantwort."
CRON_SCHEDULE="${CRON_SCHEDULE:-0 1 * * 0}"

printf 'X-Host-Token: %s\n' "$HOST_TOKEN" > "$HDR"
curl -fsS -m 30 -H "@${HDR}" "${ORCH_URL}/script/${HOST_ID}" -o "$TMP" || die "Script-Download fehlgeschlagen."
bash -n "$TMP" || die "Heruntergeladenes Script hat Syntaxfehler - Abbruch."
install -d -m 700 "$TARGET_DIR"
SCRIPT="${TARGET_DIR}/full_backup_${HOST_ID}.sh"
install -m 700 "$TMP" "$SCRIPT"
if [ "$IS_TERMUX" = "true" ]; then
  # Termux: Benutzer-Crontab + crond als termux-service (startet ueber termux-services/Termux:Boot)
  LOGF="${PREFIX:-/data/data/com.termux/files/usr}/var/log/hai-backup_${HOST_ID}.log"
  mkdir -p "${LOGF%/*}"
  { crontab -l 2>/dev/null | grep -v "hai-backup/full_backup_" || true
    printf '%s bash %s >> %s 2>&1\n' "$CRON_SCHEDULE" "$SCRIPT" "$LOGF"; } | crontab -
  export SVDIR="${SVDIR:-${PREFIX}/var/service}"   # fehlt bei SSH ohne Login-Shell
  if command -v sv-enable >/dev/null 2>&1; then
    sv-enable crond >/dev/null 2>&1 || true
    sv up crond >/dev/null 2>&1 || true
  fi
  echo "== Fertig: Host-ID ${HOST_ID}, Script ${SCRIPT}, Zeitplan '${CRON_SCHEDULE}' (Crontab, crond) =="
  if command -v sv >/dev/null 2>&1 && sv status crond 2>/dev/null | grep -q '^run'; then
    echo "crond laeuft."
  else
    echo "Hinweis: crond laeuft noch nicht. Pruefen: sv status crond (Paket termux-services, App Termux:Boot)."
  fi
  echo "Gesichert wird per Upload zum Backup-Server - eine eingehaengte Freigabe ist nicht noetig."
  if [ "$RUN_NOW" = "true" ]; then bash "$SCRIPT"; else echo "Erster Lauf: bash ${SCRIPT}"; fi
  exit $?
fi
install -d "$CRON_DIR"
printf '%s root %s >> /var/log/backup_%s.log 2>&1\n' "$CRON_SCHEDULE" "$SCRIPT" "$HOST_ID" > "${CRON_DIR}/hai-backup-${HOST_ID}"
chmod 644 "${CRON_DIR}/hai-backup-${HOST_ID}"
echo "== Fertig: Host-ID ${HOST_ID}, Script ${SCRIPT}, Zeitplan '${CRON_SCHEDULE}' =="
echo "Pruefen Sie, dass ${HOST_NAME} das NAS unter dem konfigurierten Pfad gemountet hat."
echo "Alte Backup-Cronjobs dieses Hosts (z. B. full_backup_*.sh in der Crontab) bitte erst nach dem ersten erfolgreichen Lauf entfernen."
if [ "$RUN_NOW" = "true" ]; then "$SCRIPT"; else echo "Erster Lauf: sudo ${SCRIPT}"; fi
