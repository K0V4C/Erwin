"""Credential-free bounded loopback webhook receiver (non-mutating cursor feed) and pull client."""

from __future__ import annotations

import ctypes
import hashlib
import hmac
import http.client
import ipaddress
import json
import math
import os
import re
import socket
import sqlite3
import ssl
import stat
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import deque
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Iterable

if os.name == "nt":
    import ctypes.wintypes as _wt
    import msvcrt as _msvcrt

from factory.operator.config import DEFAULT_TRUSTED_OWNERS, normalize_owner

ALLOWLISTED_EVENTS = frozenset(
    {
        "issues",
        "pull_request",
        "issue_comment",
        "pull_request_review",
        "pull_request_review_comment",
        "pull_request_review_thread",
        "check_run",
        "check_suite",
        "status",
    }
)
DELIVERY_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
SIGNATURE_RE = re.compile(r"^sha256=[0-9a-f]{64}$")
SHA_RE = re.compile(r"^[0-9a-f]{7,64}$")
DEFAULT_MAX_BODY_BYTES = 65536
DEFAULT_SOCKET_TIMEOUT = 5.0
MIN_TOKEN_LENGTH = 16
BEARER_RE = re.compile(r"[A-Za-z0-9._~+/-]+=*")
MAX_SERVE_DURATION_SECONDS = 3600
MAX_SERVE_REQUESTS = 10_000


class ReceiverClientError(RuntimeError):
    """Raised on invalid URL policy, redirect, auth failure, or transport error."""


class StorageQuotaExceededError(RuntimeError):
    """Raised when SQLite storage remains above max_db_bytes after pruning."""


@dataclass(frozen=True)
class WakeEnvelope:
    wake_id: str
    delivery_id: str
    repo: str
    event: str
    action: str
    target_kind: str  # "issue" | "pr" | "commit"
    target_number: int | None
    item_id: str | None
    head_sha: str | None
    sender_login: str | None
    dedup_key: str
    received_at: str
    revision: int = 1
    seq: int = 0
    operator: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


if os.name == "nt":
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.GetCurrentProcess.restype = _wt.HANDLE
    _kernel32.CloseHandle.argtypes = [_wt.HANDLE]
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _advapi32.OpenProcessToken.argtypes = [_wt.HANDLE, _wt.DWORD, ctypes.POINTER(_wt.HANDLE)]
    _advapi32.GetTokenInformation.argtypes = [_wt.HANDLE, _wt.DWORD, ctypes.c_void_p, _wt.DWORD, ctypes.POINTER(_wt.DWORD)]
    _advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_wt.LPWSTR)]
    _advapi32.GetSecurityInfo.argtypes = [
        _wt.HANDLE, _wt.DWORD, _wt.DWORD, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
    ]
    _advapi32.GetAclInformation.argtypes = [ctypes.c_void_p, ctypes.c_void_p, _wt.DWORD, _wt.DWORD]
    _advapi32.GetAce.argtypes = [ctypes.c_void_p, _wt.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        _wt.LPCWSTR, _wt.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
    ]
    _advapi32.GetSecurityDescriptorDacl.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(_wt.BOOL), ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(_wt.BOOL),
    ]
    _advapi32.GetNamedSecurityInfoW.argtypes = [
        _wt.LPWSTR, _wt.DWORD, _wt.DWORD, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
    ]
    _advapi32.SetNamedSecurityInfoW.argtypes = [
        _wt.LPWSTR, _wt.DWORD, _wt.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
    ]

    class _WinByHandleFileInfo(ctypes.Structure):
        _fields_ = [
            ("dwFileAttributes", _wt.DWORD),
            ("ftCreationTime", _wt.FILETIME),
            ("ftLastAccessTime", _wt.FILETIME),
            ("ftLastWriteTime", _wt.FILETIME),
            ("dwVolumeSerialNumber", _wt.DWORD),
            ("nFileSizeHigh", _wt.DWORD),
            ("nFileSizeLow", _wt.DWORD),
            ("nNumberOfLinks", _wt.DWORD),
            ("nFileIndexHigh", _wt.DWORD),
            ("nFileIndexLow", _wt.DWORD),
        ]

    _kernel32.CreateFileW.argtypes = [
        _wt.LPCWSTR, _wt.DWORD, _wt.DWORD, ctypes.c_void_p, _wt.DWORD, _wt.DWORD, _wt.HANDLE,
    ]
    _kernel32.CreateFileW.restype = _wt.HANDLE
    _kernel32.GetFileInformationByHandle.argtypes = [_wt.HANDLE, ctypes.POINTER(_WinByHandleFileInfo)]
    _WIN_INVALID_HANDLE = ctypes.c_void_p(-1).value
    _WIN_READ_CONTROL = 0x00020000
    _WIN_SHARE_ALL = 0x00000001 | 0x00000002 | 0x00000004
    _WIN_OPEN_EXISTING = 3
    _WIN_FLAG_OPEN_REPARSE_POINT = 0x00200000
    _WIN_ATTR_DIRECTORY = 0x10
    _WIN_ATTR_REPARSE_POINT = 0x400

    class _WinAclSizeInfo(ctypes.Structure):
        _fields_ = [("AceCount", _wt.DWORD), ("AclBytesInUse", _wt.DWORD), ("AclBytesFree", _wt.DWORD)]

    class _WinAceHeader(ctypes.Structure):
        _fields_ = [("AceType", ctypes.c_ubyte), ("AceFlags", ctypes.c_ubyte), ("AceSize", _wt.WORD)]

    class _WinAccessAllowedAce(ctypes.Structure):
        _fields_ = [("Header", _WinAceHeader), ("Mask", _wt.DWORD), ("SidStart", _wt.DWORD)]

    def _win_sid_to_str(sid_ptr: ctypes.c_void_p) -> str:
        out = _wt.LPWSTR()
        if not _advapi32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(out)):
            raise OSError(ctypes.get_last_error(), "ConvertSidToStringSidW failed")
        try:
            return str(out.value)
        finally:
            _kernel32.LocalFree(out)

    def _win_current_user_sid() -> str:
        tok = _wt.HANDLE()
        if not _advapi32.OpenProcessToken(_kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(tok)):
            raise OSError(ctypes.get_last_error(), "OpenProcessToken failed")
        try:
            needed = _wt.DWORD(0)
            _advapi32.GetTokenInformation(tok, 1, None, 0, ctypes.byref(needed))
            buf = ctypes.create_string_buffer(needed.value)
            if not _advapi32.GetTokenInformation(tok, 1, buf, needed.value, ctypes.byref(needed)):
                raise OSError(ctypes.get_last_error(), "GetTokenInformation failed")
            sid_ptr = ctypes.c_void_p.from_buffer(buf).value
            return _win_sid_to_str(ctypes.c_void_p(sid_ptr))
        finally:
            _kernel32.CloseHandle(tok)

    _WIN_DENY_ACE_TYPES = frozenset({1, 6, 10, 12})
    _WIN_OWNER_AND_DACL_INFO = 0x00000001 | 0x00000004  # OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION

    def _win_verify_owner_sid(owner_sid: ctypes.c_void_p, path: Path, *, ancestor: bool = False) -> None:
        """Fail-closed verification that the Windows security-descriptor owner is current user / SYSTEM / Administrators."""
        if not owner_sid.value:
            raise ValueError(f"Private path {path} has no verifiable Windows owner SID")
        owner_str = _win_sid_to_str(owner_sid)
        allowed = {_win_current_user_sid(), "S-1-5-18", "S-1-5-32-544"}
        if ancestor:
            allowed.add("S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464")  # TrustedInstaller
        if owner_str not in allowed:
            raise ValueError(
                f"Private path {path} is owned by untrusted Windows SID {owner_str}; refusing access"
            )

    def _win_verify_dacl_entries(dacl: ctypes.c_void_p, path: Path, *, ancestor: bool = False) -> None:
        """Fail-closed inspection of a Windows DACL: allow only owner/SYSTEM/Administrators grant ACEs and explicit deny ACEs."""
        if not dacl.value:
            raise ValueError(f"Private path {path} has a null DACL (world-accessible)")
        info = _WinAclSizeInfo()
        if not _advapi32.GetAclInformation(dacl, ctypes.byref(info), ctypes.sizeof(info), 2):
            raise ValueError(f"Cannot inspect Windows DACL on {path}")
        allowed = {_win_current_user_sid(), "S-1-5-18", "S-1-5-32-544"}
        for i in range(info.AceCount):
            ace_ptr = ctypes.c_void_p()
            if not _advapi32.GetAce(dacl, i, ctypes.byref(ace_ptr)):
                raise ValueError(f"Cannot read Windows ACE on {path}")
            ace = _WinAccessAllowedAce.from_address(ace_ptr.value)
            ace_type = int(ace.Header.AceType)
            if ace_type == 0:  # ACCESS_ALLOWED_ACE_TYPE
                if ancestor:
                    # Ignore inherit-only and read/traverse grants. The volume root normally allows mkdir.
                    unsafe = 0x500D0156 if path.parent != path else 0x500D0152
                    if ace.Header.AceFlags & 0x08 or not ace.Mask & unsafe:
                        continue
                sid_addr = ace_ptr.value + _WinAccessAllowedAce.SidStart.offset
                sid_str = _win_sid_to_str(ctypes.c_void_p(sid_addr))
                if sid_str not in allowed:
                    raise ValueError(
                        f"Private path {path} grants access to non-owner SID {sid_str}; restrict NTFS ACL to owner only"
                    )
            elif ace_type in _WIN_DENY_ACE_TYPES:
                continue
            else:
                # Unknown or object/callback grant ACEs cannot be safely assumed owner-only: fail closed.
                raise ValueError(
                    f"Private path {path} contains unsupported/unverified Windows ACE type {ace_type}; failing closed"
                )

    def _win_verify_handle_acl(fd: int, path: Path) -> None:
        handle = _msvcrt.get_osfhandle(fd)
        owner_sid = ctypes.c_void_p()
        dacl = ctypes.c_void_p()
        sd = ctypes.c_void_p()
        rc = _advapi32.GetSecurityInfo(
            _wt.HANDLE(handle), 1, _WIN_OWNER_AND_DACL_INFO, ctypes.byref(owner_sid), None, ctypes.byref(dacl), None, ctypes.byref(sd)
        )
        if rc != 0:
            raise ValueError(f"Cannot verify Windows owner/ACL on {path} (winerror {rc})")
        try:
            _win_verify_owner_sid(owner_sid, path)
            _win_verify_dacl_entries(dacl, path)
        finally:
            if sd.value:
                _kernel32.LocalFree(sd)

    def _win_validate_file_metadata_handle(path: Path, *, allow_transient_delete: bool = False) -> bool:
        """Atomically open file handle with READ_CONTROL + SHARE_ALL + OPEN_REPARSE_POINT and verify owner + DACL.

        Returns False only when allow_transient_delete=True and a transient SQLite sidecar disappeared.
        Persistent access-denied ALWAYS fails closed.
        """
        attempts = 6 if allow_transient_delete else 1
        last_err = 0
        for attempt in range(attempts):
            handle = _kernel32.CreateFileW(
                str(path),
                _WIN_READ_CONTROL,
                _WIN_SHARE_ALL,
                None,
                _WIN_OPEN_EXISTING,
                _WIN_FLAG_OPEN_REPARSE_POINT,
                None,
            )
            if handle != _WIN_INVALID_HANDLE:
                try:
                    info = _WinByHandleFileInfo()
                    if not _kernel32.GetFileInformationByHandle(handle, ctypes.byref(info)):
                        raise ValueError(f"Cannot inspect Windows file handle for {path}")
                    if (info.dwFileAttributes & _WIN_ATTR_REPARSE_POINT) != 0:
                        raise ValueError(f"Private path must not be a symlink or reparse point: {path}")
                    if (info.dwFileAttributes & _WIN_ATTR_DIRECTORY) != 0:
                        raise ValueError(f"Private file path must be a regular file: {path}")
                    owner_sid = ctypes.c_void_p()
                    dacl = ctypes.c_void_p()
                    sd = ctypes.c_void_p()
                    rc = _advapi32.GetSecurityInfo(
                        handle, 1, _WIN_OWNER_AND_DACL_INFO, ctypes.byref(owner_sid), None, ctypes.byref(dacl), None, ctypes.byref(sd)
                    )
                    if rc != 0:
                        raise ValueError(f"Cannot verify Windows owner/ACL on {path} (winerror {rc})")
                    try:
                        _win_verify_owner_sid(owner_sid, path)
                        _win_verify_dacl_entries(dacl, path)
                    finally:
                        if sd.value:
                            _kernel32.LocalFree(sd)
                    return True
                finally:
                    _kernel32.CloseHandle(handle)

            last_err = ctypes.get_last_error()
            if allow_transient_delete and last_err in (2, 3):  # ERROR_FILE_NOT_FOUND / ERROR_PATH_NOT_FOUND
                return False
            # On Windows NTFS, SQLite deleting -wal/-shm on close briefly leaves the sidecar in
            # STATUS_DELETE_PENDING (mapped to ERROR_ACCESS_DENIED=5 or ERROR_SHARING_VIOLATION=32).
            # Retry briefly: if it disappears or reopens with a valid owner-only DACL it is safe;
            # persistent ERROR_ACCESS_DENIED fails closed below.
            if allow_transient_delete and last_err in (5, 32) and attempt + 1 < attempts:
                time.sleep(0.005)
                continue
            raise ValueError(f"Cannot open private file {path} for ACL validation (winerror {last_err})")
        raise ValueError(f"Cannot open private file {path} for ACL validation (winerror {last_err})")

    def _win_verify_path_acl(path: Path, *, ancestor: bool = False) -> None:
        owner_sid = ctypes.c_void_p()
        dacl = ctypes.c_void_p()
        sd = ctypes.c_void_p()
        rc = _advapi32.GetNamedSecurityInfoW(
            str(path), 1, _WIN_OWNER_AND_DACL_INFO, ctypes.byref(owner_sid), None, ctypes.byref(dacl), None, ctypes.byref(sd)
        )
        if rc != 0:
            raise ValueError(f"Cannot verify Windows owner/ACL on {path} (winerror {rc})")
        try:
            _win_verify_owner_sid(owner_sid, path, ancestor=ancestor)
            _win_verify_dacl_entries(dacl, path, ancestor=ancestor)
        finally:
            if sd.value:
                _kernel32.LocalFree(sd)

    class _SecurityAttributes(ctypes.Structure):
        _fields_ = [("length", _wt.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", _wt.BOOL)]

    def _win_set_private_acl(path: Path, *, is_dir: bool) -> None:
        user_sid = _win_current_user_sid()
        inherit = "OICI" if is_dir else ""
        sddl = f"D:P(A;{inherit};FA;;;{user_sid})(A;{inherit};FA;;;SY)(A;{inherit};FA;;;BA)"
        sd = ctypes.c_void_p()
        if not _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(sd), None):
            raise OSError(ctypes.get_last_error(), f"Failed to build private Windows DACL for {path}")
        try:
            if is_dir:
                attrs = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), sd, False)
                if not _kernel32.CreateDirectoryW(str(path), ctypes.byref(attrs)):
                    raise ctypes.WinError(ctypes.get_last_error())
                return
            present = _wt.BOOL()
            dacl = ctypes.c_void_p()
            defaulted = _wt.BOOL()
            if not _advapi32.GetSecurityDescriptorDacl(sd, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)):
                raise OSError(ctypes.get_last_error(), f"Failed to extract Windows DACL for {path}")
            rc = _advapi32.SetNamedSecurityInfoW(str(path), 1, 0x80000004, None, None, dacl, None)
            if rc != 0:
                raise OSError(rc, f"Failed to apply private Windows DACL to {path}")
        finally:
            _kernel32.LocalFree(sd)


def _reject_symlink_or_reparse(path: Path) -> os.stat_result:
    """lstat path without following links; reject symlinks and Windows reparse points."""
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise ValueError(f"Cannot stat private path {path}: {exc}") from exc
    if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400) != 0:
        raise ValueError(f"Private path must not be a symlink or reparse point: {path}")
    return st


def _validate_ancestor(path: Path) -> None:
    if sys.platform == "darwin" and str(path) in ("/tmp", "/var"):
        link = os.lstat(path)
        if stat.S_ISLNK(link.st_mode) and link.st_uid == 0:
            target = Path("/private") / path.name
            if os.readlink(path) in (str(target), f"private/{path.name}"):
                _validate_ancestor(target.parent)
                _validate_ancestor(target)
                return
    st = _reject_symlink_or_reparse(path)
    if not stat.S_ISDIR(st.st_mode):
        raise ValueError(f"Not a directory: {path}")
    if os.name == "posix":
        # Sticky, trusted temporary roots protect existing owner-created entries.
        if st.st_uid not in (0, os.geteuid()) or (st.st_mode & 0o022 and not st.st_mode & stat.S_ISVTX):
            raise ValueError(f"Unsafe private path ancestor: {path}")
    elif os.name == "nt":
        _win_verify_path_acl(path, ancestor=True)


def _validate_ancestry(path: Path) -> None:
    for parent in reversed(path.parents):
        _validate_ancestor(parent)


def validate_private_dir(path: Path) -> None:
    """Validate an existing directory is not a link and is owner-restricted (NEVER modifies permissions)."""
    p = Path(os.path.abspath(str(path)))
    _validate_ancestry(p)
    st = _reject_symlink_or_reparse(p)
    if not stat.S_ISDIR(st.st_mode):
        raise ValueError(f"Private state path must be a directory: {p}")
    if os.name == "posix":
        if st.st_uid != os.geteuid() or st.st_mode & 0o077:
            raise ValueError(f"Existing state directory {p} is group/world-accessible (chmod 700 required)")
    elif os.name == "nt":
        _win_verify_path_acl(p)


def prepare_private_dir(path: Path) -> None:
    """Validate an existing private directory (never mutating it) or create only new private leaf directories."""
    p = Path(os.path.abspath(str(path)))
    for directory in (*reversed(p.parents), p):
        if not os.path.lexists(directory):
            try:
                if os.name == "nt":
                    _win_set_private_acl(directory, is_dir=True)
                else:
                    os.mkdir(directory, 0o700)
            except FileExistsError:
                pass  # A concurrent observer may have created it; validate the winner below.
        if directory != p:
            _validate_ancestor(directory)
    validate_private_dir(p)


def ensure_private_file(path: Path) -> None:
    """Apply owner-only permissions to a newly created regular file (never call on pre-existing user files)."""
    p = Path(os.path.abspath(str(path)))
    _validate_ancestry(p)
    if not os.path.lexists(p):
        return
    st = _reject_symlink_or_reparse(p)
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"Private file path must be a regular file: {p}")
    if os.name == "posix":
        if st.st_uid != os.geteuid():
            raise ValueError(f"Private file not owned by current user: {p}")
        os.chmod(p, 0o600)
    elif os.name == "nt":
        _win_set_private_acl(p, is_dir=False)


def validate_private_file(path: Path) -> None:
    """Atomically open and validate an existing private regular file without mutating permissions."""
    p = Path(os.path.abspath(str(path)))
    if os.name == "nt":
        _validate_ancestry(p)
        _win_validate_file_metadata_handle(p, allow_transient_delete=False)
        return
    _read_private_regular_bytes(p, read_content=False)


def validate_private_sidecar_if_present(path: Path) -> bool:
    """Validate a transient SQLite sidecar (-wal/-shm) if present without conflicting with SQLite close/unlink.

    Returns True if present and validated, False if absent/disappeared during SQLite checkpoint/close.
    Persistent access-denied, symlinks/reparse points, and unsafe permissions/ACLs fail closed.
    """
    p = Path(os.path.abspath(str(path)))
    _validate_ancestry(p)
    if not os.path.lexists(p):
        return False
    if os.name == "nt":
        return _win_validate_file_metadata_handle(p, allow_transient_delete=True)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(p), flags)
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise ValueError(f"Cannot open private sidecar {p} (symlinks forbidden): {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Private sidecar path must be a regular file: {p}")
        if st.st_uid != os.geteuid() or st.st_mode & 0o077:
            raise ValueError(f"Private sidecar {p} must not be group/world-accessible (chmod 600 required)")
        return True
    finally:
        os.close(fd)


def _read_private_regular_bytes(path: Path, *, read_content: bool = True) -> bytes:
    """Atomically open and validate a private regular file without following symlinks (POSIX + Windows)."""
    p = Path(os.path.abspath(str(path)))
    _validate_ancestry(p)
    if os.name == "posix":
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(str(p), flags)
        except OSError as exc:
            raise ValueError(f"Cannot open private regular file {p} (symlinks forbidden): {exc}") from exc
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise ValueError(f"Private file path must be a regular file: {p}")
            if st.st_uid != os.geteuid() or st.st_mode & 0o077:
                raise ValueError(f"Private file {p} must not be group/world-accessible (chmod 600 required)")
            if not read_content:
                return b""
            with os.fdopen(fd, "rb", closefd=False) as fh:
                return fh.read()
        finally:
            os.close(fd)

    # Windows: reject symlinks/reparse points, open handle, verify same file identity + owner-only NTFS ACL.
    st_lstat = _reject_symlink_or_reparse(p)
    if not stat.S_ISREG(st_lstat.st_mode):
        raise ValueError(f"Private file path must be a regular file: {p}")
    try:
        fd = os.open(str(p), os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except OSError as exc:
        raise ValueError(f"Cannot open private file {p}: {exc}") from exc
    try:
        st_fd = os.fstat(fd)
        if not stat.S_ISREG(st_fd.st_mode):
            raise ValueError(f"Private file path must be a regular file: {p}")
        if (st_fd.st_dev, st_fd.st_ino) != (st_lstat.st_dev, st_lstat.st_ino):
            raise ValueError(f"Private file {p} changed during open; refusing read")
        if os.name == "nt":
            _win_verify_handle_acl(fd, p)
        if not read_content:
            return b""
        with os.fdopen(fd, "rb", closefd=False) as fh:
            return fh.read()
    finally:
        os.close(fd)


def read_private_secret_file(path: Path) -> bytes:
    """Read raw webhook secret or bearer token from a private regular file (never argv)."""
    data = _read_private_regular_bytes(path).strip()
    if not data:
        raise ValueError(f"Secret/token file is empty: {path}")
    return data


def _validated_token(token: str) -> str:
    if not isinstance(token, str) or len(token) < MIN_TOKEN_LENGTH or not BEARER_RE.fullmatch(token):
        raise ValueError(f"Expected an ASCII bearer token of at least {MIN_TOKEN_LENGTH} characters")
    return token


def read_private_token_file(path: Path) -> str:
    return _validated_token(read_private_secret_file(path).decode("utf-8"))


def validate_operator_tokens(
    raw_tokens: Any,
    trusted_owners: Iterable[str] = DEFAULT_TRUSTED_OWNERS,
) -> dict[str, str]:
    """Validate non-empty trusted-owner subset with strictly distinct >=16-char tokens."""
    if not isinstance(raw_tokens, dict) or not raw_tokens:
        raise ValueError("Tokens mapping must be a non-empty JSON object")
    owners = tuple(o.strip().lstrip("@") for o in trusted_owners if o.strip())
    validated: dict[str, str] = {}
    seen_tokens: set[str] = set()
    for raw_key, raw_val in raw_tokens.items():
        canonical = normalize_owner(raw_key if isinstance(raw_key, str) else None, owners)
        if canonical is None:
            raise ValueError(f"Unknown or untrusted operator key in tokens mapping: {raw_key!r}")
        if canonical in validated:
            raise ValueError(f"Duplicate operator key in tokens mapping: {canonical!r}")
        tok = _validated_token(raw_val)
        if tok in seen_tokens:
            raise ValueError("Operator bearer tokens must be strictly distinct across maintainers")
        seen_tokens.add(tok)
        validated[canonical] = tok
    return validated


def load_operator_tokens_file(
    path: Path,
    trusted_owners: Iterable[str] = DEFAULT_TRUSTED_OWNERS,
) -> dict[str, str]:
    try:
        raw = json.loads(_read_private_regular_bytes(path).decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"Invalid tokens JSON file {path}: {exc}") from exc
    return validate_operator_tokens(raw, trusted_owners)


def sign_payload(secret: bytes, raw_body: bytes) -> str:
    return "sha256=" + hmac.new(secret, raw_body, hashlib.sha256).hexdigest()


def verify_signature(secret: bytes, raw_body: bytes, header_value: str | None) -> bool:
    if not secret or not isinstance(header_value, str):
        return False
    candidate = header_value.strip()
    if not SIGNATURE_RE.fullmatch(candidate):
        return False
    return hmac.compare_digest(sign_payload(secret, raw_body), candidate)


def _positive_int(value: Any) -> int | None:
    return value if type(value) is int and value > 0 else None


def _clean_id(value: Any) -> str | None:
    if type(value) is int and value > 0:
        return str(value)
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_+/=-]{1,128}", value.strip()):
        return value.strip()
    return None


def _clean_sha(value: Any) -> str | None:
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if SHA_RE.fullmatch(cleaned):
            return cleaned
    return None


def _clean_login(value: Any) -> str | None:
    if isinstance(value, str):
        cleaned = value.strip()
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}(?:\[bot\])?", cleaned):
            return cleaned
    return None


def _extract_routing_metadata(
    event: str,
    payload: dict[str, Any],
    repo: str,
    delivery_id: str,
) -> WakeEnvelope:
    """Extract strictly typed routing IDs; never touch body, title, or diff_hunk."""
    action = str(payload.get("action") or event).strip()[:64]
    sender = payload.get("sender") if isinstance(payload.get("sender"), dict) else {}
    sender_login = _clean_login(sender.get("login"))

    target_kind = "commit"
    target_number: int | None = None
    item_id: str | None = None
    head_sha: str | None = None

    if event == "pull_request":
        pr = payload.get("pull_request") if isinstance(payload.get("pull_request"), dict) else {}
        target_kind = "pr"
        target_number = _positive_int(pr.get("number")) or _positive_int(payload.get("number"))
        item_id = _clean_id(pr.get("node_id") or pr.get("id"))
        head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
        head_sha = _clean_sha(head.get("sha"))
    elif event in {"pull_request_review", "pull_request_review_comment", "pull_request_review_thread"}:
        pr = payload.get("pull_request") if isinstance(payload.get("pull_request"), dict) else {}
        target_kind = "pr"
        target_number = _positive_int(pr.get("number"))
        head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
        head_sha = _clean_sha(head.get("sha"))
        obj_key = event.rsplit("_", 1)[-1]
        obj = payload.get(obj_key) if isinstance(payload.get(obj_key), dict) else {}
        item_id = _clean_id(obj.get("node_id") or obj.get("id"))
    elif event == "issue_comment":
        issue = payload.get("issue") if isinstance(payload.get("issue"), dict) else {}
        comment = payload.get("comment") if isinstance(payload.get("comment"), dict) else {}
        target_kind = "pr" if isinstance(issue.get("pull_request"), dict) else "issue"
        target_number = _positive_int(issue.get("number"))
        item_id = _clean_id(comment.get("node_id") or comment.get("id"))
    elif event == "issues":
        issue = payload.get("issue") if isinstance(payload.get("issue"), dict) else {}
        target_kind = "issue"
        target_number = _positive_int(issue.get("number"))
        item_id = _clean_id(issue.get("node_id") or issue.get("id"))
    elif event == "check_run":
        cr = payload.get("check_run") if isinstance(payload.get("check_run"), dict) else {}
        prs = cr.get("pull_requests") if isinstance(cr.get("pull_requests"), list) else []
        valid_prs = [n for p in prs if isinstance(p, dict) for n in (_positive_int(p.get("number")),) if n is not None]
        if len(valid_prs) == 1:
            target_kind = "pr"
            target_number = valid_prs[0]
        else:
            # Zero or multiple PRs: route via commit SHA so observer fans out canonically to all open PRs.
            target_kind = "commit"
            target_number = None
        item_id = _clean_id(cr.get("id"))
        head_sha = _clean_sha(cr.get("head_sha"))
    elif event == "check_suite":
        cs = payload.get("check_suite") if isinstance(payload.get("check_suite"), dict) else {}
        prs = cs.get("pull_requests") if isinstance(cs.get("pull_requests"), list) else []
        valid_prs = [n for p in prs if isinstance(p, dict) for n in (_positive_int(p.get("number")),) if n is not None]
        if len(valid_prs) == 1:
            target_kind = "pr"
            target_number = valid_prs[0]
        else:
            target_kind = "commit"
            target_number = None
        item_id = _clean_id(cs.get("id"))
        head_sha = _clean_sha(cs.get("head_sha"))
    elif event == "status":
        target_kind = "commit"
        head_sha = _clean_sha(payload.get("sha"))
        item_id = _clean_id(payload.get("id"))

    target_token = str(target_number) if target_number is not None else (head_sha or "unknown")
    dedup_key = f"{repo}:{target_kind}:{target_token}"
    wake_id = hashlib.sha256(f"{repo}:{target_kind}:{target_token}".encode("utf-8")).hexdigest()[:24]
    return WakeEnvelope(
        wake_id=wake_id,
        delivery_id=delivery_id,
        repo=repo,
        event=event,
        action=action,
        target_kind=target_kind,
        target_number=target_number,
        item_id=item_id,
        head_sha=head_sha,
        sender_login=sender_login,
        dedup_key=dedup_key,
        received_at=utc_now_iso(),
        revision=1,
    )


def validate_webhook_delivery(
    headers: dict[str, str],
    raw_body: bytes,
    *,
    secret: bytes,
    expected_repo: str,
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
) -> tuple[int, dict[str, Any], WakeEnvelope | None]:
    """Fail-closed webhook validation before JSON parsing where required."""
    if len(raw_body) > max_body_bytes:
        return (413, {"status": "rejected", "reason": "payload_too_large"}, None)

    lowered = {k.lower(): v for k, v in headers.items()}
    if not verify_signature(secret, raw_body, lowered.get("x-hub-signature-256")):
        return (401, {"status": "rejected", "reason": "invalid_signature"}, None)

    delivery_id = (lowered.get("x-github-delivery") or "").strip()
    if not DELIVERY_ID_RE.fullmatch(delivery_id):
        return (400, {"status": "rejected", "reason": "invalid_delivery_id"}, None)

    event = (lowered.get("x-github-event") or "").strip()
    if event not in ALLOWLISTED_EVENTS:
        return (202, {"status": "ignored", "reason": "event_not_allowlisted", "event": event}, None)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return (400, {"status": "rejected", "reason": "invalid_json"}, None)

    if not isinstance(payload, dict):
        return (400, {"status": "rejected", "reason": "payload_must_be_object"}, None)

    repo_obj = payload.get("repository")
    repo_name = repo_obj.get("full_name") if isinstance(repo_obj, dict) else None
    if repo_name != expected_repo:
        return (403, {"status": "rejected", "reason": "untrusted_repository"}, None)

    envelope = _extract_routing_metadata(event, payload, expected_repo, delivery_id)
    if envelope.target_kind in {"pr", "issue"} and envelope.target_number is None:
        return (400, {"status": "rejected", "reason": "unroutable_payload"}, None)
    if envelope.target_kind == "commit" and not envelope.head_sha:
        return (400, {"status": "rejected", "reason": "unroutable_payload"}, None)
    return (200, {"status": "accepted"}, envelope)


def validate_db_files(db_path: Path) -> set[str]:
    """Remember pre-existing private files without racing SQLite sidecar unlink."""
    existed = set()
    if os.path.lexists(db_path):
        validate_private_file(db_path)
        existed.add("")
    for suffix in ("-wal", "-shm"):
        if validate_private_sidecar_if_present(Path(f"{db_path}{suffix}")):
            existed.add(suffix)
    return existed


def harden_new_db_files(db_path: Path, existed: set[str]) -> None:
    if os.path.lexists(db_path):
        if "" in existed:
            validate_private_file(db_path)
        else:
            ensure_private_file(db_path)
    for suffix in ("-wal", "-shm"):
        path = Path(f"{db_path}{suffix}")
        if not os.path.lexists(path):
            continue
        # NTFS sidecars inherit the private directory ACL. Never race SetNamedSecurityInfoW
        # against SQLite's DeleteFileW on close.
        if os.name == "nt" or suffix in existed:
            validate_private_sidecar_if_present(path)
        else:
            try:
                ensure_private_file(path)
            except (FileNotFoundError, ValueError):
                if os.path.lexists(path):
                    raise


class WebhookReceiverStore:
    """SQLite WAL durable delivery + per-operator monotonic non-mutating wake feed with quotas."""

    def __init__(
        self,
        db_path: Path,
        *,
        max_deliveries: int = 5000,
        max_wake_targets_per_operator: int = 256,
        delivery_ttl_seconds: int = 86400,
        max_db_bytes: int = 16_777_216,
        now_fn: Callable[[], float] | None = None,
    ) -> None:
        self.db_path = Path(os.path.abspath(str(db_path)))
        prepare_private_dir(self.db_path.parent)
        existed = validate_db_files(self.db_path)
        self.max_deliveries = max_deliveries
        self.max_wake_targets_per_operator = max_wake_targets_per_operator
        self.delivery_ttl_seconds = delivery_ttl_seconds
        self.max_db_bytes = max_db_bytes
        self._now_fn = now_fn or time.time
        self._init_db()
        harden_new_db_files(self.db_path, existed)

    @staticmethod
    def _max_wal_frames_bound(page_count_before: int, page_count_after: int, *, btree_ops: int) -> int:
        """Mathematical upper bound on WAL frames a transaction can append (never exceeds total DB pages)."""
        if page_count_after <= 0:
            return 0
        new_pages = max(0, page_count_after - page_count_before)
        tree_depth = max(3, page_count_after.bit_length())
        return min(page_count_after, new_pages + 2 + btree_ops * tree_depth)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def _db_total_bytes(self) -> int:
        total = 0
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(self.db_path) + suffix)
            if p.is_file():
                total += p.stat().st_size
        return total

    def _projected_db_bytes(self, conn: sqlite3.Connection, *, pending_wal_frames: int = 0) -> int:
        """Account for uncommitted transaction page growth and pending WAL frames plus on-disk DB/WAL/SHM bytes."""
        page_count = int(conn.execute("PRAGMA page_count").fetchone()[0])
        page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
        logical_main = page_count * page_size
        main_size = self.db_path.stat().st_size if self.db_path.is_file() else 0
        wal_path = Path(f"{self.db_path}-wal")
        shm_path = Path(f"{self.db_path}-shm")
        wal_size = wal_path.stat().st_size if wal_path.is_file() else 0
        shm_size = shm_path.stat().st_size if shm_path.is_file() else 0
        pending_wal = 0
        if pending_wal_frames > 0:
            header = 32 if wal_size == 0 else 0
            pending_wal = header + pending_wal_frames * (page_size + 24)
        return max(main_size, logical_main) + wal_size + shm_size + pending_wal

    def _reclaim_space(self, conn: sqlite3.Connection) -> None:
        """Truncate WAL and compact freed pages outside a transaction so pruning recovers quota."""
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        if self._projected_db_bytes(conn) > self.max_db_bytes:
            try:
                conn.execute("VACUUM")
            except sqlite3.OperationalError:
                pass
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def _init_db(self) -> None:
        with closing(sqlite3.connect(str(self.db_path), timeout=10.0)) as conn:
            conn.row_factory = sqlite3.Row
            if int(conn.execute("PRAGMA page_count").fetchone()[0]) == 0:
                conn.execute("PRAGMA auto_vacuum=FULL")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS deliveries (
                    delivery_id TEXT PRIMARY KEY,
                    repo TEXT NOT NULL,
                    event TEXT NOT NULL,
                    action TEXT NOT NULL,
                    dedup_key TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    received_epoch REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS operator_meta (
                    operator TEXT PRIMARY KEY,
                    latest_seq INTEGER NOT NULL DEFAULT 0,
                    min_available_seq INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS wake_queue (
                    operator TEXT NOT NULL,
                    dedup_key TEXT NOT NULL,
                    wake_id TEXT NOT NULL,
                    delivery_id TEXT NOT NULL,
                    repo TEXT NOT NULL,
                    event TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target_kind TEXT NOT NULL,
                    target_number INTEGER,
                    item_id TEXT,
                    head_sha TEXT,
                    sender_login TEXT,
                    received_at TEXT NOT NULL,
                    received_epoch REAL NOT NULL,
                    revision INTEGER NOT NULL,
                    seq INTEGER NOT NULL,
                    PRIMARY KEY (operator, dedup_key),
                    UNIQUE (operator, wake_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS store_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            gen_row = conn.execute("SELECT value FROM store_meta WHERE key = 'receiver_generation'").fetchone()
            if gen_row is None:
                self.generation_id = uuid.uuid4().hex
                conn.execute(
                    "INSERT INTO store_meta (key, value) VALUES ('receiver_generation', ?)",
                    (self.generation_id,),
                )
            else:
                self.generation_id = str(gen_row["value"])
                # Reclaim quiet-day expirations on restart, never from a GET.
                conn.execute("BEGIN IMMEDIATE")
                operators = [row[0] for row in conn.execute("SELECT operator FROM operator_meta")]
                self._prune_before_write(conn, float(self._now_fn()), operators)
            conn.commit()

    def _prune_before_write(self, conn: sqlite3.Connection, now_epoch: float, operators: list[str]) -> int:
        before = int(conn.execute("PRAGMA page_count").fetchone()[0])
        deleted = self._prune_locked(conn, now_epoch, operators)
        wal_path = Path(f"{self.db_path}-wal")
        if deleted and wal_path.is_file() and wal_path.stat().st_size > 0:
            after = int(conn.execute("PRAGMA page_count").fetchone()[0])
            frames = self._max_wal_frames_bound(before, after, btree_ops=deleted * 3 + len(operators))
            if self._projected_db_bytes(conn, pending_wal_frames=frames) > self.max_db_bytes:
                raise StorageQuotaExceededError(
                    f"Receiver DB exceeds max_db_bytes ({self.max_db_bytes}) under pinned WAL during pruning"
                )
        return deleted

    def _prune_locked(self, conn: sqlite3.Connection, now_epoch: float, operators: Iterable[str]) -> int:
        cutoff = now_epoch - float(self.delivery_ttl_seconds)
        deleted = 0
        deleted += conn.execute("DELETE FROM deliveries WHERE received_epoch < ?", (cutoff,)).rowcount or 0
        deleted += (
            conn.execute(
                """
                DELETE FROM deliveries
                WHERE delivery_id NOT IN (
                    SELECT delivery_id FROM deliveries
                    ORDER BY received_epoch DESC, rowid DESC
                    LIMIT ?
                )
                """,
                (self.max_deliveries,),
            ).rowcount
            or 0
        )

        for op in operators:
            # Clock rollback can expire an interior sequence while an earlier wake survives.
            expired_through = conn.execute(
                "SELECT MAX(seq) FROM wake_queue WHERE operator = ? AND received_epoch < ?",
                (op, cutoff),
            ).fetchone()[0]
            ttl_deleted = 0
            if expired_through is not None:
                ttl_deleted = conn.execute(
                    "DELETE FROM wake_queue WHERE operator = ? AND received_epoch < ?",
                    (op, cutoff),
                ).rowcount
            cur_cap = conn.execute(
                """
                DELETE FROM wake_queue
                WHERE operator = ? AND dedup_key NOT IN (
                    SELECT dedup_key FROM wake_queue
                    WHERE operator = ?
                    ORDER BY seq DESC
                    LIMIT ?
                )
                """,
                (op, op, self.max_wake_targets_per_operator),
            )
            op_deleted = ttl_deleted + (cur_cap.rowcount or 0)
            deleted += op_deleted
            if op_deleted > 0:
                meta = conn.execute(
                    "SELECT latest_seq, min_available_seq FROM operator_meta WHERE operator = ?",
                    (op,),
                ).fetchone()
                latest_seq = int(meta["latest_seq"]) if meta else 0
                prev_min = int(meta["min_available_seq"]) if meta else 0
                min_row = conn.execute(
                    "SELECT MIN(seq) AS m FROM wake_queue WHERE operator = ?",
                    (op,),
                ).fetchone()
                new_min = int(min_row["m"]) if (min_row and min_row["m"] is not None) else (latest_seq + 1)
                conn.execute(
                    "UPDATE operator_meta SET min_available_seq = ? WHERE operator = ?",
                    (max(prev_min, new_min, (expired_through or 0) + 1), op),
                )
        return deleted

    def enqueue_delivery(
        self,
        envelope: WakeEnvelope,
        operators: Iterable[str],
    ) -> tuple[str, list[dict[str, Any]]]:
        """Persist delivery + monotonic wake rows inside BEGIN IMMEDIATE before HTTP 200."""
        op_list = [o.strip() for o in operators if o.strip()]
        if not op_list:
            raise ValueError("At least one operator is required to enqueue wakes.")

        existed_before = validate_db_files(self.db_path)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                now_epoch = float(self._now_fn())
                pruned_rows = self._prune_before_write(conn, now_epoch, op_list)
                if pruned_rows > 0 or self._projected_db_bytes(conn) > self.max_db_bytes:
                    # Commit pruning before reclaiming so expired/capped rows are durably freed on disk.
                    conn.commit()
                    self._reclaim_space(conn)
                    conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT delivery_id FROM deliveries WHERE delivery_id = ?",
                    (envelope.delivery_id,),
                ).fetchone()
                if existing is not None:
                    conn.commit()
                    return ("duplicate", [])

                if self._projected_db_bytes(conn) > self.max_db_bytes:
                    conn.rollback()
                    raise StorageQuotaExceededError(
                        f"Receiver DB exceeds max_db_bytes ({self.max_db_bytes}) after pruning"
                    )
                page_count_before = int(conn.execute("PRAGMA page_count").fetchone()[0])

                conn.execute(
                    """
                    INSERT INTO deliveries (
                        delivery_id, repo, event, action, dedup_key, received_at, received_epoch
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        envelope.delivery_id,
                        envelope.repo,
                        envelope.event,
                        envelope.action,
                        envelope.dedup_key,
                        envelope.received_at,
                        now_epoch,
                    ),
                )

                enqueued: list[dict[str, Any]] = []
                for op in op_list:
                    meta = conn.execute(
                        "SELECT latest_seq, min_available_seq FROM operator_meta WHERE operator = ?",
                        (op,),
                    ).fetchone()
                    next_seq = (int(meta["latest_seq"]) + 1) if meta else 1
                    min_avail = int(meta["min_available_seq"]) if (meta and int(meta["min_available_seq"]) > 0) else 1
                    conn.execute(
                        """
                        INSERT INTO operator_meta (operator, latest_seq, min_available_seq)
                        VALUES (?, ?, ?)
                        ON CONFLICT(operator) DO UPDATE SET
                            latest_seq = excluded.latest_seq,
                            min_available_seq = CASE
                                WHEN operator_meta.min_available_seq = 0 THEN 1
                                ELSE operator_meta.min_available_seq
                            END
                        """,
                        (op, next_seq, min_avail),
                    )

                    op_wake_id = hashlib.sha256(f"{op}:{envelope.dedup_key}".encode("utf-8")).hexdigest()[:24]
                    row = conn.execute(
                        "SELECT revision FROM wake_queue WHERE operator = ? AND dedup_key = ?",
                        (op, envelope.dedup_key),
                    ).fetchone()
                    if row is None:
                        revision = 1
                        conn.execute(
                            """
                            INSERT INTO wake_queue (
                                operator, dedup_key, wake_id, delivery_id, repo, event, action,
                                target_kind, target_number, item_id, head_sha, sender_login,
                                received_at, received_epoch, revision, seq
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                            """,
                            (
                                op,
                                envelope.dedup_key,
                                op_wake_id,
                                envelope.delivery_id,
                                envelope.repo,
                                envelope.event,
                                envelope.action,
                                envelope.target_kind,
                                envelope.target_number,
                                envelope.item_id,
                                envelope.head_sha,
                                envelope.sender_login,
                                envelope.received_at,
                                now_epoch,
                                next_seq,
                            ),
                        )
                    else:
                        revision = int(row["revision"]) + 1
                        conn.execute(
                            """
                            UPDATE wake_queue
                            SET delivery_id = ?, event = ?, action = ?, target_kind = ?,
                                target_number = ?, item_id = ?, head_sha = ?, sender_login = ?,
                                received_at = ?, received_epoch = ?, revision = ?, seq = ?
                            WHERE operator = ? AND dedup_key = ?
                            """,
                            (
                                envelope.delivery_id,
                                envelope.event,
                                envelope.action,
                                envelope.target_kind,
                                envelope.target_number,
                                envelope.item_id,
                                envelope.head_sha,
                                envelope.sender_login,
                                envelope.received_at,
                                now_epoch,
                                revision,
                                next_seq,
                                op,
                                envelope.dedup_key,
                            ),
                        )
                    enqueued.append(
                        {
                            "operator": op,
                            "wake_id": op_wake_id,
                            "dedup_key": envelope.dedup_key,
                            "revision": revision,
                            "seq": next_seq,
                        }
                    )

                post_pruned = self._prune_locked(conn, now_epoch, op_list)
                # Post-insert DB quota check BEFORE commit using a proven upper bound on WAL frames
                # (bounded by total DB pages and touched B-tree depth across inserts + any cap prune).
                page_count_after = int(conn.execute("PRAGMA page_count").fetchone()[0])
                btree_ops = 2 + 4 * len(op_list) + post_pruned * 3
                pending_frames = self._max_wal_frames_bound(
                    page_count_before, page_count_after, btree_ops=btree_ops
                )
                if self._projected_db_bytes(conn, pending_wal_frames=pending_frames) > self.max_db_bytes:
                    conn.rollback()
                    raise StorageQuotaExceededError(
                        f"Receiver DB exceeds max_db_bytes ({self.max_db_bytes}) after enqueue"
                    )
                conn.commit()
                harden_new_db_files(self.db_path, existed_before)
                return ("accepted", enqueued)
            except Exception:
                conn.rollback()
                raise

    def read_next_wake(self, operator: str, *, after_seq: int = 0) -> dict[str, Any]:
        """Atomic non-mutating cursor read returning oldest wake with seq > after_seq plus watermarks."""
        if type(after_seq) is not int or after_seq < 0:
            raise ValueError("after_seq must be a non-negative integer")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            try:
                meta = conn.execute(
                    "SELECT latest_seq, min_available_seq FROM operator_meta WHERE operator = ?",
                    (operator,),
                ).fetchone()
                latest_seq = int(meta["latest_seq"]) if meta else 0
                min_available_seq = int(meta["min_available_seq"]) if meta else 0
                # Project the same retention floor as the write-side prune, without mutating a poll.
                cutoff = float(self._now_fn()) - self.delivery_ttl_seconds
                expired, oldest_live = conn.execute(
                    """SELECT MAX(CASE WHEN received_epoch < ? THEN seq END),
                              MIN(CASE WHEN received_epoch >= ? THEN seq END)
                       FROM wake_queue WHERE operator = ?""",
                    (cutoff, cutoff, operator),
                ).fetchone()
                if expired is not None:
                    min_available_seq = max(min_available_seq, expired + 1, oldest_live or latest_seq + 1)

                cursor_gap = False
                if after_seq == 0:
                    # Fresh observer starting after retention pruned seq 1+ must run a bounded recovery sweep.
                    if min_available_seq > 1:
                        cursor_gap = True
                else:
                    if after_seq > latest_seq or (min_available_seq > 0 and after_seq < min_available_seq - 1):
                        cursor_gap = True

                wake: dict[str, Any] | None = None
                if not cursor_gap:
                    row = conn.execute(
                        """
                        SELECT operator, wake_id, delivery_id, repo, event, action,
                               target_kind, target_number, item_id, head_sha, sender_login,
                               dedup_key, received_at, revision, seq
                        FROM wake_queue
                        WHERE operator = ? AND seq > ? AND received_epoch >= ?
                        ORDER BY seq ASC
                        LIMIT 1
                        """,
                        (operator, after_seq, cutoff),
                    ).fetchone()
                    if row is not None:
                        wake = dict(row)
                conn.commit()
            except Exception:
                conn.rollback()
                raise

            return {
                "status": "ok",
                "operator": operator,
                "receiver_generation": self.generation_id,
                "wake": wake,
                "min_available_seq": min_available_seq,
                "latest_seq": latest_seq,
                "cursor_gap": cursor_gap,
            }

    def snapshot_feed(self) -> list[dict[str, Any]]:
        """Read-only snapshot of logical wake_queue rows (for immutability proofs)."""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM wake_queue ORDER BY operator ASC, seq ASC").fetchall()
            return [dict(r) for r in rows]


def _is_numeric_loopback(host: str) -> bool:
    try:
        addr = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return addr in (ipaddress.IPv4Address("127.0.0.1"), ipaddress.IPv6Address("::1"))


def _authenticate_bearer(
    auth_header: str | None,
    operator_tokens: dict[str, str],
) -> str | None:
    if not isinstance(auth_header, str) or not auth_header.startswith("Bearer "):
        return None
    candidate = auth_header[len("Bearer ") :].strip(" \t")
    if not BEARER_RE.fullmatch(candidate):
        return None
    matched: str | None = None
    for operator, expected in operator_tokens.items():
        if expected and hmac.compare_digest(candidate, expected):
            matched = operator
    return matched


class _DeadlineBufferedStream:
    """Unbuffered-recv stream enforcing a genuine overall transport deadline before/after every single recv()."""

    def __init__(
        self,
        recv_fn: Callable[[int], bytes],
        settimeout_fn: Callable[[float | None], None],
        deadline: float | None,
        *,
        clock: Callable[[], float] = time.monotonic,
        on_close: Callable[[], None] | None = None,
    ) -> None:
        self._recv = recv_fn
        self._settimeout = settimeout_fn
        self.deadline: float | None = deadline
        self._clock = clock
        self._on_close = on_close
        self._buf = bytearray()

    def _recv_more(self, hint: int = 4096) -> bytes:
        if self.deadline is not None:
            remaining = self.deadline - self._clock()
            if remaining <= 0:
                raise TimeoutError("request_deadline_exceeded")
            self._settimeout(remaining)
        chunk = self._recv(max(1, min(hint, 8192)))
        if self.deadline is not None and self._clock() > self.deadline:
            raise TimeoutError("request_deadline_exceeded")
        return chunk

    def readline(self, size: int = -1) -> bytes:
        limit = size if (size is not None and size >= 0) else None
        while True:
            search_end = len(self._buf) if limit is None else min(len(self._buf), limit)
            nl = self._buf.find(b"\n", 0, search_end)
            if nl != -1:
                out = bytes(self._buf[: nl + 1])
                del self._buf[: nl + 1]
                return out
            if limit is not None and len(self._buf) >= limit:
                out = bytes(self._buf[:limit])
                del self._buf[:limit]
                return out
            chunk = self._recv_more(4096)
            if not chunk:
                out = bytes(self._buf)
                self._buf.clear()
                return out
            self._buf.extend(chunk)

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            chunks = [bytes(self._buf)]
            self._buf.clear()
            while True:
                chunk = self._recv_more(8192)
                if not chunk:
                    break
                chunks.append(chunk)
            return b"".join(chunks)
        while len(self._buf) < size:
            chunk = self._recv_more(size - len(self._buf))
            if not chunk:
                break
            self._buf.extend(chunk)
        take = min(size, len(self._buf))
        out = bytes(self._buf[:take])
        del self._buf[:take]
        return out

    def read1(self, size: int = -1) -> bytes:
        if self._buf:
            take = len(self._buf) if (size is None or size < 0) else min(size, len(self._buf))
            out = bytes(self._buf[:take])
            del self._buf[:take]
            return out
        return self._recv_more(8192 if (size is None or size < 0) else size)

    def flush(self) -> None:
        return

    def close(self) -> None:
        self._buf.clear()
        if self._on_close is not None:
            cb = self._on_close
            self._on_close = None
            cb()


class ReceiverHTTPServer(ThreadingHTTPServer):
    """Bounded-concurrency, credential-free loopback receiver with non-mutating cursor waits."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        store: WebhookReceiverStore,
        webhook_secret: bytes,
        expected_repo: str,
        operator_tokens: dict[str, str],
        trusted_owners: Iterable[str] = DEFAULT_TRUSTED_OWNERS,
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
        max_concurrent_connections: int = 8,
        socket_timeout: float = DEFAULT_SOCKET_TIMEOUT,
        max_requests: int | None = None,
        rejected_rate_limit: int = 20,
        rejected_window_seconds: float = 10.0,
        on_wait_enter: Callable[[str], None] | None = None,
    ) -> None:
        if not _is_numeric_loopback(host):
            raise ValueError(
                f"Slice 1 receiver is strictly loopback-only (127.0.0.1 / ::1); refusing bind host {host!r}."
            )
        if type(port) is not int or port < 0 or port > 65535:
            raise ValueError(f"port must be an integer in 0..65535, got {port!r}")
        if max_requests is not None and (type(max_requests) is not int or not 1 <= max_requests <= MAX_SERVE_REQUESTS):
            raise ValueError(f"max_requests must be within [1, {MAX_SERVE_REQUESTS}]")
        self.operator_tokens = validate_operator_tokens(operator_tokens, trusted_owners)
        if not webhook_secret:
            raise ValueError("webhook_secret must be non-empty")

        addr = ipaddress.ip_address(host.strip("[]"))
        self.address_family = socket.AF_INET6 if addr.version == 6 else socket.AF_INET

        self.store = store
        self.webhook_secret = webhook_secret
        self.expected_repo = expected_repo
        self.max_body_bytes = max_body_bytes
        self.max_concurrent_connections = max(2, int(max_concurrent_connections))
        self.socket_timeout = socket_timeout
        self.max_requests = max_requests
        self.handled_requests = 0
        self._reserved_requests = 0
        self.rejected_requests = 0
        self._rejected_rate_limit = max(1, int(rejected_rate_limit))
        self._rejected_window_seconds = float(rejected_window_seconds)
        self._rejected_timestamps: deque[float] = deque()
        self._req_lock = threading.Lock()
        self._conn_sem = threading.BoundedSemaphore(self.max_concurrent_connections)
        # Reserve at least 1 slot for POST /webhook so waiting readers or stalled pre-parse connections cannot starve deliveries.
        self._waiter_sem = threading.BoundedSemaphore(max(1, self.max_concurrent_connections - 1))
        self._preparse_limit = max(1, self.max_concurrent_connections - 1)
        self._active_preparse = 0
        self._wake_cond = threading.Condition()
        self._active_cond = threading.Condition()
        self._active_handlers = 0
        self.active_waiters = 0
        self._on_wait_enter = on_wait_enter
        self._stopping = False

        super().__init__((str(addr), port), _ReceiverHandler)
        self.timeout = 0.25

    def _send_immediate_reject(self, request, status_line: bytes, body: bytes) -> None:
        try:
            resp = (
                b"HTTP/1.1 "
                + status_line
                + b"\r\nContent-Type: application/json; charset=utf-8\r\n"
                + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii")
                + body
            )
            if os.name == "nt":
                # Accept can beat the GET. Drain incoming headers before closing so
                # Windows does not reset the response. Bound both reads by one deadline.
                drain = _DeadlineBufferedStream(request.recv, request.settimeout, time.monotonic() + 0.02)
                try:
                    drain.read1(8192)
                except TimeoutError:
                    pass
            request.sendall(resp)
            if os.name == "nt":
                drain.read(8192)
        except OSError:
            pass
        finally:
            self.shutdown_request(request)

    def _is_rejected_rate_limited(self) -> bool:
        now = time.monotonic()
        with self._req_lock:
            while self._rejected_timestamps and (now - self._rejected_timestamps[0]) > self._rejected_window_seconds:
                self._rejected_timestamps.popleft()
            return len(self._rejected_timestamps) >= self._rejected_rate_limit

    def acquire_preparse_slot(self) -> bool:
        with self._req_lock:
            now = time.monotonic()
            while self._rejected_timestamps and (now - self._rejected_timestamps[0]) > self._rejected_window_seconds:
                self._rejected_timestamps.popleft()
            throttled = len(self._rejected_timestamps) >= self._rejected_rate_limit
            cap = max(1, self.max_concurrent_connections // 2) if throttled else self._preparse_limit
            if self._active_preparse >= cap:
                return False
            self._active_preparse += 1
            return True

    def release_preparse_slot(self) -> None:
        with self._req_lock:
            if self._active_preparse > 0:
                self._active_preparse -= 1

    def process_request(self, request, client_address) -> None:
        if not self._conn_sem.acquire(blocking=False):
            self._send_immediate_reject(
                request,
                b"503 Service Unavailable",
                b'{"reason":"too_many_connections","status":"busy"}',
            )
            return
        if not self.acquire_preparse_slot():
            self._conn_sem.release()
            status_line = b"429 Too Many Requests" if self._is_rejected_rate_limited() else b"503 Service Unavailable"
            self._send_immediate_reject(
                request,
                status_line,
                b'{"reason":"preparse_admission_limited","status":"busy"}',
            )
            return
        with self._active_cond:
            self._active_handlers += 1
        try:
            super().process_request(request, client_address)
        except Exception:
            self.release_preparse_slot()
            with self._active_cond:
                self._active_handlers -= 1
                self._active_cond.notify_all()
            self._conn_sem.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._conn_sem.release()
            with self._active_cond:
                self._active_handlers -= 1
                self._active_cond.notify_all()

    def reserve_success(self) -> bool:
        with self._req_lock:
            if self.handled_requests + self._reserved_requests >= (self.max_requests or MAX_SERVE_REQUESTS):
                return False
            self._reserved_requests += 1
            return True

    def finish_success(self, completed: bool) -> None:
        with self._req_lock:
            self._reserved_requests -= 1
            if completed:
                self.handled_requests += 1

    def record_rejected_request(self) -> bool:
        """Track rejected traffic separately (never counts toward max_requests); returns True if rate-limited."""
        now = time.monotonic()
        with self._req_lock:
            self.rejected_requests += 1
            while self._rejected_timestamps and (now - self._rejected_timestamps[0]) > self._rejected_window_seconds:
                self._rejected_timestamps.popleft()
            if len(self._rejected_timestamps) >= self._rejected_rate_limit:
                return True
            self._rejected_timestamps.append(now)
            return False

    def notify_wakes(self) -> None:
        with self._wake_cond:
            self._wake_cond.notify_all()

    def wait_for_wake(self, operator: str, after_seq: int, wait_seconds: float) -> dict[str, Any]:
        res = self.store.read_next_wake(operator, after_seq=after_seq)
        if res["wake"] is not None or res["cursor_gap"] or wait_seconds <= 0:
            return res
        if not self._waiter_sem.acquire(blocking=False):
            return res
        try:
            deadline = time.monotonic() + min(wait_seconds, 30.0)
            with self._wake_cond:
                self.active_waiters += 1
                try:
                    if self._on_wait_enter is not None:
                        self._on_wait_enter(operator)
                    while not self._stopping:
                        res = self.store.read_next_wake(operator, after_seq=after_seq)
                        if res["wake"] is not None or res["cursor_gap"]:
                            return res
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            return res
                        self._wake_cond.wait(timeout=remaining)
                finally:
                    self.active_waiters -= 1
            return self.store.read_next_wake(operator, after_seq=after_seq)
        finally:
            self._waiter_sem.release()

    def shutdown(self) -> None:
        with self._wake_cond:
            self._stopping = True
            self._wake_cond.notify_all()
        super().shutdown()

    def serve_bounded(self, *, duration_seconds: float | None = None) -> int:
        if duration_seconds is None:
            duration_seconds = MAX_SERVE_DURATION_SECONDS
        if not 0 < duration_seconds <= MAX_SERVE_DURATION_SECONDS:
            raise ValueError(f"duration_seconds must be within (0, {MAX_SERVE_DURATION_SECONDS}]")
        deadline = time.monotonic() + duration_seconds
        try:
            while True:
                with self._req_lock:
                    count = self.handled_requests
                if self._stopping or count >= (self.max_requests or MAX_SERVE_REQUESTS):
                    break
                if time.monotonic() >= deadline:
                    break
                self.handle_request()
        finally:
            with self._wake_cond:
                self._stopping = True
                self._wake_cond.notify_all()
            # Wait briefly for in-flight handler threads to flush their HTTP responses before returning.
            drain_deadline = time.monotonic() + 5.0
            with self._active_cond:
                while self._active_handlers > 0:
                    rem = drain_deadline - time.monotonic()
                    if rem <= 0:
                        break
                    self._active_cond.wait(timeout=rem)
        with self._req_lock:
            return self.handled_requests


class _ReceiverHandler(BaseHTTPRequestHandler):
    server: ReceiverHTTPServer

    def setup(self) -> None:
        super().setup()
        self._preparse_released = False
        self.request.settimeout(self.server.socket_timeout)
        # Replace buffered SocketIO rfile with a per-recv deadline stream so fragmented reads cannot exceed socket_timeout.
        try:
            self.rfile.close()
        except OSError:
            pass
        self._deadline_rfile = _DeadlineBufferedStream(
            self.request.recv,
            self.request.settimeout,
            time.monotonic() + self.server.socket_timeout,
        )
        self.rfile = self._deadline_rfile

    def _release_preparse(self) -> None:
        if not getattr(self, "_preparse_released", True):
            self._preparse_released = True
            self.server.release_preparse_slot()

    def finish(self) -> None:
        try:
            super().finish()
        finally:
            self._release_preparse()

    def handle_one_request(self) -> None:
        try:
            super().handle_one_request()
        except (TimeoutError, socket.timeout):
            self.close_connection = True
            try:
                self._reject(408, {"status": "rejected", "reason": "request_timeout"})
            except OSError:
                pass
        finally:
            self._release_preparse()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, status: int, body: dict[str, Any]) -> bool:
        encoded = json.dumps(body, sort_keys=True).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(encoded)
            return True
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return False

    def _reserve_success(self) -> bool:
        if self.server.reserve_success():
            return True
        self._send_json(503, {"status": "busy", "reason": "request_limit"})
        return False

    def _send_success(self, status: int, body: dict[str, Any]) -> None:
        if not self._reserve_success():
            return
        sent = False
        try:
            sent = self._send_json(status, body)
        finally:
            self.server.finish_success(sent)

    def _reject(self, status: int, payload: dict[str, Any]) -> None:
        if self.server.record_rejected_request():
            self._send_json(429, {"status": "rejected", "reason": "rejected_traffic_rate_limited"})
            return
        self._send_json(status, payload)

    def _read_exact_body(self) -> tuple[int | None, bytes]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            return (411, b"")
        try:
            length = int(raw_len.strip())
        except ValueError:
            return (400, b"")
        if length < 0:
            return (400, b"")
        if length > self.server.max_body_bytes:
            return (413, b"")
        if length == 0:
            return (None, b"")
        try:
            data = self.rfile.read(length)
        except (TimeoutError, socket.timeout):
            return (408, b"")
        if len(data) != length:
            return (400, b"")
        return (None, data)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/wakes/next":
            self._reject(404, {"status": "not_found"})
            return
        operator = _authenticate_bearer(
            self.headers.get("Authorization"),
            self.server.operator_tokens,
        )
        if operator is None:
            self._reject(401, {"status": "unauthorized"})
            return

        qs = urllib.parse.parse_qs(parsed.query)
        if "operator" in qs and qs["operator"]:
            req_op = qs["operator"][0].strip()
            if req_op.lower() != operator.lower():
                self._reject(403, {"status": "forbidden", "reason": "cross_owner_access_denied"})
                return

        after_seq = 0
        if "after_seq" in qs and qs["after_seq"]:
            try:
                after_seq = int(qs["after_seq"][0])
            except ValueError:
                self._reject(400, {"status": "rejected", "reason": "invalid_after_seq"})
                return
            if after_seq < 0:
                self._reject(400, {"status": "rejected", "reason": "invalid_after_seq"})
                return

        wait_seconds = 0.0
        if "wait_seconds" in qs and qs["wait_seconds"]:
            try:
                wait_seconds = float(qs["wait_seconds"][0])
            except ValueError:
                self._reject(400, {"status": "rejected", "reason": "invalid_wait_seconds"})
                return
            if not math.isfinite(wait_seconds) or wait_seconds < 0 or wait_seconds > 30.0:
                self._reject(400, {"status": "rejected", "reason": "wait_seconds_out_of_range"})
                return
            self._deadline_rfile.deadline = None
            self.request.settimeout(max(self.server.socket_timeout, wait_seconds + 5.0))

        self._release_preparse()
        result = self.server.wait_for_wake(operator, after_seq, wait_seconds)
        self._send_success(200, result)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/webhook":
            # Drain tiny unread request bodies before closing so Windows TCP does not RST the 404 response.
            raw_len = self.headers.get("Content-Length")
            if raw_len and raw_len.strip().isdigit() and 0 < int(raw_len.strip()) <= 1024:
                try:
                    self.rfile.read(int(raw_len.strip()))
                except (TimeoutError, OSError):
                    pass
            # Slice 1 intentionally has NO mutating /wakes/.../ack endpoint.
            self._reject(404, {"status": "not_found"})
            return

        err_status, raw_body = self._read_exact_body()
        if err_status is not None:
            self._reject(err_status, {"status": "rejected", "reason": f"http_{err_status}"})
            return

        hdrs = {k: v for k, v in self.headers.items()}
        status, payload, envelope = validate_webhook_delivery(
            hdrs,
            raw_body,
            secret=self.server.webhook_secret,
            expected_repo=self.server.expected_repo,
            max_body_bytes=self.server.max_body_bytes,
        )
        self._release_preparse()
        if status == 202:
            self._send_success(202, payload)
            return
        if status != 200 or envelope is None:
            self._reject(status, payload)
            return

        if not self._reserve_success():
            return
        quota_error = None
        committed = False
        try:
            outcome, enqueued = self.server.store.enqueue_delivery(
                envelope,
                self.server.operator_tokens.keys(),
            )
            committed = True
        except StorageQuotaExceededError as exc:
            quota_error = str(exc)
        finally:
            # A committed delivery consumes the slot even if its response is lost.
            self.server.finish_success(committed)

        if quota_error is not None:
            self._send_json(507, {"status": "quota_exceeded", "reason": quota_error})
            return
        if outcome == "accepted":
            self.server.notify_wakes()
        self._send_json(
            200,
            {
                "status": outcome,
                "delivery_id": envelope.delivery_id,
                "enqueued": len(enqueued),
            },
        )


class _DeadlineSocketWrapper:
    """Wrap a connected socket so http.client status/header/body reads obey one end-to-end deadline."""

    def __init__(self, sock: socket.socket, deadline: float, clock: Callable[[], float]) -> None:
        self._sock = sock
        self._deadline = deadline
        self._clock = clock

    def _apply_timeout(self) -> None:
        remaining = self._deadline - self._clock()
        if remaining <= 0:
            raise TimeoutError("pull_deadline_exceeded")
        if self._sock.fileno() != -1:
            self._sock.settimeout(remaining)

    def recv(self, bufsize: int, flags: int = 0) -> bytes:
        self._apply_timeout()
        data = self._sock.recv(bufsize, flags)
        if self._clock() > self._deadline:
            raise TimeoutError("pull_deadline_exceeded")
        return data

    def sendall(self, data: bytes, flags: int = 0) -> None:
        self._apply_timeout()
        self._sock.sendall(data, flags)

    def makefile(self, mode: str = "r", buffering: int = -1, *args: Any, **kwargs: Any) -> Any:
        if "r" in mode and "b" in mode:
            # Keep an unbuffered SocketIO ref so urllib's h.close() does not close the OS socket before resp.read().
            raw_io = self._sock.makefile("rb", buffering=0)
            return _DeadlineBufferedStream(
                raw_io.read,
                lambda t: self._sock.settimeout(t) if self._sock.fileno() != -1 else None,
                self._deadline,
                clock=self._clock,
                on_close=raw_io.close,
            )
        return self._sock.makefile(mode, buffering, *args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._sock, name)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ReceiverClientError(f"HTTP redirects are forbidden (status {code})")


def validate_pull_base_url(base_url: str) -> str:
    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ReceiverClientError(f"Invalid receiver URL: {base_url!r}")
    if parsed.scheme == "http" and not _is_numeric_loopback(parsed.hostname):
        raise ReceiverClientError(
            f"Plaintext http:// is allowed only for numeric loopback (127.0.0.1 / ::1), got {parsed.hostname!r}"
        )
    return base_url.rstrip("/")


class ReceiverPullClient:
    """Strictly read-only owner-side pull client (numeric loopback http or TLS https, no redirects, no ack)."""

    def __init__(
        self,
        base_url: str,
        bearer_token: str,
        *,
        timeout_seconds: float = DEFAULT_SOCKET_TIMEOUT,
        max_response_bytes: int = DEFAULT_MAX_BODY_BYTES,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.base_url = validate_pull_base_url(base_url)
        token = _validated_token(bearer_token)
        if type(max_response_bytes) is not int or max_response_bytes < 1:
            raise ValueError("max_response_bytes must be a positive integer")
        self.bearer_token = token
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes
        self._clock = clock or time.monotonic
        self._tls_context = ssl.create_default_context()
        parsed = urllib.parse.urlparse(self.base_url)
        self._is_loopback = bool(parsed.hostname and _is_numeric_loopback(parsed.hostname))

    def _build_deadline_opener(self, deadline: float) -> urllib.request.OpenerDirector:
        clock = self._clock
        tls_ctx = self._tls_context

        class _DeadlineHTTPConn(http.client.HTTPConnection):
            def connect(self) -> None:
                rem = deadline - clock()
                if rem <= 0:
                    raise TimeoutError("pull_deadline_exceeded")
                self.timeout = rem
                super().connect()
                self.sock = _DeadlineSocketWrapper(self.sock, deadline, clock)  # type: ignore[assignment]

        class _DeadlineHTTPSConn(http.client.HTTPSConnection):
            def connect(self) -> None:
                rem = deadline - clock()
                if rem <= 0:
                    raise TimeoutError("pull_deadline_exceeded")
                self.timeout = rem
                super().connect()
                self.sock = _DeadlineSocketWrapper(self.sock, deadline, clock)  # type: ignore[assignment]

        class _DeadlineHTTPHandler(urllib.request.HTTPHandler):
            def http_open(self, req):
                return self.do_open(_DeadlineHTTPConn, req)

        class _DeadlineHTTPSHandler(urllib.request.HTTPSHandler):
            def https_open(self, req):
                return self.do_open(_DeadlineHTTPSConn, req, context=tls_ctx)

        handlers: list[Any] = [
            _NoRedirectHandler(),
            _DeadlineHTTPHandler(),
            _DeadlineHTTPSHandler(context=tls_ctx),
        ]
        if self._is_loopback:
            handlers.insert(0, urllib.request.ProxyHandler({}))
        return urllib.request.build_opener(*handlers)

    def _read_bounded_response(self, resp: Any, *, deadline: float) -> bytes:
        raw_sock = getattr(getattr(getattr(resp, "fp", None), "raw", None), "_sock", None)
        read_one = getattr(resp, "read1", None) or resp.read
        chunks: list[bytes] = []
        total = 0
        while True:
            if getattr(resp, "isclosed", lambda: False)():
                break
            remaining = deadline - self._clock()
            if remaining <= 0:
                raise ReceiverClientError("Receiver response read exceeded total deadline")
            if raw_sock is not None and raw_sock.fileno() != -1:
                raw_sock.settimeout(remaining)
            chunk = read_one(min(8192, self.max_response_bytes + 1 - total))
            if self._clock() > deadline:
                raise ReceiverClientError("Receiver response read exceeded total deadline")
            if not chunk:
                break
            total += len(chunk)
            if total > self.max_response_bytes:
                raise ReceiverClientError(
                    f"Receiver response exceeded max_response_bytes ({self.max_response_bytes})"
                )
            chunks.append(chunk)
        return b"".join(chunks)

    def poll_next(
        self,
        *,
        after_seq: int = 0,
        wait_seconds: float = 0.0,
        operator: str | None = None,
    ) -> dict[str, Any]:
        if type(after_seq) is not int or after_seq < 0:
            raise ValueError("after_seq must be a non-negative integer")
        if not math.isfinite(wait_seconds) or wait_seconds < 0 or wait_seconds > 30.0:
            raise ValueError("wait_seconds must be finite and within [0, 30]")
        params: list[tuple[str, str]] = [("after_seq", str(after_seq))]
        if wait_seconds > 0:
            params.append(("wait_seconds", f"{wait_seconds:g}"))
        if operator:
            params.append(("operator", operator.strip()))
        qs = urllib.parse.urlencode(params)
        url = f"{self.base_url}/wakes/next?{qs}"
        headers = {
            "Authorization": f"Bearer {self.bearer_token}",
            "Accept": "application/json",
        }
        req = urllib.request.Request(url, headers=headers, method="GET")
        timeout = max(self.timeout_seconds, wait_seconds + 5.0) if wait_seconds > 0 else self.timeout_seconds
        deadline = self._clock() + timeout
        opener = self._build_deadline_opener(deadline)
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = self._read_bounded_response(resp, deadline=deadline).decode("utf-8")
                data = json.loads(raw) if raw else {}
                if not isinstance(data, dict):
                    raise ReceiverClientError("Malformed receiver JSON response")
                return data
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                raise ReceiverClientError(f"HTTP redirects are forbidden (status {exc.code})") from exc
            raise ReceiverClientError(f"Receiver returned HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, UnicodeDecodeError, ValueError) as exc:
            if isinstance(exc, ReceiverClientError):
                raise
            raise ReceiverClientError(f"Receiver request failed: {exc}") from exc
