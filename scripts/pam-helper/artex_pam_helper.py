#!/usr/bin/env python3
"""Root-owned, guest-local PAM verifier for one ARTEX administrator.

The socket protocol has one JSON line per connection. Only the configured
ARTEX service UID may connect. Passwords and shadow hashes are never logged or
returned. Fingerprints are keyed with a new random key at each helper start,
which intentionally expires existing ARTEX sessions after a helper restart.
"""

import ctypes
import grp
import hashlib
import json
import os
import pwd
import secrets
import socket
import socketserver
import stat
import struct
import time


PAM_SUCCESS = 0
PAM_PROMPT_ECHO_OFF = 1
PAM_PROMPT_ECHO_ON = 2
PAM_SERVICE_FAILURES = {1, 2, 3, 4, 5, 19, 26}


class PamMessage(ctypes.Structure):
    _fields_ = [("msg_style", ctypes.c_int), ("msg", ctypes.c_char_p)]


class PamResponse(ctypes.Structure):
    _fields_ = [("resp", ctypes.c_char_p), ("resp_retcode", ctypes.c_int)]


PamConversationCallback = ctypes.CFUNCTYPE(
    ctypes.c_int,
    ctypes.c_int,
    ctypes.POINTER(ctypes.POINTER(PamMessage)),
    ctypes.POINTER(ctypes.POINTER(PamResponse)),
    ctypes.c_void_p,
)


class PamConversation(ctypes.Structure):
    _fields_ = [("conv", PamConversationCallback), ("appdata_ptr", ctypes.c_void_p)]


class ShadowEntry(ctypes.Structure):
    _fields_ = [
        ("sp_namp", ctypes.c_char_p),
        ("sp_pwdp", ctypes.c_char_p),
        ("sp_lstchg", ctypes.c_long),
        ("sp_min", ctypes.c_long),
        ("sp_max", ctypes.c_long),
        ("sp_warn", ctypes.c_long),
        ("sp_inact", ctypes.c_long),
        ("sp_expire", ctypes.c_long),
        ("sp_flag", ctypes.c_ulong),
    ]


libc = ctypes.CDLL(None, use_errno=True)
libc.calloc.argtypes = (ctypes.c_size_t, ctypes.c_size_t)
libc.calloc.restype = ctypes.c_void_p
libc.free.argtypes = (ctypes.c_void_p,)
libc.strdup.argtypes = (ctypes.c_char_p,)
libc.strdup.restype = ctypes.c_void_p
libc.getspnam.argtypes = (ctypes.c_char_p,)
libc.getspnam.restype = ctypes.POINTER(ShadowEntry)

pam = ctypes.CDLL("libpam.so.0")
pam.pam_start.argtypes = (
    ctypes.c_char_p, ctypes.c_char_p, ctypes.POINTER(PamConversation), ctypes.POINTER(ctypes.c_void_p)
)
pam.pam_start.restype = ctypes.c_int
pam.pam_authenticate.argtypes = (ctypes.c_void_p, ctypes.c_int)
pam.pam_authenticate.restype = ctypes.c_int
pam.pam_acct_mgmt.argtypes = (ctypes.c_void_p, ctypes.c_int)
pam.pam_acct_mgmt.restype = ctypes.c_int
pam.pam_end.argtypes = (ctypes.c_void_p, ctypes.c_int)
pam.pam_end.restype = ctypes.c_int


def pam_check(username: str, password: str | None) -> bool:
    """Run PAM auth (for login) and account checks under the artex service."""
    secret = password.encode("utf-8") if password is not None else None

    def converse(count, messages, responses, _data):
        if count <= 0 or count > 16:
            return 19  # PAM_CONV_ERR
        response_memory = libc.calloc(count, ctypes.sizeof(PamResponse))
        if not response_memory:
            return 5  # PAM_BUF_ERR
        response_array = ctypes.cast(response_memory, ctypes.POINTER(PamResponse))
        allocated = []
        for index in range(count):
            style = messages[index].contents.msg_style
            if style in (PAM_PROMPT_ECHO_OFF, PAM_PROMPT_ECHO_ON):
                answer = secret if style == PAM_PROMPT_ECHO_OFF else username.encode("utf-8")
                if answer is None:
                    for pointer in allocated:
                        libc.free(pointer)
                    libc.free(response_memory)
                    return 19
                copied = libc.strdup(answer)
                if not copied:
                    for pointer in allocated:
                        libc.free(pointer)
                    libc.free(response_memory)
                    return 5
                allocated.append(copied)
                response_array[index].resp = ctypes.cast(copied, ctypes.c_char_p)
        responses[0] = ctypes.cast(response_memory, ctypes.POINTER(PamResponse))
        return PAM_SUCCESS

    callback = PamConversationCallback(converse)
    conversation = PamConversation(callback, None)
    handle = ctypes.c_void_p()
    code = pam.pam_start(b"artex", username.encode("utf-8"), ctypes.byref(conversation), ctypes.byref(handle))
    if code != PAM_SUCCESS:
        raise RuntimeError("PAM service unavailable")
    try:
        if password is not None:
            code = pam.pam_authenticate(handle, 0)
            if code != PAM_SUCCESS:
                if code in PAM_SERVICE_FAILURES:
                    raise RuntimeError("PAM authentication unavailable")
                return False
        code = pam.pam_acct_mgmt(handle, 0)
        if code in PAM_SERVICE_FAILURES:
            raise RuntimeError("PAM account check unavailable")
        return code == PAM_SUCCESS
    finally:
        pam.pam_end(handle, code)


def account_fingerprint(username: str, admin_group: str, key: bytes) -> str | None:
    try:
        user = pwd.getpwnam(username)
        admin_gid = grp.getgrnam(admin_group).gr_gid
    except KeyError:
        return None
    if admin_gid not in os.getgrouplist(username, user.pw_gid):
        return None
    shadow_ptr = libc.getspnam(username.encode("utf-8"))
    if not shadow_ptr:
        raise RuntimeError("shadow account lookup failed")
    shadow = shadow_ptr.contents
    password_hash = shadow.sp_pwdp
    if not password_hash or password_hash.startswith((b"!", b"*")):
        return None
    if shadow.sp_expire >= 0 and int(time.time() // 86400) >= shadow.sp_expire:
        return None
    payload = username.encode("utf-8") + b"\0" + str(user.pw_uid).encode("ascii") + b"\0" + password_hash
    return hashlib.blake2b(payload, key=key, digest_size=32).hexdigest()


def verified_fingerprint(username: str, admin_group: str, key: bytes, password: str | None) -> str | None:
    """Accept a credential only when the account state stayed fixed through PAM.

    A password rotation between PAM authentication and the shadow lookup must
    never issue a session for the new password using the old password's proof.
    """
    before = account_fingerprint(username, admin_group, key)
    if not before or not pam_check(username, password):
        return None
    after = account_fingerprint(username, admin_group, key)
    if not after or not secrets.compare_digest(before, after):
        return None
    return after


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        peer = self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, peer_uid, _gid = struct.unpack("3i", peer)
        if peer_uid != self.server.client_uid:
            return
        line = self.rfile.readline(65537)
        if not line or len(line) > 65536:
            return
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or request.get("username") != self.server.admin_user:
                reply = {"ok": False}
            elif request.get("op") == "login" and isinstance(request.get("password"), str):
                password = request["password"]
                if password:
                    fingerprint = verified_fingerprint(self.server.admin_user, self.server.admin_group, self.server.key, password)
                    reply = {"ok": bool(fingerprint), "fingerprint": fingerprint or ""}
                else:
                    reply = {"ok": False}
            elif request.get("op") == "status":
                fingerprint = verified_fingerprint(self.server.admin_user, self.server.admin_group, self.server.key, None)
                reply = {"ok": bool(fingerprint), "fingerprint": fingerprint or ""}
            else:
                reply = {"ok": False}
        except (ValueError, TypeError, UnicodeError):
            reply = {"ok": False}
        except Exception:
            # Do not reveal PAM details, passwords, or shadow data to clients.
            reply = {"error": "unavailable"}
        self.wfile.write(json.dumps(reply, separators=(",", ":")).encode("ascii") + b"\n")


class Server(socketserver.UnixStreamServer):
    allow_reuse_address = False


def main():
    if os.geteuid() != 0:
        raise SystemExit("artex PAM helper must run as root")
    admin_user = os.environ["ARTEX_PAM_ADMIN_USER"]
    admin_group = os.environ.get("ARTEX_PAM_ADMIN_GROUP", "sudo")
    client_uid = int(os.environ["ARTEX_PAM_CLIENT_UID"])
    path = os.environ.get("ARTEX_PAM_SOCKET", "/run/artex-pam/auth.sock")
    group_gid = grp.getgrnam("artex-pam").gr_gid
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o710, exist_ok=True)
    os.chown(directory, 0, group_gid)
    os.chmod(directory, 0o710)
    if os.path.lexists(path):
        previous = os.lstat(path)
        if not stat.S_ISSOCK(previous.st_mode) or previous.st_uid != 0:
            raise SystemExit("refusing to replace an unexpected socket path")
        os.unlink(path)
    os.umask(0o077)
    with Server(path, Handler) as server:
        server.admin_user = admin_user
        server.admin_group = admin_group
        server.client_uid = client_uid
        server.key = secrets.token_bytes(32)
        os.chown(path, 0, group_gid)
        os.chmod(path, 0o660)
        server.serve_forever()


if __name__ == "__main__":
    main()
