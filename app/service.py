"""Geschaeftslogik (framework-frei, daher unabhaengig von FastAPI testbar)."""
import hashlib
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

import confstore as cs
import monitor
import script_generator as sg
import validation as v
from models import ContainerConfig, DbContainerConfig, HostConfig, PathConfig, Rules
from store import Store, now_iso, parse_iso

REPORT_STATUS = {"running", "ok", "warning", "error"}
LEGACY_SRC_RE = re.compile(r"^/etc/cron\.d/[A-Za-z0-9._-]{1,64}$")
LEGACY_SCRIPT_RE = re.compile(r"^/(?!.*\.\.)[A-Za-z0-9._/@+-]{1,200}$")


class NotFound(LookupError):
    pass


SLOT_MINUTES = 30


def stagger(schedule: str, index: int, step: int = SLOT_MINUTES) -> str:
    """Verschiebt Minute/Stunde eines Cron-Ausdrucks um index*step Minuten (innerhalb des Tages)."""
    f = schedule.split()
    if len(f) != 5 or not f[0].isdigit() or not f[1].isdigit() or index <= 0:
        return schedule
    t = (int(f[1]) * 60 + int(f[0]) + index * step) % 1440
    return " ".join([str(t % 60), str(t // 60)] + f[2:])


WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def next_run(schedule: str, now: datetime) -> Optional[datetime]:
    """Naechster Start fuer einfache Cron-Ausdruecke (Minute/Stunde fest, Wochentag * oder Liste)."""
    f = (schedule or "").split()
    if len(f) != 5 or not f[0].isdigit() or not f[1].isdigit() or f[2] != "*" or f[3] != "*":
        return None
    if f[4] == "*":
        days = set(range(7))
    else:
        try:
            days = {(int(d) - 1) % 7 for d in f[4].split(",")}   # Cron: 0/7 = So -> Python 6
        except ValueError:
            return None
    base = now.replace(hour=int(f[1]), minute=int(f[0]), second=0, microsecond=0)
    for add in range(8):
        cand = base + timedelta(days=add)
        if cand > now and cand.weekday() in days:
            return cand
    return None


def schedule_text(schedule: str) -> str:
    f = (schedule or "").split()
    if len(f) == 5 and f[0].isdigit() and f[1].isdigit() and f[2] == f[3] == "*":
        t = f"{int(f[1]):02d}:{int(f[0]):02d}"
        if f[4] == "*":
            return f"täglich {t}"
        try:
            return ", ".join(WEEKDAYS[(int(d) - 1) % 7] for d in f[4].split(",")) + f" {t}"
        except ValueError:
            pass
    return schedule or "–"


def age_text(iso: Optional[str], now: datetime) -> str:
    t = parse_iso(iso) if iso else None
    if not t:
        return "nie"
    h = (now - t).total_seconds() / 3600
    if h < 1:
        return "vor weniger als 1 h"
    if h < 48:
        return f"vor {int(h)} h"
    return f"vor {int(h // 24)} Tagen"


class Service:
    def __init__(self, config: cs.ConfigStore, store: Store, orchestrator_host: str,
                 cron_schedule: str = "0 3 * * *", enroll_token: str = "", generated_dir=None):
        self.config, self.store = config, store
        self.orchestrator_host = orchestrator_host
        self.cron_schedule = v.cron_schedule(cron_schedule)
        self.enroll_token = enroll_token
        self.generated_dir = Path(generated_dir) if generated_dir else None
        self.config.ensure_defaults()
        legacy = self.config.path.parent / "reports.json"
        if legacy.exists():
            self.store.import_legacy_reports(legacy)

    # ---- Lesen -----------------------------------------------------------
    def cfg(self) -> dict:
        return self.config.load()

    def host(self, host_id: str) -> HostConfig:
        h = cs.find_host(self.cfg(), host_id)
        if not h:
            raise NotFound(f"Host-ID {host_id} nicht konfiguriert")
        return h

    def verify_host_token(self, host_id: str, token: str) -> bool:
        h = cs.find_host(self.cfg(), host_id)
        return bool(h and token and h.host_token and secrets.compare_digest(h.host_token, token))

    # ---- Scripte ---------------------------------------------------------
    def render_script(self, host_id: str) -> str:
        return sg.render_backup_script(self.host(host_id), self.cfg(), self.orchestrator_host, self.schedule_for(host_id))

    def schedule_for(self, host_id: str, cfg: dict = None) -> str:
        """Eigener Zeitplan des Hosts oder ein gestaffeltes Zeitfenster aus dem Standard.

        Hosts ohne eigenen Zeitplan bekommen in Anmelde-Reihenfolge je SLOT_MINUTES
        Abstand, damit nicht alle gleichzeitig sichern (z. B. So 01:00, 01:30, 02:00 ...).
        """
        cfg = cfg if cfg is not None else self.cfg()
        plain, own = [], ""
        for h in cfg.get("hosts") or []:
            if str(h.get("host_id")) == host_id:
                own = h.get("cron_schedule") or ""
            if not h.get("cron_schedule"):
                plain.append(str(h.get("host_id")))
        if own:
            return own
        return stagger(self.cron_schedule, plain.index(host_id) if host_id in plain else len(plain))

    def regenerate(self, host_id: str) -> str:
        text = self.render_script(host_id)
        if self.generated_dir:
            self.generated_dir.mkdir(parents=True, exist_ok=True)
            p = self.generated_dir / f"full_backup_{host_id}.sh"
            p.write_text(text, encoding="utf-8")
            return str(p)
        return ""

    def render_bootstrap(self, host_id: str) -> str:
        return sg.render_bootstrap_script(self.host(host_id), self.orchestrator_host, self.cron_schedule)

    def render_enroll(self) -> str:
        return sg.render_enroll_script(self.orchestrator_host)

    # ---- Hosts verwalten ------------------------------------------------
    @staticmethod
    def parse_containers(raw: str) -> List[ContainerConfig]:
        out = []
        for line in (raw or "").splitlines():
            line = line.strip()
            if not line:
                continue
            parts = [p.strip() for p in line.split(";")]
            c = ContainerConfig(name=parts[0])
            for p in parts[1:]:
                if not p:
                    continue
                if p == "-image":
                    c.save_image = False
                elif not c.rules.add_token(p):
                    c.volume_paths.append(p)
            out.append(c)
        return out

    @staticmethod
    def parse_extra_paths(raw: str) -> List[PathConfig]:
        """Eine Zeile pro Pfad: /pfad;!ausschluss;~log/:90;#FHEMBackup/:2"""
        out = []
        for line in (raw or "").splitlines():
            parts = [p.strip() for p in line.strip().split(";") if p.strip()]
            if not parts:
                continue
            pc = PathConfig(path=parts[0])
            for tok in parts[1:]:
                if not pc.rules.add_token(tok):
                    raise v.ValidationError(f"Unbekannte Regel '{tok[:40]}' (erlaubt: !muster, ~ordner/:tage, #ordner/:anzahl)")
            out.append(pc)
        return out

    @staticmethod
    def format_containers(host: HostConfig) -> str:
        return "\n".join(";".join([c.name, *c.all_paths(), *c.rules.tokens(), *([] if c.save_image else ["-image"])])
                         for c in host.containers)

    @staticmethod
    def format_extra_paths(host: HostConfig) -> str:
        return "\n".join(";".join([p.path, *p.rules.tokens()]) for p in host.extra_paths)

    @staticmethod
    def parse_db_containers(raw: str) -> List[DbContainerConfig]:
        out = []
        for line in (raw or "").splitlines():
            line = line.strip()
            if line:
                parts = [p.strip() for p in line.split(";")]
                out.append(DbContainerConfig(name=parts[0], db_user=(parts[1] if len(parts) > 1 and parts[1] else "postgres")))
        return out

    def save_host(self, host: HostConfig, actor: str, create_only: bool = False) -> HostConfig:
        host.validate()

        def fn(cfg):
            exists = cs.find_host(cfg, host.host_id)
            if create_only and exists:
                raise v.ValidationError(f"Host-ID {host.host_id} existiert bereits.")
            if exists:   # Server-verwaltete Felder behalten
                host.host_token, host.fingerprint = exists.host_token, exists.fingerprint
                host.created_at, host.monitoring_paused = exists.created_at, exists.monitoring_paused
                host.inventory, host.inventory_at = exists.inventory, exists.inventory_at
                host.known_containers = exists.known_containers
                host.legacy, host.legacy_cleanup = exists.legacy, exists.legacy_cleanup
                host.platform, host.transport = exists.platform, exists.transport
            cs.upsert_host(cfg, host)
        self.config.update(fn)
        self.store.audit(actor, "host_save", host.host_id)
        return self.host(host.host_id)

    def set_paused(self, host_id: str, paused: bool, actor: str) -> None:
        def fn(cfg):
            for h in cfg.get("hosts") or []:
                if str(h.get("host_id")) == host_id:
                    h["monitoring_paused"] = bool(paused)
                    return True
            raise NotFound(f"Host-ID {host_id} nicht konfiguriert")
        self.config.update(fn)
        self.store.audit(actor, "monitoring_pause" if paused else "monitoring_resume", host_id)

    def delete_host(self, host_id: str, actor: str) -> None:
        if not self.config.update(lambda cfg: cs.delete_host(cfg, host_id)):
            raise NotFound(f"Host-ID {host_id} nicht konfiguriert")
        if self.generated_dir:
            (self.generated_dir / f"full_backup_{host_id}.sh").unlink(missing_ok=True)
        self.store.audit(actor, "host_delete", host_id, "nur Konfiguration; Backups und Client-Cron bleiben bestehen")

    def update_settings(self, form: dict, actor: str) -> None:
        mon = {
            "expected_interval_hours": v.number(form.get("expected_interval_hours"), "Intervall", 1, 744, 24),
            "grace_hours": v.number(form.get("grace_hours"), "Karenz", 0, 168, 4),
            "enroll_grace_hours": v.number(form.get("enroll_grace_hours"), "Einrichtungsfrist", 1, 744, 30),
            "max_run_hours": v.number(form.get("max_run_hours"), "Maximale Laufzeit", 1, 168, 12),
            "history_limit": int(v.number(form.get("history_limit"), "Historie", 10, 5000, 200)),
            "require_nas_mount": bool(form.get("require_nas_mount")),
            "nas_fstypes": v.fstypes(form.get("nas_fstypes", "")).strip(),
        }
        self.config.update(lambda cfg: cfg.__setitem__("monitoring", mon))
        self.store.audit(actor, "settings_update", "monitoring")

    # ---- Enrollment ------------------------------------------------------
    def enroll(self, payload: dict, update_config: bool = False, client_ip: str = "") -> dict:
        fpr = v.fingerprint(str(payload.get("fingerprint", "")))
        name = v.host_name(str(payload.get("host_name", "")))
        rejected = []
        containers = self._parse_payload_containers(payload.get("containers") or [], rejected)
        seen = self._seen_names(payload.get("seen_containers") or [], containers)
        dbs = []
        for d in payload.get("db_containers") or []:
            dbs.append(DbContainerConfig(name=v.container_name(d.get("name")), db_user=v.db_user(d.get("db_user") or "postgres")))
        extra = []
        for p in payload.get("extra_paths") or []:
            try:
                pc = PathConfig.from_dict(p)
                pc.path = v.extra_path(pc.path)
                if pc.path not in {e.path for e in extra}:
                    extra.append(pc)
            except (v.ValidationError, AttributeError, KeyError, TypeError):
                rejected.append(str(p.get("path", p) if isinstance(p, dict) else p)[:200])
        natives = []
        for k in payload.get("native_dbs") or []:
            try:
                natives.append(v.native_db(k))
            except v.ValidationError:
                rejected.append(str(k)[:50])
        inventory = self.clean_inventory(payload.get("inventory") or [])
        dest = ""
        ip = str(payload.get("ip_suffix", "")).strip()
        if not ip and re.fullmatch(r"192\.168\.\d{1,3}\.\d{1,3}", client_ip or ""):
            ip = client_ip.rsplit(".", 1)[1]          # z. B. Termux: IP-Ermittlung auf dem Geraet nicht moeglich
        platform = "termux" if payload.get("platform") == "termux" else ""
        transport = "upload" if payload.get("transport") == "upload" else ""
        if ip.isdigit() and 0 < int(ip) < 255:
            dest = v.host_name(f"{name}_{int(ip)}")
        mon_nas = self.cfg().get("nas_mount_default", "highfishNAS25")

        def fn(cfg):
            hosts = cfg.setdefault("hosts", [])
            for h in hosts:
                if h.get("fingerprint") == fpr:
                    changed = False
                    if inventory:
                        h["inventory"], h["inventory_at"] = inventory, now_iso()
                    if seen:
                        h["known_containers"] = sorted(set(h.get("known_containers") or []) | set(seen))
                    for k, val in (("platform", platform), ("transport", transport)):
                        if val:
                            h[k] = val
                        else:
                            h.pop(k, None)
                    if update_config:
                        h["host_name"] = name
                        h["containers"] = [c.to_dict() for c in containers]
                        h["db_containers"] = [{"name": d.name, "db_user": d.db_user} for d in dbs]
                        h["extra_paths"] = [p.to_dict() for p in extra]
                        h["native_dbs"] = natives
                        if dest and not h.get("dest_name"):
                            h["dest_name"] = dest
                        changed = True
                    return h["host_id"], h["host_token"], False, changed, h.get("cron_schedule") or ""
            taken = {str(h.get("host_id")) for h in hosts}
            base, hid, n = v.slug(name), v.slug(name), 2
            while hid in taken:
                hid = f"{base[:28]}-{n}"
                n += 1
            token = secrets.token_urlsafe(24)
            host = HostConfig(host_name=name, host_id=hid, nas_mount=mon_nas, containers=containers,
                              db_containers=dbs, extra_paths=extra, native_dbs=natives, dest_name=dest,
                              host_token=token, fingerprint=fpr, created_at=now_iso(),
                              inventory=inventory, inventory_at=now_iso() if inventory else "",
                              auto_add_containers=bool(payload.get("auto_add_containers", True)),
                              auto_update=bool(payload.get("auto_update", True)),
                              known_containers=sorted(seen),
                              platform=platform, transport=transport)
            hosts.append(host.validate().to_dict())
            return hid, token, True, True, ""
        hid, token, created, changed, own_cron = self.config.update(fn)
        self.store.audit("enroll", "host_enroll", hid, f"created={created} config_updated={changed} rejected={len(rejected)}")
        return {"host_id": hid, "host_token": token, "created": created, "config_updated": changed,
                "cron_schedule": own_cron or self.schedule_for(hid), "rejected_paths": rejected}

    @staticmethod
    def _parse_payload_containers(items, rejected: list) -> List[ContainerConfig]:
        out = []
        for c in items:
            try:
                paths = []
                for p in c.get("volume_paths") or []:
                    try:
                        paths.append(v.path(p))
                    except v.ValidationError:
                        rejected.append(str(p)[:200])
                try:
                    rules = Rules.from_dict(c)
                except v.ValidationError:
                    rules = Rules()
                    rejected.append(f"Regeln {c.get('name')}"[:200])
                out.append(ContainerConfig(name=v.container_name(c.get("name")), volume_paths=paths,
                                           rules=rules, save_image=bool(c.get("save_image", True))))
            except (v.ValidationError, AttributeError):
                rejected.append(str(c)[:200])
        return out

    @staticmethod
    def _seen_names(raw, containers) -> List[str]:
        names = {c.name for c in containers}
        for n in raw:
            try:
                names.add(v.container_name(n))
            except v.ValidationError:
                pass
        return sorted(names)

    def submit_inventory(self, host_id: str, payload: dict) -> dict:
        """Nachscan eines Clients: Inventar aktualisieren, neue Container ggf. automatisch aufnehmen."""
        rejected: list = []
        found = self._parse_payload_containers(payload.get("containers") or [], rejected)
        docker = bool(payload.get("docker", bool(found)))
        pg_names = set()
        for n in payload.get("postgres_containers") or []:
            try:
                pg_names.add(v.container_name(n))
            except v.ValidationError:
                pass
        inventory = self.clean_inventory(payload.get("inventory") or [])
        legacy = self.clean_legacy(payload.get("legacy"))
        result = {}

        def fn(cfg):
            for h in cfg.get("hosts") or []:
                if str(h.get("host_id")) != host_id:
                    continue
                host = HostConfig.from_dict(h)
                configured = {c.name for c in host.containers} | {d.name for d in host.db_containers}
                known = set(host.known_containers) | configured
                seen = {c.name for c in found}
                new = [c for c in found if c.name not in known]
                added = []
                if host.auto_add_containers:
                    for c in new:
                        host.containers.append(c)
                        added.append(c.name)
                        if c.name in pg_names and c.name not in {d.name for d in host.db_containers}:
                            host.db_containers.append(DbContainerConfig(name=c.name))
                gone = sorted(n for n in configured if docker and n not in seen)
                before = {it["path"] for it in host.inventory} | {p.path for p in host.extra_paths}
                new_paths = [it["path"] for it in inventory if it["path"] not in before]
                for it in inventory:
                    it["new"] = it["path"] in new_paths
                if inventory or not docker:
                    host.inventory, host.inventory_at = inventory, now_iso()
                host.known_containers = sorted(known | seen)
                new_legacy = []
                if legacy is not None:
                    old_l = {(x.get("source"), x.get("cron")) for x in host.legacy}
                    new_legacy = [x["cron"] for x in legacy if (x["source"], x["cron"]) not in old_l]
                    host.legacy = legacy
                    if not legacy:
                        host.legacy_cleanup = False
                cs.upsert_host(cfg, host.validate())
                result.update(host_name=host.host_name, added_containers=added,
                              new_containers=[c.name for c in new if c.name not in added],
                              new_paths=new_paths, gone_containers=gone, rejected=rejected,
                              legacy=new_legacy, cleanup_legacy=bool(host.legacy_cleanup and host.legacy))
                return True
            raise NotFound(f"Host-ID {host_id} nicht konfiguriert")
        self.config.update(fn)
        changes = {k: result[k] for k in ("added_containers", "new_containers", "new_paths", "gone_containers", "legacy")}
        if any(changes.values()):
            digest = hashlib.sha256(json.dumps(changes, sort_keys=True).encode()).hexdigest()[:40]
            self.store.add_event("inventory_new", host_id, f"inv-{host_id}-{digest}"[:64],
                                 dict(changes, host_name=result["host_name"]))
            self.store.audit("host", "inventory_update", host_id,
                             f"neu={len(result['new_containers'])} aufgenommen={len(result['added_containers'])} "
                             f"pfade={len(result['new_paths'])} weg={len(result['gone_containers'])}")
        return result

    # ---- Alte Backup-Scripte/Cronjobs auf Clients ------------------------
    @staticmethod
    def clean_legacy(items) -> Optional[List[dict]]:
        """None = Client hat nichts gemeldet (aeltere Scriptversion) -> Bestand behalten."""
        if items is None or not isinstance(items, list):
            return None
        out, seen = [], set()
        for it in items[:50]:
            if not isinstance(it, dict):
                continue
            src = str(it.get("source") or "")
            cron = "".join(ch for ch in str(it.get("cron") or "") if ch.isprintable()).strip()[:300]
            script = str(it.get("script") or "")
            if not cron or not (src == "crontab" or LEGACY_SRC_RE.match(src)):
                continue
            if script and not LEGACY_SCRIPT_RE.match(script):
                script = ""
            if (src, cron) in seen:
                continue
            seen.add((src, cron))
            out.append({"source": src, "cron": cron, "script": script})
        return out

    def set_legacy_cleanup(self, host_id: str, on: bool, actor: str) -> None:
        def fn(cfg):
            for h in cfg.get("hosts") or []:
                if str(h.get("host_id")) == host_id:
                    if on and not h.get("legacy"):
                        raise v.ValidationError("Für diesen Host sind keine alten Scripte gemeldet.")
                    if on:
                        h["legacy_cleanup"] = True
                    else:
                        h.pop("legacy_cleanup", None)
                    return True
            raise NotFound(f"Host-ID {host_id} nicht konfiguriert")
        self.config.update(fn)
        self.store.audit(actor, "legacy_cleanup_on" if on else "legacy_cleanup_off", host_id)

    def legacy_done(self, host_id: str, payload: dict) -> dict:
        """Client meldet: alte Scripte gesichert und entfernt."""
        archive = str(payload.get("archive") or "")[:200]
        removed = [str(x)[:200] for x in (payload.get("removed") or [])[:50]]
        ok = bool(payload.get("ok"))
        name = {}

        def fn(cfg):
            for h in cfg.get("hosts") or []:
                if str(h.get("host_id")) == host_id:
                    name["n"] = h.get("host_name", host_id)
                    if ok:
                        h.pop("legacy_cleanup", None)
                        h.pop("legacy", None)
                    return True
            raise NotFound(f"Host-ID {host_id} nicht konfiguriert")
        self.config.update(fn)
        self.store.audit(f"host:{host_id}", "legacy_cleanup_done" if ok else "legacy_cleanup_failed", host_id,
                         f"archiv={archive} entfernt={len(removed)}")
        key = hashlib.sha256(f"{host_id}|{archive}|{ok}".encode()).hexdigest()[:40]
        self.store.add_event("cleanup_done", host_id, f"lc-{key}", {
            "host_name": name.get("n", host_id), "ok": ok, "archive": archive, "removed": removed})
        return {"status": "ok"}

    @staticmethod
    def clean_inventory(items) -> List[dict]:
        """Scan-Ergebnis eines Hosts: nur gueltige Pfade, begrenzte Felder, max. 300 Eintraege."""
        out, seen = [], set()
        for it in list(items)[:300]:
            try:
                path = v.extra_path(str(it.get("path", "")))
            except (v.ValidationError, AttributeError):
                continue
            if path in seen:
                continue
            seen.add(path)
            kind = str(it.get("kind", "sonstiges"))
            note = str(it.get("note", ""))[:120]
            out.append({
                "path": path,
                "kind": kind if kind in v.INVENTORY_KINDS else "sonstiges",
                "size_kb": int(v.number(it.get("size_kb"), "Groesse", 0, 10 ** 12, 0) or 0),
                "recommended": bool(it.get("recommended", False)),
                "note": "".join(ch for ch in note if ch.isprintable()),
            })
        return out

    def apply_inventory(self, host_id: str, selected: List[str], actor: str) -> HostConfig:
        """Uebernimmt angehakte Inventar-Pfade als Zusatzpfade; vorhandene Regeln bleiben erhalten."""
        host = self.host(host_id)
        known = {it["path"] for it in host.inventory}
        chosen = [v.extra_path(p) for p in selected if p in known]
        existing = {p.path: p for p in host.extra_paths}
        keep = [p for p in host.extra_paths if p.path not in known]     # manuell angelegte Pfade bleiben
        for p in chosen:
            keep.append(existing.get(p) or PathConfig(path=p))
        host.extra_paths = keep
        self.save_host(host, actor)
        self.store.audit(actor, "inventory_apply", host_id, f"{len(chosen)} Pfade")
        return self.host(host_id)

    # ---- Monitoring ------------------------------------------------------
    @staticmethod
    def clean_report(p: dict) -> dict:
        if not isinstance(p, dict):
            raise v.ValidationError("Report muss ein JSON-Objekt sein")
        status = str(p.get("status", "")).lower()
        if status not in REPORT_STATUS:
            raise v.ValidationError("status muss running, ok, warning oder error sein")
        rid = p.get("run_id") or f"auto-{time.time_ns()}"
        started = p.get("started_at")
        return {
            "run_id": v.run_id(str(rid)), "status": status,
            "exit_code": int(v.number(p.get("exit_code"), "exit_code", -255, 255, 0)),
            "duration_seconds": v.number(p.get("duration_seconds"), "duration_seconds", 0, 1e7, 0),
            "size_bytes": int(v.number(p.get("size_bytes"), "size_bytes", 0, 1e15, 0)),
            "warnings": int(v.number(p.get("warnings"), "warnings", 0, 100000, 0)),
            "started_at": started if parse_iso(started) else None,
            "message": str(p.get("message", ""))[:2000],
        }

    def submit_report(self, host_id: str, payload: dict) -> dict:
        host = self.host(host_id)
        data = self.clean_report(payload)
        limit = int(cs.monitoring(self.cfg())["history_limit"])
        try:
            run, new_error = self.store.upsert_run(host_id, data, history_limit=limit, host_name=host.host_name)
        except ValueError as e:
            raise v.ValidationError(str(e))
        return {"run": run, "new_error": new_error}

    def overview(self, now: Optional[datetime] = None) -> List[dict]:
        cfg = self.cfg()
        mon = cs.monitoring(cfg)
        latest = self.store.latest_per_host()
        out = []
        for h in cs.get_hosts(cfg):
            last = latest.get(h.host_id)
            st = monitor.compute_state(h, last, mon, now)
            ok = self.store.last_success(h.host_id)
            out.append({"host": h.public_dict(), "host_obj": h, "last": last,
                        "last_success_at": ok["first_seen_at"] if ok else None,
                        "label": monitor.STATE_LABELS[st["state"]], "pill": monitor.pill_class(st["state"]), **st})
        return out

    def status(self, now: Optional[datetime] = None) -> dict:
        rows = self.overview(now)
        counts = {}
        for r in rows:
            counts[r["state"]] = counts.get(r["state"], 0) + 1
        slim = [{k: r[k] for k in ("state", "label", "overdue", "detail", "interval_hours", "last", "last_success_at")}
                | {"host_id": r["host"]["host_id"], "host_name": r["host"]["host_name"],
                   "paused": r["host"]["monitoring_paused"]} for r in rows]
        return {"generated_at": now_iso(), "counts": counts, "hosts": slim}

    def digest(self, hours: float = 24, now: Optional[datetime] = None) -> dict:
        st = self.status(now)
        since = (now or datetime.now(timezone.utc)) - timedelta(hours=hours)
        runs = [r for r in self.store.list_runs(limit=500) if (parse_iso(r["first_seen_at"]) or since) >= since]
        st["runs_in_window"] = len(runs)
        st["attention"] = [h for h in st["hosts"] if h["state"] in ("error", "overdue", "no_report", "unknown", "warning")]
        st["hours"] = hours
        return st


    def board(self, now: Optional[datetime] = None) -> dict:
        """Daten fuer die Geraete-Uebersicht: Zustand, letzter Lauf, naechster Lauf, Verlauf."""
        now = now or datetime.now(timezone.utc)
        local = now.astimezone()
        cfg = self.cfg()
        cards, total, upcoming = [], 0, None
        for r in self.overview(now):
            h = r["host_obj"]
            sch = self.schedule_for(h.host_id, cfg)
            nxt = next_run(sch, local)
            ok = self.store.last_success(h.host_id)
            size = int((ok or {}).get("size_bytes") or 0)
            total += size
            if nxt and not h.monitoring_paused and (upcoming is None or nxt < upcoming[0]):
                upcoming = (nxt, h.host_name)
            cards.append(r | {
                "schedule": sch, "schedule_text": schedule_text(sch),
                "next_text": f"{WEEKDAYS[nxt.weekday()]} {nxt:%d.%m. %H:%M}" if nxt else "–",
                "success_age": age_text(r.get("last_success_at"), now),
                "size": size, "dest": h.dest_name or h.host_name,
                "platform": "Termux" if h.platform == "termux" else "Linux",
                "recent": list(reversed(self.store.list_runs(h.host_id, 8))),
            })
        order = {"error": 0, "overdue": 1, "unknown": 2, "no_report": 3, "warning": 4, "running": 5, "ok": 6, "paused": 7}
        cards.sort(key=lambda c: (order.get(c["state"], 5), c["host"]["host_name"].lower()))
        counts = {}
        for c in cards:
            counts[c["state"]] = counts.get(c["state"], 0) + 1
        return {"cards": cards, "counts": counts, "total_size": total,
                "upcoming": f"{WEEKDAYS[upcoming[0].weekday()]} {upcoming[0]:%d.%m. %H:%M} · {upcoming[1]}" if upcoming else "–",
                "attention": sum(1 for c in cards if c["state"] in ("error", "overdue", "unknown", "no_report", "warning"))}

    # ---- Aufraeumen auf dem Backup-Ziel ------------------------------------
    def dest_names(self) -> List[str]:
        return [h.dest_name or h.host_name for h in cs.get_hosts(self.cfg())]

    def cleanup_overview(self, cleaner, sizes: bool = True) -> dict:
        hosts = cs.get_hosts(self.cfg())
        return {
            "available": bool(cleaner and cleaner.available()),
            "items": cleaner.plan(self.dest_names(), sizes=sizes) if cleaner and cleaner.available() else [],
            "legacy": [{"host_id": h.host_id, "host_name": h.host_name, "items": h.legacy,
                        "cleanup": h.legacy_cleanup} for h in hosts if h.legacy],
        }

    def cleanup_apply(self, cleaner, ids: List[str], actor: str) -> List[dict]:
        if not cleaner or not cleaner.available():
            raise v.ValidationError("Backup-Ziel ist im Server nicht eingehängt (BACKUP_ROOT).")
        ids = [str(i) for i in ids if re.fullmatch(r"[0-9a-f]{12}", str(i))]
        if not ids:
            raise v.ValidationError("Nichts ausgewählt.")
        res = cleaner.apply(ids, self.dest_names())
        for r in res:
            self.store.audit(actor, f"cleanup_{r['action']}" + ("" if r["ok"] else "_failed"), r["path"],
                             r.get("target") or r.get("error", ""))
        return res

    # ---- Upload (Geraete ohne eingehaengte Freigabe, z. B. Termux) ---------
    def upload_dest(self, cleaner, host_id: str) -> Path:
        host = self.host(host_id)
        if host.transport != "upload":
            raise v.ValidationError("Dieser Host sichert auf die eingehaengte Freigabe, nicht per Upload.")
        if not cleaner or not cleaner.available():
            raise v.ValidationError("Backup-Ziel ist im Server nicht eingehaengt (BACKUP_ROOT).")
        d = cleaner.root / (host.dest_name or host.host_name)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def receive_upload(self, cleaner, host_id: str, bundle: Path, failed: bool) -> dict:
        """bundle = unkomprimiertes tar mit dem Inhalt von current/ (Archive, system/, paths_map.txt ...)."""
        import shutil
        import tarfile
        dest = self.upload_dest(cleaner, host_id)
        part = dest / ".current.part"
        shutil.rmtree(part, ignore_errors=True)
        part.mkdir()
        try:
            with tarfile.open(bundle, "r:") as t:
                t.extractall(part, filter="data")      # keine absoluten Pfade, kein "..", keine Geraete
        except (tarfile.TarError, OSError) as e:
            shutil.rmtree(part, ignore_errors=True)
            raise v.ValidationError(f"Archiv unbrauchbar: {str(e)[:120]}")
        moved = []
        for f in sorted(part.glob("alt_client_*.tar.gz")):   # gesicherte Alt-Scripte bleiben dauerhaft liegen
            if not (dest / f.name).exists():
                os.replace(f, dest / f.name)
                moved.append(f.name)
        cur, prev = dest / "current", dest / "previous"
        shutil.rmtree(prev, ignore_errors=True)
        if cur.exists():
            os.replace(cur, prev)
        os.replace(part, cur)
        if not failed:
            shutil.rmtree(prev, ignore_errors=True)
        size = sum(p.stat().st_size for p in cur.rglob("*") if p.is_file())
        self.store.audit(f"host:{host_id}", "upload", host_id, f"bytes={size} alt={len(moved)} failed={failed}")
        return {"status": "ok", "size_bytes": size, "dest": dest.name, "moved": moved}
