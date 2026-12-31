import io
import json
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

from cleanup import Cleanup
from test_scripts import env  # noqa: F401  (Fixture)


def make_bundle(path: Path, files: dict, extra=None):
    with tarfile.open(path, "w") as t:
        for name, data in files.items():
            b = data.encode()
            ti = tarfile.TarInfo(name)
            ti.size = len(b)
            t.addfile(ti, io.BytesIO(b))
        for ti, data in (extra or []):
            t.addfile(ti, io.BytesIO(data) if data is not None else None)


def termux_host(svc):
    svc.config.update(lambda cfg: cfg["hosts"][0].update(
        {"containers": [], "db_containers": [], "platform": "termux", "transport": "upload",
         "dest_name": "termux-LE2113_18"}))


def test_receive_upload_swaps_and_keeps_alt_client(svc, tmp_path):
    root = Path(svc.cfg()["nas_base_path"])
    root.mkdir(parents=True)
    c = Cleanup(root)
    with pytest.raises(Exception):
        svc.upload_dest(c, "5")                                # Host sichert noch auf die Freigabe
    termux_host(svc)
    b = tmp_path / "b.tar"
    make_bundle(b, {"./files/home.tar.gz": "A", "./system/system.txt": "S", "./alt_client_2026.tar.gz": "X"})
    r = svc.receive_upload(c, "5", b, failed=False)
    dest = root / "termux-LE2113_18"
    assert r["dest"] == dest.name and (dest / "current" / "files" / "home.tar.gz").read_text() == "A"
    assert (dest / "alt_client_2026.tar.gz").exists() and not (dest / "current" / "alt_client_2026.tar.gz").exists()
    # fehlerhafter Lauf: alter Stand bleibt als previous
    make_bundle(b, {"./files/home.tar.gz": "B"})
    svc.receive_upload(c, "5", b, failed=True)
    assert (dest / "current" / "files" / "home.tar.gz").read_text() == "B"
    assert (dest / "previous" / "files" / "home.tar.gz").read_text() == "A"
    make_bundle(b, {"./files/home.tar.gz": "C"})
    svc.receive_upload(c, "5", b, failed=False)
    assert not (dest / "previous").exists()
    # boeswillige Archive werden abgelehnt, current bleibt unberuehrt
    evil = tarfile.TarInfo("../../evil.txt")
    evil.size = 1
    make_bundle(b, {}, [(evil, b"x")])
    with pytest.raises(Exception):
        svc.receive_upload(c, "5", b, failed=False)
    assert not (root.parent / "evil.txt").exists() and (dest / "current" / "files" / "home.tar.gz").read_text() == "C"
    assert not (dest / ".current.part").exists()


def test_enroll_termux_payload_and_ip_fallback(svc, env, monkeypatch):
    import validation
    monkeypatch.setattr(validation, "EXTRA_FORBIDDEN_TOP", {"proc", "sys", "dev", "run"})   # tmp_path liegt unter /tmp
    e, tmp = env
    home, prefix = tmp / "home", tmp / "usr"
    for d in ["llm_models/m", "scripts"]:
        (home / d).mkdir(parents=True)
    (home / "start.sh").write_text("echo")
    (home / ".hostname").write_text("highfishTERMUX18\n")
    (prefix / "etc").mkdir(parents=True)
    (prefix / "var" / "service" / "crond").mkdir(parents=True)
    s = tmp / "enroll.sh"
    s.write_text(svc.render_enroll())
    e.update(HAI_FORCE_TERMUX="1", HOME=str(home), PREFIX=str(prefix))
    e.pop("HAI_SKIP_ROOT_CHECK")
    r = subprocess.run(["bash", str(s), "--dry-run"], env=e, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    payload = json.loads([l for l in r.stdout.splitlines() if l.startswith("{")][0])
    assert payload["host_name"] == "highfishTERMUX18"
    assert payload["platform"] == "termux" and payload["transport"] == "upload" and payload["containers"] == []
    paths = {p["path"]: p for p in payload["extra_paths"]}
    assert set(paths) == {str(home), str(prefix / "etc"), str(prefix / "var" / "service")}
    assert "llm_models/" in paths[str(home)]["excludes"] and "*.log" in paths[str(home)]["excludes"]
    assert "Erkenne Container" not in r.stdout
    payload["ip_suffix"] = ""
    res = svc.enroll(payload, client_ip="192.168.178.18")
    h = svc.host(res["host_id"])
    assert h.platform == "termux" and h.transport == "upload" and h.dest_name == "highfishTERMUX18_18"
    text = svc.render_script(res["host_id"])
    assert "TRANSPORT=upload" in text and "/var/lib/hai-backup}" in text and "PREFIX" in text


FAKE_CURL_UPLOAD = r"""#!/bin/bash
LOG="${FAKE_LOG_DIR}/curl.log"
out=""; url=""; prev=""; up=""
for a in "$@"; do
  [ "$prev" = "-o" ] && out="$a"
  [ "$prev" = "-T" ] && up="$a"
  [ "$prev" = "--data-binary" ] && case "$a" in @*) [ -f "${a#@}" ] && { cat "${a#@}"; echo; } >> "$LOG" ;; esac
  case "$a" in http*) url="$a" ;; esac
  prev="$a"
done
case "$url" in
  */upload) [ -n "$up" ] && cp "$up" "${FAKE_LOG_DIR}/upload.tar"; echo '{"status":"ok"}' ;;
  */script/*) printf '#!/bin/bash\necho script\n' > "$out" ;;
esac
exit 0
"""


def test_backup_script_uploads_instead_of_mount(svc, env, monkeypatch):
    import validation
    monkeypatch.setattr(validation, "EXTRA_FORBIDDEN_TOP", {"proc", "sys", "dev", "run"})
    e, tmp = env
    (tmp / "bin" / "curl").write_text(FAKE_CURL_UPLOAD)
    home = tmp / "home"
    (home / "llm_models").mkdir(parents=True)
    (home / "llm_models" / "big.gguf").write_text("x" * 100)
    (home / "start.sh").write_text("echo start")
    (home / "x.log").write_text("log")
    termux_host(svc)
    svc.config.update(lambda cfg: cfg["hosts"][0].update({"extra_paths": [
        {"path": str(home), "excludes": ["llm_models/", "*.log"]}]}))
    e["FAKE_MOUNT_TARGET"] = "/"                                 # kein Mount - darf keine Rolle spielen
    e.update(HOME=str(home), PREFIX=str(tmp / "usr"))
    p = tmp / "b.sh"
    p.write_text(svc.render_script("5"))
    r = subprocess.run(["bash", str(p)], env=e, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Upload ok" in r.stdout
    with tarfile.open(tmp / "logs" / "upload.tar") as t:
        names = t.getnames()
        assert "./system/system.txt" in names and "./paths_map.txt" in names
        home_arch = [n for n in names if n.endswith(".tar.gz") and "home" in n][0]
        inner = tarfile.open(fileobj=t.extractfile(home_arch))
        inner_names = inner.getnames()
    assert "./start.sh" in inner_names and not [n for n in inner_names if "llm_models" in n or n.endswith(".log")]
    assert not (Path(svc.cfg()["nas_base_path"]) / "termux-LE2113_18").exists()   # nichts auf "NAS" geschrieben
