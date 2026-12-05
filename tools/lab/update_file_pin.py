"""Windows READ-ONLY lab primitive, never an installer broker or trust provider.

Only a caller's inert, fixed-local cache is used. Approval, protected cache ACLs,
registration, native launch and privilege are deliberately not provided here.
The returned borrowed reader exposes no executable path or native handle.
"""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import sys

from services.update_coordinator import ApplyReview


class PinRefused(ValueError):
    pass


@dataclass(frozen=True)
class FileIdentity:
    volume: int
    index: int
    size: int


@dataclass(frozen=True)
class PinEvidence:
    review: ApplyReview
    cache_identity: FileIdentity
    file_identity: FileIdentity
    digest: str
    # Structural binding does not certify ACL, issuer or native handoff trust.
    production_authorized: bool = False


def _request(review, byte_count):
    if (not isinstance(review, ApplyReview)
            or any(not isinstance(value, str) or re.fullmatch('[0-9a-f]{64}', value) is None
                   for value in (review.receipt_sha256, review.manifest_sha256,
                                 review.artifact_sha256, review.policy_sha256))
            or not isinstance(review.source_commit, str)
            or re.fullmatch('[0-9a-f]{40}', review.source_commit) is None
            or type(byte_count) is not int or not 0 < byte_count <= 4 * 1024**3):
        raise PinRefused('invalid_review_or_size')
    # This primitive is a read witness, not a replacement release-policy parser.
    return review.artifact_sha256 + '.artifact'


class _Windows:
    """Minimal local kernel file API. No process, service, ACL writes or IPC."""
    def __init__(self):
        import ctypes as c
        from ctypes import wintypes as w
        self.c, self.w = c, w

        class Info(c.Structure):
            _fields_ = [('attributes', w.DWORD), ('creation', w.FILETIME),
                        ('access', w.FILETIME), ('write', w.FILETIME),
                        ('volume', w.DWORD), ('size_high', w.DWORD), ('size_low', w.DWORD),
                        ('links', w.DWORD), ('index_high', w.DWORD), ('index_low', w.DWORD)]

        self.Info = Info
        self.dll = c.WinDLL('kernel32', use_last_error=True)
        signatures = {
            'CreateFileW': ([w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE], w.HANDLE),
            'CloseHandle': ([w.HANDLE], w.BOOL),
            'GetFileType': ([w.HANDLE], w.DWORD),
            'GetFileInformationByHandle': ([w.HANDLE, c.POINTER(Info)], w.BOOL),
            'GetFinalPathNameByHandleW': ([w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD], w.DWORD),
            'SetFilePointerEx': ([w.HANDLE, c.c_longlong, c.POINTER(c.c_longlong), w.DWORD], w.BOOL),
            'ReadFile': ([w.HANDLE, c.c_void_p, w.DWORD, c.POINTER(w.DWORD), c.c_void_p], w.BOOL),
            'GetDriveTypeW': ([w.LPCWSTR], w.UINT),
        }
        for name, (args, result) in signatures.items():
            function = getattr(self.dll, name)
            function.argtypes, function.restype = args, result

    def fail(self, reason):
        raise PinRefused(reason) from self.c.WinError(self.c.get_last_error())

    def open(self, path, *, directory):
        # Share READ only: incompatible existing writers refuse the open, and
        # new ordinary write/delete opens are denied for this handle's lifetime.
        access = 0x80 if directory else 0x80000000  # READ_ATTRIBUTES / GENERIC_READ
        flags = 0x00200000 | (0x02000000 if directory else 0)  # OPEN_REPARSE_POINT / BACKUP_SEMANTICS
        handle = self.dll.CreateFileW(str(path), access, 1, None, 3, flags, None)
        if handle is None or handle == self.c.c_void_p(-1).value:
            self.fail('file_open_refused')
        return handle

    def close(self, handle):
        if not self.dll.CloseHandle(handle):
            self.fail('handle_close_failed')

    def info(self, handle, *, directory):
        info = self.Info()
        if not self.dll.GetFileInformationByHandle(handle, self.c.byref(info)):
            self.fail('file_identity_unavailable')
        if (self.dll.GetFileType(handle) != 1 or info.attributes & 0x400
                or bool(info.attributes & 0x10) != directory or not directory and info.links != 1):
            raise PinRefused('ordinary_local_file_required')
        return FileIdentity(info.volume, info.index_high << 32 | info.index_low,
                            info.size_high << 32 | info.size_low)

    def final(self, handle):
        buffer = self.c.create_unicode_buffer(32768)
        size = self.dll.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
        if not 0 < size < len(buffer):
            self.fail('final_path_unavailable')
        return buffer.value

    def digest(self, handle):
        if not self.dll.SetFilePointerEx(handle, 0, None, 0):
            self.fail('file_seek_failed')
        digest, total = hashlib.sha256(), 0
        buffer, read = self.c.create_string_buffer(1024 * 1024), self.w.DWORD()
        while True:
            if not self.dll.ReadFile(handle, buffer, len(buffer), self.c.byref(read), None):
                self.fail('file_read_failed')
            if read.value == 0:
                break
            digest.update(buffer.raw[:read.value])
            total += read.value
        return digest.hexdigest(), total


class BorrowedPackage:
    """A scoped read witness; contains no path/fileno/launch/authority method.

    Calls are synchronous on the owning thread. A callback may compare the
    immutable evidence and reread the SAME handle, never reopen a pathname.
    Do not pass this object to a native installer or treat it as approval.
    """
    def __init__(self, api, handle, evidence):
        self.__api, self.__handle = api, handle
        self.__evidence = evidence

    @property
    def evidence(self):
        return self.__evidence

    @property
    def closed(self):
        return self.__handle is None

    def verify_same_bytes(self):
        if self.closed:
            raise PinRefused('pin_closed')
        identity = self.__api.info(self.__handle, directory=False)
        digest, size = self.__api.digest(self.__handle)
        if (identity != self.evidence.file_identity or digest != self.evidence.digest
                or size != identity.size):
            raise PinRefused('pinned_bytes_changed')
        return self.evidence

    def _invalidate(self):
        self.__handle = None


@contextmanager
def pin_readonly_package(cache, review, byte_count):
    """Hold ordinary cache/file handles through a SYNCHRONOUS read-only handoff.

    No caller path becomes a trusted cache: ACL/admission provenance is absent.
    The leaf is derived from the expected digest, not a user/package filename.
    Parent path checks plus handle-final paths provide lab structural checks;
    they are not an atomic RootDirectory-relative open or an ACL certification.
    """
    leaf = _request(review, byte_count)
    if sys.platform != 'win32':
        raise PinRefused('windows_file_pin_unavailable')
    cache = Path(cache)
    if (not cache.is_absolute() or re.fullmatch('[A-Za-z]:', cache.drive) is None
            or '..' in cache.parts):
        raise PinRefused('fixed_local_cache_required')
    api = _Windows()
    if api.dll.GetDriveTypeW(cache.anchor) != 3:
        raise PinRefused('fixed_local_cache_required')
    for path in (cache, *cache.parents):
        if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
            raise PinRefused('ordinary_cache_path_required')
    with ExitStack() as stack:
        root = api.open(cache, directory=True)
        stack.callback(api.close, root)
        root_identity = api.info(root, directory=True)
        handle = api.open(cache / leaf, directory=False)
        stack.callback(api.close, handle)
        identity = api.info(handle, directory=False)
        import ntpath
        actual_root, actual_file = api.final(root), api.final(handle)
        if (ntpath.normcase(ntpath.dirname(actual_file)) != ntpath.normcase(actual_root)
                or ntpath.normcase(ntpath.basename(actual_file)) != leaf
                or identity.volume != root_identity.volume):
            raise PinRefused('cache_binding_mismatch')
        if identity.size != byte_count:
            raise PinRefused('artifact_size_mismatch')
        digest, size = api.digest(handle)
        if size != byte_count or digest != review.artifact_sha256:
            raise PinRefused('artifact_digest_mismatch')
        package = BorrowedPackage(api, handle, PinEvidence(review, root_identity, identity, digest))
        try:
            yield package
        finally:
            # Borrowed references fail closed even if CloseHandle itself fails.
            package._invalidate()
