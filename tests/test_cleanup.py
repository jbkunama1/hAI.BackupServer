import json
import os
import subprocess
import tarfile
import time
from pathlib import Path

import pytest

from cleanup import Cleanup
from test_scripts import env  # noqa: F401  (Fixture)

DAY = 86400


def mk(p: Path, text="x"):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def old(p: Path, days):
    t = time.time() - days * DAY
    os.utime(p, (t, t))


def test_plan_adopt_previous_alt_and_apply(tmp_path):
    root = tmp_path / "Sicherung"
    mk(root / "highfish-Conbee14_14" / "current" / "a.tar.gz")
    mk(root / "highfish_14" / "ConbeeII" / "gw.dat")           # alt -> uebernehmen
    mk(root / "highfish_11" / "x")                             # kein Ziel -> nichts
    mk(root / "PiHole_DHCP_Backup" / "y")                      # passt nicht zum Muster
    mk(root / "fhem_15" / "current" / "z")
    mk(root / "fhem_15" / "previous" / "z")
    old(root / "fhem_15" / "previous", 10)
    mk(root / "fhem_15" / "alt_highfish_15" / "q")
    old(root / "fhem_15" / "alt_highfish_15", 200)
    mk(root / "fhem_15" / "alt_client_2026.tar.gz")             # jung -> bleibt
    c = Cleanup(root)
    dests = ["highfish-Conbee14_14", "fhem_15"]
    plan = c.plan(dests)
    acts = {(i["action"], i["path"]) for i in plan}
    assert acts == {("adopt", "highfish_14"), ("previous", "fhem_15/previous"), ("alt", "fhem_15/alt_highfish_15")}
    adopt = next(i for i in plan if i["action"] == "adopt")
    assert adopt["target"] == "highfish-Conbee14_14/alt_highfish_14" and adopt["size_bytes"] > 0
    # nur Bestaetigtes wird ausgefuehrt
    res = c.apply([adopt["id"]], dests)
    assert [r["ok"] for r in res] == [True]
    assert (root / "highfish-Conbee14_14" / "alt_highfish_14" / "ConbeeII" / "gw.dat").exists()
    assert not (root / "highfish_14").exists() and (root / "fhem_15" / "previous").exists()
    # uebernommener Altbestand ist "frisch" und wird nicht sofort zum Loeschen vorgeschlagen
    assert not [i for i in c.plan(dests) if i["path"].startswith("highfish-Conbee14_14/")]
    ids = [i["id"] for i in c.plan(dests)]
    res = c.apply(ids + ["000000000000"], dests)
    assert all(r["ok"] for r in res) and len(res) == 2
    assert not (root / "fhem_15" / "previous").exists() and not (root / "fhem_15" / "alt_highfish_15").exists()
    assert (root / "fhem_15" / "alt_client_2026.tar.gz").exists() and (root / "highfish_11").exists()


def test_plan_ignores_symlinks_and_ambiguous(tmp_path):
    root = tmp_path / "S"
    mk(root / "a_7" / "current" / "x")
    mk(root / "b_7" / "current" / "x")
    mk(root / "highfish_7" / "x")                               # zwei Ziele mit _7 -> keine Zuordnung
    (root / "c_9").mkdir()
    (tmp_path / "draussen").mkdir()
    (root / "c_9" / "previous").symlink_to(tmp_path / "draussen")
    assert Cleanup(root).plan(["a_7", "b_7", "c_9"]) == []
    assert Cleanup(tmp_path / "fehlt").plan(["x"]) == [] and not Cleanup(tmp_path / "fehlt").available()


def test_service_cleanup_and_legacy(svc, tmp_path):
    root = Path(svc.cfg()["nas_base_path"])
    mk(root / "highfish5" / "previous" / "x")
    old(root / "highfish5" / "previous", 30)
    c = Cleanup(root)
    o = svc.cleanup_overview(c)
    assert o["available"] and [i["action"] for i in o["items"]] == ["previous"] and o["legacy"] == []
    with pytest.raises(Exception):
        svc.cleanup_apply(c, ["nicht-hex"], "admin")
    res = svc.cleanup_apply(c, [o["items"][0]["id"]], "admin")
    assert res[0]["ok"] and not (root / "highfish5" / "previous").exists()
    assert any(a["action"] == "cleanup_previous" for a in svc.store.list_audit(5))
    # Nachscan meldet alte Cronjobs; ungueltige Eintraege fliegen raus
    with pytest.raises(Exception):
        svc.set_legacy_cleanup("5", True, "admin")              # noch nichts gemeldet
    r = svc.submit_inventory("5", {"docker": False, "legacy": [
        {"source": "crontab", "cron": "15 15 * * * sh /home/Scripts/full_backup_5.sh", "script": "/home/Scripts/full_backup_5.sh"},
        {"source": "/etc/cron.d/../../x", "cron": "bad"},
        {"source": "crontab", "cron": "1 1 * * * x", "script": "/a/../b.sh"}]})
    assert r["legacy"] == ["15 15 * * * sh /home/Scripts/full_backup_5.sh", "1 1 * * * x"] and r["cleanup_legacy"] is False
    h = svc.host("5")
    assert [x["script"] for x in h.legacy] == ["/home/Scripts/full_backup_5.sh", ""]
    svc.set_legacy_cleanup("5", True, "admin")
    assert svc.submit_inventory("5", {"docker": False, "legacy": h.legacy})["cleanup_legacy"] is True
    # Formular-Speichern behaelt den Merker
    svc.save_host(svc.host("5"), "admin")
    assert svc.host("5").legacy_cleanup
    # aeltere Clients ohne "legacy"-Feld loeschen nichts
    svc.submit_inventory("5", {"docker": False})
    assert svc.host("5").legacy
    svc.legacy_done("5", {"ok": True, "archive": "alt_client_x.tar.gz", "removed": ["/home/Scripts/full_backup_5.sh"]})
    h = svc.host("5")
    assert not h.legacy and not h.legacy_cleanup
    ev = [e for e in svc.store.events_after(0, ("cleanup_done",))]
    assert len(ev) == 1 and ev[0]["payload"]["ok"] is True
    assert svc.store.events_after(0, ("inventory_new",))


FAKE_CRONTAB = r"""#!/bin/bash
F="${FAKE_CRONTAB_FILE}"
case "$1" in
  -l) [ -f "$F" ] && cat "$F" || exit 1 ;;
  -) cat > "$F" ;;
esac
"""

FAKE_CURL = r"""#!/bin/bash
LOG="${FAKE_LOG_DIR}/curl.log"
out=""; url=""; prev=""; body=""
for a in "$@"; do
  [ "$prev" = "--data-binary" ] && { case "$a" in @*) body="$(cat "${a#@}")" ;; *) body="$a" ;; esac; }
  [ "$prev" = "-o" ] && out="$a"
  case "$a" in http*) url="$a" ;; esac
  prev="$a"
done
printf '%s %s\n' "$url" "$body" >> "$LOG"
case "$url" in
  */inventory) printf '{"cleanup_legacy":%s}' "${FAKE_CLEANUP:-false}" > "$out" ;;
  */script/*) printf '#!/bin/bash\necho script\n' > "$out" ;;
esac
exit 0
"""


def test_backup_script_cleans_legacy(svc, env):
    e, tmp = env
    (tmp / "bin" / "crontab").write_text(FAKE_CRONTAB)
    (tmp / "bin" / "curl").write_text(FAKE_CURL)
    old_sh = tmp / "Scripts" / "full_backup_5.sh"
    mk(old_sh, "#!/bin/sh\necho alt\n")
    rel_sh = tmp / "Scripts" / "full_backup_11.sh"
    mk(rel_sh, "#!/bin/sh\necho alt11\n")
    cronf = tmp / "crontab.txt"
    cronf.write_text(f"# m h dom mon dow\nMAILTO=root\n15 15 * * * sh {old_sh}\n21 21 * * * cd {rel_sh.parent}/ && sh full_backup_11.sh\n32 1 * * * /sbin/shutdown -r now\n")
    crond = tmp / "cron.d"
    mk(crond / "oldbackup", f"0 4 * * * root {old_sh} >/dev/null\n")
    mk(crond / "hai-backup-5", "0 3 * * * root /opt/backup/full_backup_5.sh\n")
    e.update(FAKE_CRONTAB_FILE=str(cronf), HAI_CRON_D=str(crond), HAI_RESCAN="true",
             HAI_RESCAN_DIRS="/nonexistent/*/")
    svc.config.update(lambda cfg: cfg["hosts"][0].update({"containers": [], "db_containers": []}))
    p = tmp / "b.sh"
    p.write_text(svc.render_script("5"))
    # 1. Lauf: nur melden
    r = subprocess.run(["bash", str(p)], env=e, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    inv = [json.loads(l.split(" ", 1)[1]) for l in (tmp / "logs" / "curl.log").read_text().splitlines() if "/inventory " in l]
    leg = inv[-1]["legacy"]
    assert {(x["source"], x["script"]) for x in leg} == {("crontab", str(old_sh)), ("crontab", str(rel_sh)),
                                                         ("/etc/cron.d/oldbackup", str(old_sh))}
    assert old_sh.exists() and "# deaktiviert" not in cronf.read_text()
    # 2. Lauf mit Freigabe
    e["FAKE_CLEANUP"] = "true"
    r = subprocess.run(["bash", str(p)], env=e, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not old_sh.exists() and not rel_sh.exists()
    ct = cronf.read_text()
    assert f"# deaktiviert (hAI.BackupServer): 15 15 * * * sh {old_sh}" in ct and "32 1 * * * /sbin/shutdown -r now\n" in ct
    assert "# deaktiviert" in (crond / "oldbackup").read_text()
    assert "# deaktiviert" not in (crond / "hai-backup-5").read_text()
    arch = list((Path(svc.cfg()["nas_base_path"]) / "highfish5").glob("alt_client_*.tar.gz"))
    assert len(arch) == 1
    with tarfile.open(arch[0]) as t:
        names = t.getnames()
    assert "./crontab_root.txt" in names and "./cron.d_oldbackup" in names and str(old_sh).lstrip("/") in names
    done = [l for l in (tmp / "logs" / "curl.log").read_text().splitlines() if "/legacy_done " in l]
    body = json.loads(done[-1].split(" ", 1)[1])
    assert body["ok"] is True and sorted(body["removed"]) == sorted([str(old_sh), str(rel_sh)])
    svc.legacy_done("5", body)                                   # Server versteht die Meldung
