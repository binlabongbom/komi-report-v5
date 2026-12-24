"""ไฟล์ออฟไลน์เท่านั้น ไม่ตามลิงก์หรือจุดเปลี่ยนเส้นทางไปไดรฟ์อื่น."""
from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path


def local_path(path: Path) -> Path:
    path = Path(path).expanduser()
    if not path.is_absolute() or ".." in path.parts or str(path).startswith(("\\\\", "//")):
        raise OSError("local absolute path required")
    if os.name == "nt":
        import ctypes
        if len(path.drive) != 2 or ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3:
            raise OSError("local fixed volume required")
    for item in (*reversed(path.parents), path):
        try:
            info = item.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(info.st_mode) or (
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise OSError("redirected support path")
    return path


def atomic_write(target: Path, data: bytes, *, replace: bool = False):
    """เขียนเสร็จทั้งไฟล์ก่อนให้มองเห็น และไม่ทับไฟล์ที่เกิดพร้อมกัน."""
    target = local_path(target)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".komi-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(temporary, target)
        elif os.name == "nt":
            os.rename(temporary, target)
        else:
            os.link(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
