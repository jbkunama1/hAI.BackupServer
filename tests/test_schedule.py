import re
import subprocess

from service import Service, stagger


def test_stagger():
    assert stagger("0 1 * * 0", 0) == "0 1 * * 0"
    assert stagger("0 1 * * 0", 1) == "30 1 * * 0"
    assert stagger("0 1 * * 0", 3) == "30 2 * * 0"
    assert stagger("*/5 * * * *", 2) == "*/5 * * * *"      # nicht numerisch: unveraendert


def _hosts(svc, extra):
    svc.config.update(lambda cfg: cfg["hosts"].extend(extra))


def test_schedule_for_staggers_and_respects_own(svc):
    svc.cron_schedule = "0 1 * * 0"
    _hosts(svc, [{"host_name": "b", "host_id": "b", "nas_mount": "highfishNAS25", "cron_schedule": "15 4 * * 6"},
                 {"host_name": "c", "host_id": "c", "nas_mount": "highfishNAS25"}])
    assert svc.schedule_for("5") == "0 1 * * 0"
    assert svc.schedule_for("b") == "15 4 * * 6"              # eigener Zeitplan hat Vorrang
    assert svc.schedule_for("c") == "30 1 * * 0"              # zweiter Host ohne eigenen Plan
    assert "CRON_SCHEDULE='30 1 * * 0'" in svc.render_script("c")


def test_cron_sync_rewrites_termux_crontab(svc, tmp_path):
    svc.cron_schedule = "0 1 * * 0"
    text = svc.render_script("5")
    func = re.search(r"^cron_sync\(\) \{.*?^\}", text, re.S | re.M).group(0)
    tab = tmp_path / "tab"
    script = "/data/x/opt/hai-backup/full_backup_5.sh"
    tab.write_text(f"0 4 * * 0 bash $HOME/auto_update.sh\n0 3 * * * bash {script} >> /log/x.log 2>&1\n")
    fake = tmp_path / "crontab"
    fake.write_text(f'#!/bin/bash\nif [ "$1" = "-l" ]; then cat {tab}; else cat > {tab}.new && mv {tab}.new {tab}; fi\n')
    fake.chmod(0o755)
    sh = (f'PATH={tmp_path}:$PATH; CRON_SCHEDULE="0 1 * * 0"; PLATFORM=termux; SCRIPT_PATH={script}; '
          f'HOST_ID=5; log() {{ echo "$*"; }}\n{func}\ncron_sync; cron_sync')
    r = subprocess.run(["bash", "-c", sh], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert r.stdout.count("Zeitplan geaendert") == 1          # zweiter Aufruf aendert nichts mehr
    lines = tab.read_text().splitlines()
    assert lines[0] == "0 4 * * 0 bash $HOME/auto_update.sh"  # fremde Zeile unveraendert
    assert lines[1] == f"0 1 * * 0 bash {script} >> /log/x.log 2>&1"


def test_next_run_and_text():
    from datetime import datetime
    from service import next_run, schedule_text
    fri = datetime(2027, 1, 1, 12, 0)                          # Freitag
    assert next_run("0 1 * * 0", fri) == datetime(2027, 1, 3, 1, 0)
    assert next_run("30 2 * * *", fri) == datetime(2027, 1, 2, 2, 30)
    assert next_run("*/5 * * * *", fri) is None
    assert schedule_text("30 1 * * 0") == "So 01:30" and schedule_text("0 3 * * *") == "täglich 03:00"
