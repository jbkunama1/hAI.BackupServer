"""Aufraeumen auf dem Backup-Ziel (Server-Seite).

Alles ist ein Vorschlag mit stabiler ID; ausgefuehrt wird nur, was ausdruecklich bestaetigt wurde.

  adopt     alten Ordner (z. B. highfish_11) in den neuen Zielordner <name>_11/alt_highfish_11 verschieben
  previous  previous/ (Stand vor einem fehlerhaften Lauf) nach PREVIOUS_DAYS Tagen loeschen
  alt       alt_* (Altbestand) nach ALT_DAYS Tagen seit der Uebernahme loeschen
"""
import hashlib
import os
import re
import shutil
import time
from pathlib import Path
from typing import Dict, Iterable, List

PREVIOUS_DAYS = 7
ALT_DAYS = 180
OLD_DIR_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]*_(\d{1,3})$")
DEST_SUFFIX_RE = re.compile(r"_(\d{1,3})$")
LABEL = {"adopt": "Alten Ordner übernehmen", "previous": "Alten Zwischenstand löschen", "alt": "Altbestand löschen"}


def _id(action: str, path: str) -> str:
    return hashlib.sha256(f"{action}|{path}".encode()).hexdigest()[:12]


def _du(p: Path, limit: int = 20000) -> int:
    total, n = 0, 0
    for root, dirs, files in os.walk(p):
        for f in files:
            n += 1
            if n > limit:
                return total
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def _age_days(p: Path, now: float) -> float:
    try:
        return (now - p.lstat().st_mtime) / 86400
    except OSError:
        return 0.0


class Cleanup:
    def __init__(self, root, previous_days: int = PREVIOUS_DAYS, alt_days: int = ALT_DAYS):
        self.root = Path(root)
        self.previous_days, self.alt_days = previous_days, alt_days

    def available(self) -> bool:
        return self.root.is_dir()

    def _inside(self, p: Path) -> bool:
        try:
            rp = p.resolve(strict=False)
            return rp != self.root.resolve() and self.root.resolve() in rp.parents and not p.is_symlink()
        except OSError:
            return False

    def plan(self, dest_names: Iterable[str], now: float = None, sizes: bool = True) -> List[Dict]:
        now = time.time() if now is None else now
        if not self.available():
            return []
        dests = {d for d in dest_names if d}
        by_suffix: Dict[str, List[str]] = {}
        for d in dests:
            m = DEST_SUFFIX_RE.search(d)
            if m and (self.root / d).is_dir():
                by_suffix.setdefault(m.group(1), []).append(d)
        items = []

        def add(action, path: Path, target: Path = None, note=""):
            rel = str(path.relative_to(self.root))
            items.append({"id": _id(action, rel), "action": action, "label": LABEL[action], "path": rel,
                          "target": str(target.relative_to(self.root)) if target else "",
                          "size_bytes": _du(path) if sizes and path.is_dir() else (path.stat().st_size if path.is_file() else 0),
                          "age_days": int(_age_days(path, now)), "note": note})

        for entry in sorted(self.root.iterdir()):
            if not entry.is_dir() or entry.is_symlink() or entry.name in dests:
                continue
            m = OLD_DIR_RE.match(entry.name)
            if not m:
                continue
            cands = by_suffix.get(m.group(1), [])
            if len(cands) != 1:
                continue
            target = self.root / cands[0] / f"alt_{entry.name}"
            if target.exists():
                continue
            add("adopt", entry, target, f"gehört zu {cands[0]} (IP-Endziffer {m.group(1)})")
        for d in sorted(dests):
            base = self.root / d
            if not base.is_dir() or base.is_symlink():
                continue
            prev = base / "previous"
            if prev.is_dir() and not prev.is_symlink() and _age_days(prev, now) >= self.previous_days:
                add("previous", prev, note=f"älter als {self.previous_days} Tage")
            for alt in sorted(base.glob("alt_*")):
                if alt.is_symlink():
                    continue
                if _age_days(alt, now) >= self.alt_days:
                    add("alt", alt, note=f"seit über {self.alt_days} Tagen übernommen")
        return items

    def apply(self, ids: Iterable[str], dest_names: Iterable[str], now: float = None) -> List[Dict]:
        wanted = set(ids)
        done = []
        for it in self.plan(dest_names, now, sizes=False):
            if it["id"] not in wanted:
                continue
            src = self.root / it["path"]
            res = dict(it, ok=False, error="")
            try:
                if not self._inside(src):
                    raise ValueError("Pfad außerhalb des Backup-Ziels")
                if it["action"] == "adopt":
                    dst = self.root / it["target"]
                    if dst.exists() or not self._inside(dst):
                        raise ValueError("Ziel existiert schon")
                    os.rename(src, dst)          # gleiche Platte: reines Verschieben
                    os.utime(dst, None)           # Frist fuer "alt" laeuft ab der Uebernahme
                else:
                    if src.is_dir():
                        shutil.rmtree(src)
                    else:
                        src.unlink()
                res["ok"] = True
            except (OSError, ValueError) as e:
                res["error"] = str(e)[:200]
            done.append(res)
        return done
