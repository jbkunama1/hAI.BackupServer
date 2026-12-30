import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

FAKE = {
"docker": r"""#!/bin/bash
args="$*"
case "$1" in
  inspect)
    case "$args" in
      *Mounts*) printf 'bind|%s|/data\nbind|/var/run/docker.sock|/s\nvolume|/nonexistent|/v\ntmpfs||/t\n' "${FAKE_DATA_DIR:-/nonexistent}" ;;
      *Config.Image*) case "${@: -1}" in db) echo postgres:16 ;; *) echo nginx ;; esac ;;
      *) case "${@: -1}" in web|db) exit 0 ;; *) exit 1 ;; esac ;;
    esac ;;
  ps) printf 'web\ndb\nBad Name\n' ;;
  commit|rmi) exit 0 ;;
  save) echo imagedata ;;
  exec) [ -n "${FAKE_DOCKER_EXEC_FAIL:-}" ] && exit 1; echo "dump" ;;
esac
""",
"rsync": r"""#!/bin/bash
[ -n "${FAKE_RSYNC_FAIL:-}" ] && exit 23
mkdir -p "${@: -1}"
""",
"findmnt": r"""#!/bin/bash
case "$*" in *FSTYPE*) echo "${FAKE_FSTYPE:-cifs}" ;; *) echo "${FAKE_MOUNT_TARGET:-/mnt/nas}" ;; esac
""",
"crontab": "#!/bin/bash\nexit 1\n",
"mount": "#!/bin/bash\nexit 32\n",
"curl": r"""#!/bin/bash
LOG="${FAKE_LOG_DIR}/curl.log"
out=""; url=""; prev=""
for a in "$@"; do
  case "$a" in @*) [ -f "${a#@}" ] && { cat "${a#@}"; echo; } >> "$LOG" ;; esac
  [ "$prev" = "-o" ] && out="$a"; prev="$a"; url="$a"
done
[ -n "${FAKE_CURL_FAIL:-}" ] && exit 22
case "$url" in
  *api/enroll*) printf 'HOST_ID=neu1\nHOST_TOKEN=abcdefghijklmnopqrstuvwxyz012345\nCRON_SCHEDULE=0 3 * * *\n' ;;
  */script/*) printf '#!/bin/bash\necho script\n' > "$out" ;;
esac
exit 0
""",
}


@pytest.fixture
def env(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for n, c in FAKE.items():
        p = bindir / n
        p.write_text(c)
        p.chmod(0o755)
    logs = tmp_path / "logs"
    logs.mkdir()
    data = tmp_path / "datadir"
    data.mkdir()
    (tmp_path / "root").mkdir()
    e = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", FAKE_LOG_DIR=str(logs), FAKE_DATA_DIR=str(data),
             HAI_SCAN_ROOT=str(tmp_path / "root"), HAI_RESCAN="false",
             HAI_STATE_DIR=str(tmp_path / "state"), HAI_LOGFILE=str(tmp_path / "backup.log"),
             HAI_TARGET_DIR=str(tmp_path / "opt"), HAI_CRON_DIR=str(tmp_path / "cron"), HAI_SKIP_ROOT_CHECK="1")
    return e, tmp_path


def reports(tmp_path):
    f = tmp_path / "logs" / "curl.log"
    if not f.exists():
        return []
    return [json.loads(x) for x in f.read_text().splitlines() if x.startswith("{")]


def make_script(svc, tmp_path, extra=None):
    svc.config.update(lambda cfg: cfg["hosts"][0].update({"containers": [
        {"name": "web", "volume_source_path": None, "volume_paths": [str(tmp_path / "datadir"), "/srv/it's a $dir"]},
        {"name": "ghost", "volume_paths": []}], "db_containers": [{"name": "db", "db_user": "postgres"}]}))
    text = svc.render_script("5")
    p = tmp_path / "backup.sh"
    p.write_text(text)
    p.chmod(0o700)
    return p, text


def test_generated_scripts_have_valid_syntax_and_quoting(svc, tmp_path):
    p, text = make_script(svc, tmp_path)
    assert subprocess.run(["bash", "-n", str(p)]).returncode == 0
    assert "'/srv/it'\"'\"'s a $dir'" in text               # sicher gequotet
    boot = tmp_path / "boot.sh"
    boot.write_text(svc.render_bootstrap("5"))
    assert subprocess.run(["bash", "-n", str(boot)]).returncode == 0
    assert "BASIC_AUTH" not in text and "admin" not in text   # kein Admin-Passwort im Client-Script
    enr = tmp_path / "enroll.sh"
    enr.write_text(svc.render_enroll())
    assert subprocess.run(["bash", "-n", str(enr)]).returncode == 0


def test_run_with_missing_container_is_warning_not_ok(svc, env):
    e, tmp = env
    p, _ = make_script(svc, tmp)
    e["FAKE_MOUNT_TARGET"] = "/mnt/nas"
    r = subprocess.run(["bash", str(p)], env=e, capture_output=True, text=True)
    reps = reports(tmp)
    assert r.returncode == 1 or r.returncode == 0
    statuses = [x["status"] for x in reps]
    assert statuses[0] == "running" and statuses[-1] in ("warning", "error")
    # /srv/it's a $dir existiert nicht -> echter Fehler; ghost fehlt -> Warnung
    assert statuses[-1] == "error" and "ghost" in reps[-1]["message"]
    assert r.returncode == 1


def test_clean_run_reports_ok_and_creates_backup(svc, env):
    e, tmp = env
    svc.config.update(lambda cfg: cfg["hosts"][0].update({"containers": [
        {"name": "web", "volume_source_path": None, "volume_paths": [str(tmp / "datadir")]}], "db_containers": []}))
    p = tmp / "b.sh"
    p.write_text(svc.render_script("5"))
    r = subprocess.run(["bash", str(p)], env=e, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    reps = reports(tmp)
    assert [x["status"] for x in reps] == ["running", "ok"] and reps[0]["run_id"] == reps[1]["run_id"]
    nas = Path(svc.cfg()["nas_base_path"]) / "highfish5" / "current"
    assert (nas / "web_image.tar.gz").exists() and (nas / "web_image.txt").exists()
    assert (nas / "system" / "system.txt").exists()
    assert not list((tmp / "state" / "5" / "spool").glob("*.json"))   # Spool nach Zustellung leer


def test_no_nas_mount_fails_fast_and_reports_error(svc, env):
    e, tmp = env
    e["FAKE_MOUNT_TARGET"] = "/"
    p, _ = make_script(svc, tmp)
    r = subprocess.run(["bash", str(p)], env=e, capture_output=True, text=True)
    assert r.returncode == 2
    assert reports(tmp)[-1]["status"] == "error" and "NAS-Mount" in reports(tmp)[-1]["message"]
    assert not (Path(svc.cfg()["nas_base_path"]) / "highfish5").exists()      # kein Fallback auf lokale Platte


def test_unreachable_server_keeps_exit_code_and_spools(svc, env):
    e, tmp = env
    e["FAKE_CURL_FAIL"] = "1"
    svc.config.update(lambda cfg: cfg["hosts"][0].update({"containers": [], "db_containers": []}))
    p = tmp / "b.sh"
    p.write_text(svc.render_script("5"))
    r = subprocess.run(["bash", str(p)], env=e, capture_output=True, text=True)
    assert r.returncode == 0                                              # Backup selbst war erfolgreich
    assert len(list((tmp / "state" / "5" / "spool").glob("*.json"))) >= 1  # Report liegt im Spool
    e.pop("FAKE_CURL_FAIL")
    subprocess.run(["bash", str(p)], env=e, capture_output=True, text=True)
    assert not list((tmp / "state" / "5" / "spool").glob("*.json"))      # nachgereicht


def test_overlapping_run_is_skipped(svc, env):
    e, tmp = env
    svc.config.update(lambda cfg: cfg["hosts"][0].update({"containers": [], "db_containers": []}))
    p = tmp / "b.sh"
    p.write_text(svc.render_script("5"))
    lock = tmp / "state" / "5"
    lock.mkdir(parents=True)
    holder = subprocess.Popen(["bash", "-c", f"exec 9>{lock}/lock; flock -n 9; sleep 5"])
    import time; time.sleep(0.5)
    r = subprocess.run(["bash", str(p)], env=e, capture_output=True, text=True)
    holder.kill()
    assert r.returncode == 0 and "bereits aktiv" in r.stdout and reports(tmp) == []


def test_db_dump_failure_is_error(svc, env):
    e, tmp = env
    e["FAKE_DOCKER_EXEC_FAIL"] = "1"
    svc.config.update(lambda cfg: cfg["hosts"][0].update({"containers": [], "db_containers": [{"name": "db", "db_user": "postgres"}]}))
    p = tmp / "b.sh"
    p.write_text(svc.render_script("5"))
    r = subprocess.run(["bash", str(p)], env=e, capture_output=True, text=True)
    assert r.returncode == 1 and reports(tmp)[-1]["status"] == "error"


def test_bootstrap_is_idempotent_and_uses_token(svc, env):
    e, tmp = env
    b = tmp / "boot.sh"
    b.write_text(svc.render_bootstrap("5"))
    for _ in range(2):
        r = subprocess.run(["bash", str(b)], env=e, capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr
    cron = list((tmp / "cron").glob("hai-backup-*"))
    assert len(cron) == 1 and cron[0].read_text().count("full_backup_5.sh") == 1
    assert (tmp / "opt" / "full_backup_5.sh").stat().st_mode & 0o777 == 0o700
    assert "X-Host-Token: " in (tmp / "logs" / "curl.log").read_text()    # Header-Datei enthielt das Host-Token
    assert "basic" not in b.read_text().lower()


def test_enroll_dry_run_filters_sensitive_mounts(svc, env):
    e, tmp = env
    s = tmp / "enroll.sh"
    s.write_text(svc.render_enroll())
    r = subprocess.run(["bash", str(s), "--dry-run", "--yes", "--host-name", "testhost"], env=e, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    payload = json.loads([l for l in r.stdout.splitlines() if l.startswith("{")][0])
    names = [c["name"] for c in payload["containers"]]
    assert names == ["web", "db"] and "Bad Name" not in names           # ungueltiger Name uebersprungen
    assert payload["containers"][0]["volume_paths"] == [str(tmp / "datadir")]   # docker.sock/nicht vorhandene Pfade raus
    assert payload["db_containers"] == [{"name": "db", "db_user": "postgres"}]
    assert "docker.sock" in r.stdout and "sensibel" in r.stdout


def test_enroll_full_flow(svc, env):
    e, tmp = env
    s = tmp / "enroll.sh"
    s.write_text(svc.render_enroll())
    e["ENROLL_TOKEN"] = "geheim"
    r = subprocess.run(["bash", str(s), "--yes", "--host-name", "testhost"], env=e, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp / "opt" / "full_backup_neu1.sh").exists()
    assert "0 3 * * * root" in (tmp / "cron" / "hai-backup-neu1").read_text()
    assert "geheim" not in r.stdout + r.stderr                           # Token nie ausgeben
    e["FAKE_CURL_FAIL"] = "1"
    r = subprocess.run(["bash", str(s), "--yes"], env=e, capture_output=True, text=True)
    assert r.returncode == 1 and "Enrollment fehlgeschlagen" in r.stderr


def tar_names(f):
    import tarfile
    with tarfile.open(f) as t:
        return {m.name for m in t.getmembers()}


def test_linux_paths_with_rules_as_archives(svc, env, monkeypatch):
    """Host ohne Container: Zusatzpfade als tar.gz mit Ausschluss, Altersgrenze, 'nur die N neuesten' und Symlinks."""
    import time
    import validation
    monkeypatch.setattr(validation, "EXTRA_FORBIDDEN_TOP", {"proc", "sys", "dev", "run"})   # tmp_path liegt unter /tmp
    e, tmp = env
    src, bk = tmp / "src", tmp / "bk"
    for f in ["keep.txt", "listsCache/big.domains", "pihole-FTL.db", "log/old.log", "log/new.log", "we[i]rd*.txt"]:
        (src / f).parent.mkdir(parents=True, exist_ok=True)
        (src / f).write_text(f)
    (src / "link.service").symlink_to("/lib/systemd/system/x.service")   # auf CIFS frueher Fehler
    old = time.time() - 200 * 86400
    os.utime(src / "log" / "old.log", (old, old))
    bk.mkdir()
    for i, n in enumerate(["a.tar.gz", "b.tar.gz", "c.tar.gz"]):
        (bk / n).write_text(n)
        os.utime(bk / n, (old + i * 1000, old + i * 1000))
    svc.config.update(lambda cfg: cfg["hosts"][0].update({"containers": [], "db_containers": [], "extra_paths": [
        {"path": str(src), "excludes": ["listsCache/", "pihole-FTL.db"], "max_days": ["log/:90"]},
        {"path": str(bk), "keep_newest": ["./:2"]}]}))
    p = tmp / "b.sh"
    text = svc.render_script("5")
    assert "command -v docker >/dev/null 2>&1 || fatal" not in text and "rsync" not in text
    p.write_text(text)
    r = subprocess.run(["bash", str(p)], env=e, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert reports(tmp)[-1]["status"] == "ok", reports(tmp)[-1]
    base = Path(svc.cfg()["nas_base_path"]) / "highfish5"
    cur = base / "current"
    names = tar_names(cur / ("files" + str(src) + ".tar.gz"))
    assert {"./keep.txt", "./log/new.log", "./we[i]rd*.txt", "./link.service"} <= names
    assert not {"./listsCache", "./listsCache/big.domains", "./pihole-FTL.db", "./log/old.log"} & names
    assert {n for n in tar_names(cur / ("files" + str(bk) + ".tar.gz")) if n not in (".", "./")} == {"./b.tar.gz", "./c.tar.gz"}
    assert str(src) in (cur / "paths_map.txt").read_text()
    # Laufprotokoll liegt auf der Freigabe; zweiter Lauf ersetzt current sauber
    assert len(list((base / "logs").glob("*.log"))) == 1
    (cur / "stale").write_text("x")
    time.sleep(1.1)
    r = subprocess.run(["bash", str(p)], env=e, capture_output=True, text=True)
    assert r.returncode == 0 and not (cur / "stale").exists()
    assert not (base / "previous").exists() and not (base / ".current.part").exists()
    assert len(list((base / "logs").glob("*.log"))) == 2


def make_root(root):
    files = {"etc/hostname": "h", "etc/pihole/pihole.toml": "x", "opt/myapp/app.conf": "x", "opt/containerd/x": "x",
             "home/u/.bashrc": "x", "home/u/.cache/big": "x", "usr/local/bin/tool": "x", "srv/mysvc/data": "x",
             "etc/systemd/system/my.service": "[Service]\nWorkingDirectory=/srv/mysvc\nExecStart=/bin/true\n"}
    for f, c in files.items():
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        (root / f).write_text(c)


def test_enroll_scan_suggests_host_paths(svc, env):
    e, tmp = env
    make_root(tmp / "root")
    s = tmp / "enroll.sh"
    s.write_text(svc.render_enroll())
    r = subprocess.run(["bash", str(s), "--dry-run", "--host-name", "testhost"], env=e, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    payload = json.loads([l for l in r.stdout.splitlines() if l.startswith("{")][0])
    paths = {p["path"]: p for p in payload["extra_paths"]}
    assert {"/etc", "/opt/myapp", "/home/u", "/usr/local/bin", "/srv/mysvc"} <= set(paths)
    assert "/opt/containerd" not in paths and "/root" not in paths
    assert "pihole/listsCache/" in paths["/etc"]["excludes"] and ".cache/" in paths["/home/u"]["excludes"]
    inv = [i["path"] for i in payload["inventory"]]
    assert "/etc" in inv and all(i["recommended"] in (True, False) for i in payload["inventory"])
    assert [c["name"] for c in payload["containers"]] == ["web", "db"]
    assert "Vorschlag" in r.stdout and "empfohlen" in r.stdout
    # Server nimmt die Nutzlast an
    res = svc.enroll(payload)
    h = svc.host(res["host_id"])
    assert "/etc" in [p.path for p in h.extra_paths] and h.inventory
    # --scan zeigt nur den Bericht, --no-docker laesst Container weg
    r = subprocess.run(["bash", str(s), "--scan", "--no-docker", "--host-name", "testhost"], env=e, capture_output=True, text=True)
    assert r.returncode == 0 and not [l for l in r.stdout.splitlines() if l.startswith("{")]
    assert "Erkenne Container" not in r.stdout


def test_backup_run_reports_inventory(svc, env):
    e, tmp = env
    e["HAI_RESCAN"] = "true"
    (tmp / "root" / "opt" / "neuapp").mkdir(parents=True)
    e["HAI_RESCAN_DIRS"] = str(tmp / "root" / "opt") + "/*/"
    svc.config.update(lambda cfg: cfg["hosts"][0].update({"containers": [
        {"name": "web", "volume_paths": [str(tmp / "datadir")]}], "db_containers": []}))
    p = tmp / "b.sh"
    p.write_text(svc.render_script("5"))
    r = subprocess.run(["bash", str(p)], env=e, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    bodies = [json.loads(x) for x in (tmp / "logs" / "curl.log").read_text().splitlines() if x.startswith("{")]
    inv = [b for b in bodies if "containers" in b]
    assert len(inv) == 1 and inv[0]["docker"] is True
    assert [c["name"] for c in inv[0]["containers"]] == ["web", "db"]          # "Bad Name" verworfen
    assert inv[0]["postgres_containers"] == ["db"]
    assert [i["path"] for i in inv[0]["inventory"]] == [str(tmp / "root" / "opt" / "neuapp")]
    assert "Nachscan" in r.stdout
    # Server versteht die Nutzlast
    res = svc.submit_inventory("5", inv[0])
    assert "db" in res["new_containers"] + res["added_containers"]


def test_enroll_help_and_unknown_option(svc, env):
    e, tmp = env
    s = tmp / "enroll.sh"
    s.write_text(svc.render_enroll())
    assert subprocess.run(["bash", str(s), "--help"], env=e, capture_output=True, text=True).returncode == 0
    assert subprocess.run(["bash", str(s), "--bogus"], env=e, capture_output=True, text=True).returncode == 2
