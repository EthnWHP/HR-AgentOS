"""M11 测试邮箱。仅监听本机回环地址，SMTP 提交留在内存，无转发或外部投递。"""

import base64
import imaplib
import re
import secrets
import socketserver
import ssl
import threading
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import certifi
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

PEM = serialization.Encoding.PEM


def _tls(directory: Path, host: str) -> tuple[ssl.SSLContext, str]:
    """临时 CA 仅供本次进程信任。保留原有 HTTPS 根证书，方便同一进程联调模型。"""
    now = datetime.now(UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    key = ec.generate_private_key(ec.SECP256R1())
    authority = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "M11 Test CA")])
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    builder = (
        x509.CertificateBuilder()
        .issuer_name(authority)
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(hours=2))
    )
    ca = (
        builder.subject_name(authority)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), False)
        .add_extension(
            x509.KeyUsage(False, False, False, False, False, True, True, False, False), True
        )
        .sign(ca_key, hashes.SHA256())
    )
    certificate = (
        builder.subject_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False
        )
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ip_address(host)), x509.DNSName("localhost")]
            ),
            False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    bundle = directory / "roots.pem"
    roots = Path(ssl.get_default_verify_paths().cafile or certifi.where())
    bundle.write_bytes(roots.read_bytes() + b"\n" + ca.public_bytes(PEM))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with NamedTemporaryFile(dir=directory) as chain:
        chain.write(certificate.public_bytes(PEM))
        chain.write(
            key.private_bytes(PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        )
        chain.flush()
        context.load_cert_chain(chain.name)
    return context, str(bundle)


class Mailbox:
    """IMAP 使用从 1 开始的 UID，SMTP 可模拟拒收和提交后连接中断。"""

    host = "127.0.0.1"
    username = "hr@example.com"
    reject = False
    drop_after_data = False

    def __init__(self, tmp_path: Path):
        self.directory = tmp_path
        self.password = secrets.token_urlsafe(24)
        self.inbox: list[tuple[datetime, bytes]] = []
        self.sent: list[bytes] = []
        self.downloaded: list[int] = []
        self.stack = ExitStack()

    def add(self, raw: bytes, when: datetime | None = None):
        self.inbox.append(((when or datetime.now(UTC)).astimezone(UTC), raw))

    def __enter__(self):
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            temp = self.stack.enter_context(TemporaryDirectory(dir=self.directory))
            context, self.ca_file = _tls(Path(temp), self.host)
            self.imap_port = self._serve(context, self._imap)
            self.smtp_port = self._serve(context, self._smtp)
            return self
        except BaseException:
            self.stack.close()
            raise

    def __exit__(self, *exc):
        self.stack.close()

    def _serve(self, context, protocol):
        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.settimeout(10)
                try:
                    with (
                        context.wrap_socket(self.request, server_side=True) as conn,
                        conn.makefile("rb") as reader,
                    ):
                        protocol(reader, conn.sendall)
                except OSError:
                    # 拒绝不受信任的证书、超时或客户端提前断开。
                    return

        server = self.stack.enter_context(socketserver.ThreadingTCPServer((self.host, 0), Handler))
        thread = threading.Thread(target=server.serve_forever, args=(0.03,), daemon=True)
        thread.start()
        self.stack.callback(thread.join)
        self.stack.callback(server.shutdown)
        return server.server_address[1]

    def _imap(self, reader, send):
        send(b"* OK M11 test IMAP ready\r\n")
        authenticated = False
        while line := reader.readline(65536):
            tag, _, command = line.rstrip().partition(b" ")
            command = command.decode("ascii")
            if command == "CAPABILITY":
                send(b"* CAPABILITY IMAP4rev1\r\n")
            elif command == "LOGOUT":
                send(b"* BYE closing\r\n" + tag + b" OK logout\r\n")
                return
            elif command.startswith("LOGIN "):
                _, username, password = command.split(" ", 2)
                authenticated = (
                    username.strip('"') == self.username and password.strip('"') == self.password
                )
                if not authenticated:
                    send(tag + b" NO authentication failed\r\n")
                    continue
            elif not authenticated:
                send(tag + b" NO login required\r\n")
                continue
            elif command.startswith(("EXAMINE ", "SELECT ")):
                send(f"* {len(self.inbox)} EXISTS\r\n".encode())
            elif command.startswith("UID SEARCH "):
                since = re.search(r'SINCE "?(\d{1,2}-\w{3}-\d{4})', command)
                day = datetime.strptime(since[1], "%d-%b-%Y").date() if since else None
                matches = [
                    str(uid)
                    for uid, (when, _) in enumerate(self.inbox, 1)
                    if not day or when.date() >= day
                ]
                send(("* SEARCH " + " ".join(matches) + "\r\n").encode())
            elif command.startswith("UID FETCH "):
                _, _, uids, fields = command.split(" ", 3)
                for uid in map(int, uids.split(",")):
                    when, raw = self.inbox[uid - 1]
                    prefix = f"* {uid} FETCH (UID {uid} "
                    if "BODY.PEEK[]" in fields:
                        self.downloaded.append(uid)
                        partial = re.search(r"<0\.(\d+)>", fields)
                        body = raw[: int(partial[1])] if partial else raw
                        marker = "<0>" if partial else ""
                        send((prefix + f"BODY[]{marker} {{{len(body)}}}\r\n").encode())
                        send(body + b")\r\n")
                    else:
                        stamp = imaplib.Time2Internaldate(when)
                        send(
                            (prefix + f"INTERNALDATE {stamp} RFC822.SIZE {len(raw)})\r\n").encode()
                        )
            elif command not in ("NOOP", "CLOSE", "UNSELECT"):
                send(tag + b" BAD unsupported command\r\n")
                continue
            send(tag + b" OK completed\r\n")

    def _smtp(self, reader, send):
        send(b"220 localhost M11 test SMTP\r\n")
        credentials = base64.b64encode(f"\0{self.username}\0{self.password}".encode())
        authenticated = False
        while line := reader.readline(65536):
            command, _, argument = line.rstrip().partition(b" ")
            command = command.upper()
            if command == b"EHLO":
                send(b"250-localhost\r\n250 AUTH PLAIN\r\n")
            elif command == b"QUIT":
                send(b"221 bye\r\n")
                return
            elif command == b"AUTH":
                authenticated = argument == b"PLAIN " + credentials
                send(b"235 OK\r\n" if authenticated else b"535 authentication failed\r\n")
            elif not authenticated:
                send(b"530 authenticate first\r\n")
            elif command == b"RCPT" and self.reject:
                send(b"550 recipient rejected\r\n")
            elif command in (b"MAIL", b"RCPT", b"NOOP", b"RSET"):
                send(b"250 OK\r\n")
            elif command == b"DATA":
                send(b"354 send data\r\n")
                body = bytearray()
                while chunk := reader.readline(65536):
                    if chunk == b".\r\n":
                        self.sent.append(bytes(body))
                        if self.drop_after_data:
                            return
                        send(b"250 accepted\r\n")
                        break
                    body.extend(chunk[1:] if chunk.startswith(b"..") else chunk)
            else:
                send(b"502 unsupported command\r\n")
