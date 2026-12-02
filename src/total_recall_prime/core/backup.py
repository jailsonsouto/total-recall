"""
core/backup.py — Backup Atômico Multiplataforma dos Stores do Total Recall Prime
===============================================================================
"""

import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

import sqlite_vec

from ..platform.paths import sqlite_ro_uri
from .config import HARNESSES, store_db_path

BACKUP_FOLDER_NAME = "total-recall-prime-backups"


@dataclass
class StoreBackupInfo:
    harness: str
    src_path: Path
    included: bool
    size_bytes: int = 0


@dataclass
class BackupSummary:
    zip_path: Optional[Path]
    stores: list[StoreBackupInfo]


def backup_prime_stores(dest_root: Path, keep: int = 0, data_dir: Optional[Path] = None) -> BackupSummary:
    backups_dir = Path(dest_root) / BACKUP_FOLDER_NAME
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    zip_path = backups_dir / f"total-recall-prime-backup-{stamp}.zip"

    infos: list[StoreBackupInfo] = []
    with tempfile.TemporaryDirectory(prefix="trp-backup-") as tmp:
        tmp_dir = Path(tmp)
        for h in HARNESSES:
            src_path = store_db_path(h, data_dir=data_dir)
            if not src_path.exists():
                infos.append(StoreBackupInfo(harness=h, src_path=src_path, included=False))
                continue
            snap_path = tmp_dir / src_path.name
            src = sqlite3.connect(sqlite_ro_uri(src_path), uri=True)
            src.enable_load_extension(True)
            sqlite_vec.load(src)
            src.enable_load_extension(False)
            dst = sqlite3.connect(str(snap_path))
            try:
                src.backup(dst, pages=2000, sleep=0)
            finally:
                dst.close()
                src.close()
            infos.append(
                StoreBackupInfo(
                    harness=h,
                    src_path=src_path,
                    included=True,
                    size_bytes=snap_path.stat().st_size,
                )
            )

        included = [i for i in infos if i.included]
        if not included:
            return BackupSummary(zip_path=None, stores=infos)

        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for i in included:
                zf.write(tmp_dir / i.src_path.name, arcname=i.src_path.name)

    if keep > 0:
        zips = sorted(backups_dir.glob("total-recall-prime-backup-*.zip"), key=lambda p: p.name, reverse=True)
        for old in zips[keep:]:
            old.unlink()

    return BackupSummary(zip_path=zip_path, stores=infos)
