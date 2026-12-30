"""Zentrale Eingabevalidierung (ohne Framework-Abhaengigkeiten)."""
import posixpath
import re

HOST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
HOST_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
CONTAINER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
DB_USER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$-]{0,62}$")
RUN_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,64}$")
FINGERPRINT_RE = re.compile(r"^[a-f0-9]{16,64}$")
CRON_RE = re.compile(r"^[0-9*/,\-]+( [0-9*/,\-]+){4}$")
LABEL_RE = re.compile(r"^[A-Za-z0-9_.\- ]{1,128}$")
EXCLUDE_RE = re.compile(r"^[A-Za-z0-9_.*?/\[\]+@#%=:, -]{1,200}$")
NATIVE_DBS = {"mariadb", "postgres"}
INVENTORY_KINDS = {"system", "home", "opt", "srv", "local", "web", "dienst", "datenbank", "sonstiges"}
# Zusatzpfade (ohne Docker): /etc, /root, /home/* sind erlaubt, Systembaeume und Pseudo-Dateisysteme nicht.
EXTRA_FORBIDDEN = {"/", "/proc", "/sys", "/dev", "/run", "/var/run", "/tmp", "/boot", "/usr", "/bin",
                   "/sbin", "/lib", "/lib64", "/var", "/mnt", "/media", "/var/lib", "/var/lib/docker"}
EXTRA_FORBIDDEN_TOP = {"proc", "sys", "dev", "run", "tmp"}
FSTYPES_RE = re.compile(r"^[A-Za-z0-9_. +-]{0,100}$")

FORBIDDEN_EXACT = {
    "/", "/etc", "/root", "/boot", "/run", "/var", "/var/run", "/usr", "/bin",
    "/sbin", "/lib", "/lib64", "/home", "/proc", "/sys", "/dev",
}
FORBIDDEN_TOP = {"proc", "sys", "dev"}


class ValidationError(ValueError):
    """Ungueltige Benutzereingabe."""


def _match(rx, value, label):
    if not isinstance(value, str) or not rx.match(value):
        raise ValidationError(f"Ungueltiger Wert fuer {label}")
    return value


def host_id(v):
    return _match(HOST_ID_RE, v, "Host-ID (erlaubt: A-Z a-z 0-9 _ -, max. 32 Zeichen)")


def host_name(v):
    return _match(HOST_NAME_RE, v, "Hostname")


def container_name(v):
    return _match(CONTAINER_RE, v, "Containername")


def db_user(v):
    return _match(DB_USER_RE, v, "DB-Benutzer")


def run_id(v):
    return _match(RUN_ID_RE, v, "run_id")


def fingerprint(v):
    return _match(FINGERPRINT_RE, v, "fingerprint")


def label(v):
    return _match(LABEL_RE, v, "Bezeichnung")


def cron_schedule(v):
    return _match(CRON_RE, v, "Cron-Ausdruck (5 Felder)")


def fstypes(v):
    return _match(FSTYPES_RE, v or "", "Dateisystemtypen")


def path(p):
    """Absoluter, normalisierter, unkritischer Pfad - sonst ValidationError."""
    if (not isinstance(p, str) or not p.startswith("/") or len(p) > 4096
            or any(c in p for c in "\x00\r\n")):
        raise ValidationError("Pfad muss absolut sein und darf keine Steuerzeichen enthalten")
    if ".." in p.split("/"):
        raise ValidationError("Pfad darf kein '..' enthalten")
    n = posixpath.normpath(p)
    if n.startswith("//"):
        n = "/" + n.lstrip("/")
    top = n.split("/")[1] if n != "/" else ""
    if n in FORBIDDEN_EXACT or n.endswith("docker.sock") or top in FORBIDDEN_TOP:
        raise ValidationError(f"Pfad nicht erlaubt: {n}")
    return n


def _abs_norm(p):
    if (not isinstance(p, str) or not p.startswith("/") or len(p) > 4096
            or any(c in p for c in "\x00\r\n")):
        raise ValidationError("Pfad muss absolut sein und darf keine Steuerzeichen enthalten")
    if ".." in p.split("/"):
        raise ValidationError("Pfad darf kein '..' enthalten")
    n = posixpath.normpath(p)
    if n.startswith("//"):
        n = "/" + n.lstrip("/")
    return n


def extra_path(p):
    """Zusatzpfad eines Hosts (auch ohne Docker), z. B. /etc, /root, /home/highfish, /opt/fhem."""
    n = _abs_norm(p)
    top = n.split("/")[1] if n != "/" else ""
    if (n in EXTRA_FORBIDDEN or n.endswith("docker.sock") or top in EXTRA_FORBIDDEN_TOP
            or n.startswith("/var/lib/docker/")):
        raise ValidationError(f"Pfad nicht erlaubt: {n}")
    return n


def exclude(e):
    """rsync-Ausschlussmuster relativ zum gesicherten Pfad (z. B. 'listsCache/' oder 'pihole-FTL.db')."""
    if (not isinstance(e, str) or e.startswith(("-", "/")) or ".." in e.split("/")
            or not EXCLUDE_RE.match(e)):
        raise ValidationError(f"Ungueltiges Ausschlussmuster: {str(e)[:60]}")
    return e


def subdir_days(spec):
    """'log/:90' -> ('log/', 90): in diesem Unterordner nur Dateien der letzten N Tage sichern."""
    d, _, days = str(spec).rpartition(":")
    d = exclude(d.strip().strip("/") + "/")
    if "*" in d or "?" in d or "[" in d:
        raise ValidationError("Altersgrenze nur fuer feste Unterordner (ohne Platzhalter)")
    return d, int(number(days, "Tage", 1, 3650))


def subdir_keep(spec):
    """'FHEMBackup/:2' -> ('FHEMBackup/', 2): in diesem Unterordner nur die N neuesten Dateien sichern."""
    d, _, n = str(spec).rpartition(":")
    d = exclude(d.strip().strip("/") + "/")
    if "*" in d or "?" in d or "[" in d:
        raise ValidationError("Anzahlgrenze nur fuer feste Unterordner (ohne Platzhalter)")
    return d, int(number(n, "Anzahl", 1, 1000))


def native_db(kind):
    if kind not in NATIVE_DBS:
        raise ValidationError(f"Unbekannte Datenbank: {str(kind)[:30]}")
    return kind


def number(v, label_, lo, hi, default=None):
    if v in (None, ""):
        return default
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValidationError(f"{label_} muss eine Zahl sein")
    if not (lo <= f <= hi):
        raise ValidationError(f"{label_} muss zwischen {lo} und {hi} liegen")
    return f


def slug(name):
    s = re.sub(r"[^a-z0-9_-]+", "-", str(name).lower()).strip("-")
    return (s or "host")[:28]

