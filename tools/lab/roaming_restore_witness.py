"""External high-water witness for the disposable roaming lab.

The witness has a separate storage/backup boundary. Its lock also excludes a
second live authority started from a copy. Production needs an independently
operated durable witness or consensus storage with these guarantees.
"""
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile

from roaming_fencing import Fenced, Unavailable


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def sync_directory(directory):
    if os.name != "nt":
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def replace_snapshot(source, target):
    if os.name == "nt":
        from ctypes import WinDLL, WinError, get_last_error
        from ctypes.wintypes import BOOL, DWORD, LPCWSTR

        move = WinDLL("kernel32", use_last_error=True).MoveFileExW
        move.argtypes = [LPCWSTR, LPCWSTR, DWORD]
        move.restype = BOOL
        # Same-volume replacement, with MOVEFILE_WRITE_THROUGH.
        if not move(str(source), str(target), 0x1 | 0x8):
            raise WinError(get_last_error())
    else:
        os.replace(source, target)
        sync_directory(target.parent)


def digest(state):
    return hashlib.sha256(canonical(state)).hexdigest()


def write_record(path, state, *, replace=replace_snapshot):
    envelope = canonical({"state": state, "sha256": digest(state)})
    fd, name = tempfile.mkstemp(dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(envelope)
            stream.flush()
            os.fsync(stream.fileno())
        replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def read_record(path):
    try:
        data = json.loads(path.read_bytes())
        state = data["state"]
        if not isinstance(state, dict) or not hmac.compare_digest(data["sha256"], digest(state)):
            raise ValueError
        return state
    except (OSError, KeyError, TypeError, ValueError):
        raise Unavailable("authority or witness record unavailable or invalid") from None


def provision_directory(directory):
    directory.mkdir(mode=0o700)
    with (directory / "authority.lock").open("xb") as lock_file:
        lock_file.write(b"x")
        lock_file.flush()
        os.fsync(lock_file.fileno())
    sync_directory(directory)
    sync_directory(directory.parent)


@contextmanager
def locked(directory):
    # The lock file is never replaced or unlinked while the authority is live.
    try:
        handle = (directory / "authority.lock").open("r+b", buffering=0)
    except OSError as exc:
        raise Unavailable("authority or witness storage unavailable") from exc
    with handle as file:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Unavailable("authority directory already owned") from exc
        yield file


class RestoreWitness:
    def __init__(self, ledger_directory, witness_directory=None):
        ledger = ledger_directory.resolve()
        witness = (witness_directory.resolve() if witness_directory is not None
                   else ledger.with_name(ledger.name + ".witness"))
        if witness == ledger or ledger in witness.parents or witness in ledger.parents:
            raise ValueError("witness and ledger require separate storage roots")
        self.directory = witness
        self.path = witness / "checkpoint.json"
        self.owner = None

    def initialize(self, initial):
        provision_directory(self.directory)
        self.record(initial)

    def _verify_lock(self):
        if self.owner is not None:
            try:
                if os.path.samestat(os.fstat(self.owner.fileno()), (self.directory / "authority.lock").stat()):
                    return
            except OSError:
                pass
            raise Unavailable("witness lock no longer belongs to this authority")

    def record(self, confirmed, pending=None):
        self._verify_lock()
        write_record(self.path, {"confirmed": confirmed, "pending": pending})

    def require(self, current):
        self._verify_lock()
        if read_record(self.path) != {"confirmed": current, "pending": None}:
            raise Fenced("authority state differs from independent witness")

    def reopen(self, current):
        checkpoint = read_record(self.path)
        if set(checkpoint) != {"confirmed", "pending"}:
            raise Unavailable("witness checkpoint invalid")
        if checkpoint["pending"] is None:
            self.require(current)
            return
        # No request can be acknowledged between preparing an intent and
        # confirming the new digest. A crash can leave either ledger on disk.
        if current not in (checkpoint["confirmed"], checkpoint["pending"]):
            raise Fenced("backup predates a witnessed authority transition")
        self.record(current)
