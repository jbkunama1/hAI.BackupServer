"""Datenmodelle fuer hAI.BackupServer (leichtgewichtig, ohne ORM)."""
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import validation as v


@dataclass
class Rules:
    """Filterregeln fuer einen gesicherten Pfad bzw. alle Pfade eines Containers.

    excludes: rsync-Muster (Textform '!muster')
    max_days: (unterordner/, tage)   -> nur Dateien der letzten N Tage (Textform '~log/:90')
    keep_newest: (unterordner/, n)   -> nur die N neuesten Dateien (Textform '#FHEMBackup/:2')
    """
    excludes: List[str] = field(default_factory=list)
    max_days: List[Tuple[str, int]] = field(default_factory=list)
    keep_newest: List[Tuple[str, int]] = field(default_factory=list)

    def empty(self) -> bool:
        return not (self.excludes or self.max_days or self.keep_newest)

    def to_dict(self) -> dict:
        d = {}
        if self.excludes:
            d["excludes"] = list(self.excludes)
        if self.max_days:
            d["max_days"] = [f"{p}:{n}" for p, n in self.max_days]
        if self.keep_newest:
            d["keep_newest"] = [f"{p}:{n}" for p, n in self.keep_newest]
        return d

    @staticmethod
    def from_dict(d: dict) -> "Rules":
        return Rules(
            excludes=[v.exclude(e) for e in d.get("excludes") or []],
            max_days=[v.subdir_days(s) for s in d.get("max_days") or []],
            keep_newest=[v.subdir_keep(s) for s in d.get("keep_newest") or []],
        )

    def tokens(self) -> List[str]:
        return ([f"!{e}" for e in self.excludes] + [f"~{p}:{n}" for p, n in self.max_days]
                + [f"#{p}:{n}" for p, n in self.keep_newest])

    def add_token(self, tok: str) -> bool:
        """Nimmt '!x', '~x:N' oder '#x:N' auf; gibt False zurueck, wenn tok kein Regel-Token ist."""
        if tok.startswith("!"):
            self.excludes.append(v.exclude(tok[1:]))
        elif tok.startswith("~"):
            self.max_days.append(v.subdir_days(tok[1:]))
        elif tok.startswith("#"):
            self.keep_newest.append(v.subdir_keep(tok[1:]))
        else:
            return False
        return True

    def validate(self) -> None:
        self.excludes = [v.exclude(e) for e in self.excludes]
        self.max_days = [v.subdir_days(f"{p}:{n}") for p, n in self.max_days]
        self.keep_newest = [v.subdir_keep(f"{p}:{n}") for p, n in self.keep_newest]


@dataclass
class ContainerConfig:
    name: str
    volume_source_path: Optional[str] = None      # Altformat (ein Pfad)
    volume_paths: List[str] = field(default_factory=list)
    rules: Rules = field(default_factory=Rules)
    save_image: bool = True

    def all_paths(self) -> List[str]:
        seen, out = set(), []
        for p in ([self.volume_source_path] if self.volume_source_path else []) + list(self.volume_paths):
            if p and p not in seen:
                seen.add(p)
                out.append(p)
        return out

    def to_dict(self) -> dict:
        """Alt-Hosts bleiben im alten Format (nur name + volume_source_path) lesbar."""
        d = {"name": self.name}
        if self.volume_source_path:
            d["volume_source_path"] = self.volume_source_path
        if self.volume_paths:
            d["volume_paths"] = list(self.volume_paths)
        d.update(self.rules.to_dict())
        if not self.save_image:
            d["save_image"] = False
        return d

    @staticmethod
    def from_dict(d: dict) -> "ContainerConfig":
        return ContainerConfig(
            name=d["name"],
            volume_source_path=d.get("volume_source_path") or None,
            volume_paths=list(d.get("volume_paths") or []),
            rules=Rules.from_dict(d),
            save_image=bool(d.get("save_image", True)),
        )


@dataclass
class PathConfig:
    """Zusatzpfad ohne Container-Bezug (z. B. /etc, /opt/fhem, /root/.openclaw)."""
    path: str
    rules: Rules = field(default_factory=Rules)

    def to_dict(self) -> dict:
        return {"path": self.path, **self.rules.to_dict()}

    @staticmethod
    def from_dict(d) -> "PathConfig":
        if isinstance(d, str):
            return PathConfig(path=d)
        return PathConfig(path=d["path"], rules=Rules.from_dict(d))


@dataclass
class DbContainerConfig:
    name: str
    db_user: str = "postgres"

    @staticmethod
    def from_dict(d: dict) -> "DbContainerConfig":
        return DbContainerConfig(name=d["name"], db_user=d.get("db_user") or "postgres")


@dataclass
class HostConfig:
    host_name: str
    host_id: str
    nas_mount: str
    containers: List[ContainerConfig] = field(default_factory=list)
    db_containers: List[DbContainerConfig] = field(default_factory=list)
    extra_paths: List[PathConfig] = field(default_factory=list)
    native_dbs: List[str] = field(default_factory=list)
    cron_schedule: str = ""                       # leer = globaler Standard
    dest_name: str = ""                           # Zielordner auf dem NAS; leer = host_name
    host_token: str = ""
    fingerprint: str = ""
    created_at: str = ""
    expected_interval_hours: Optional[float] = None
    monitoring_paused: bool = False
    auto_update: bool = False
    inventory: List[dict] = field(default_factory=list)
    inventory_at: str = ""
    auto_add_containers: bool = False            # neue Container beim Nachscannen automatisch sichern
    known_containers: List[str] = field(default_factory=list)   # schon gesehene Container (auch abgewaehlte)
    legacy: List[dict] = field(default_factory=list)   # alte Backup-Cronjobs/Scripte auf dem Client (Nachscan)
    legacy_cleanup: bool = False                       # beim naechsten Lauf sichern und entfernen
    platform: str = ""                                 # "" = Linux, "termux" = Android/Termux ohne root
    transport: str = ""                                # "" = Freigabe eingehaengt, "upload" = per HTTP zum Server

    @property
    def uses_docker(self) -> bool:
        return bool(self.containers or self.db_containers)

    def to_dict(self):
        d = {
            "host_name": self.host_name,
            "host_id": self.host_id,
            "nas_mount": self.nas_mount,
            "containers": [c.to_dict() for c in self.containers],
            "db_containers": [{"name": d.name, "db_user": d.db_user} for d in self.db_containers],
            "host_token": self.host_token,
            "fingerprint": self.fingerprint,
            "created_at": self.created_at,
            "expected_interval_hours": self.expected_interval_hours,
            "monitoring_paused": self.monitoring_paused,
            "auto_update": self.auto_update,
        }
        # Neue Felder nur schreiben, wenn gesetzt (Alt-Hosts bleiben im alten Format)
        if self.extra_paths:
            d["extra_paths"] = [p.to_dict() for p in self.extra_paths]
        if self.native_dbs:
            d["native_dbs"] = list(self.native_dbs)
        if self.cron_schedule:
            d["cron_schedule"] = self.cron_schedule
        if self.dest_name:
            d["dest_name"] = self.dest_name
        if self.inventory:
            d["inventory"] = list(self.inventory)
            d["inventory_at"] = self.inventory_at
        if self.auto_add_containers:
            d["auto_add_containers"] = True
        if self.known_containers:
            d["known_containers"] = list(self.known_containers)
        if self.legacy:
            d["legacy"] = list(self.legacy)
        if self.legacy_cleanup:
            d["legacy_cleanup"] = True
        if self.platform:
            d["platform"] = self.platform
        if self.transport:
            d["transport"] = self.transport
        return d

    def public_dict(self):
        d = self.to_dict()
        d.pop("host_token", None)
        d.pop("fingerprint", None)
        return d

    @staticmethod
    def from_dict(data: dict) -> "HostConfig":
        return HostConfig(
            host_name=data["host_name"],
            host_id=str(data["host_id"]),
            nas_mount=data.get("nas_mount", "highfishNAS25"),
            containers=[ContainerConfig.from_dict(c) for c in data.get("containers") or []],
            db_containers=[DbContainerConfig.from_dict(d) for d in data.get("db_containers") or []],
            extra_paths=[PathConfig.from_dict(p) for p in data.get("extra_paths") or []],
            native_dbs=list(data.get("native_dbs") or []),
            cron_schedule=data.get("cron_schedule") or "",
            dest_name=data.get("dest_name") or "",
            host_token=data.get("host_token") or "",
            fingerprint=data.get("fingerprint") or "",
            created_at=data.get("created_at") or "",
            expected_interval_hours=data.get("expected_interval_hours"),
            monitoring_paused=bool(data.get("monitoring_paused", False)),
            auto_update=bool(data.get("auto_update", False)),
            inventory=list(data.get("inventory") or []),
            inventory_at=data.get("inventory_at") or "",
            auto_add_containers=bool(data.get("auto_add_containers", False)),
            known_containers=list(data.get("known_containers") or []),
            legacy=list(data.get("legacy") or []),
            legacy_cleanup=bool(data.get("legacy_cleanup", False)),
            platform=data.get("platform") or "",
            transport=data.get("transport") or "",
        )

    def validate(self) -> "HostConfig":
        v.host_id(self.host_id)
        if self.platform not in ("", "termux"):
            raise v.ValidationError(f"Unbekannte Plattform: {self.platform[:20]}")
        if self.transport not in ("", "upload"):
            raise v.ValidationError(f"Unbekannter Uebertragungsweg: {self.transport[:20]}")
        v.host_name(self.host_name)
        v.label(self.nas_mount)
        if self.dest_name:
            v.host_name(self.dest_name)
        if self.cron_schedule:
            v.cron_schedule(self.cron_schedule)
        for c in self.containers:
            v.container_name(c.name)
            c.volume_source_path = v.path(c.volume_source_path) if c.volume_source_path else None
            c.volume_paths = [v.path(p) for p in c.volume_paths]
            c.rules.validate()
        for d in self.db_containers:
            v.container_name(d.name)
            v.db_user(d.db_user)
        seen = set()
        for p in self.extra_paths:
            p.path = v.extra_path(p.path)
            if p.path in seen:
                raise v.ValidationError(f"Pfad doppelt: {p.path}")
            seen.add(p.path)
            p.rules.validate()
        self.native_dbs = sorted({v.native_db(k) for k in self.native_dbs})
        if self.expected_interval_hours is not None:
            v.number(self.expected_interval_hours, "Erwartetes Intervall (h)", 1, 24 * 31)
        return self

