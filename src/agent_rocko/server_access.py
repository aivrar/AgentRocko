"""Portable HTTPS publication over the existing application-service registry.

The local UI/guardian interface stays loopback HTTP. The same gateway binds one
HTTPS network interface on the same port, with the same registry and credentials.
No private engine is exposed, and disabling LAN does not cancel local work.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
import sys
import threading

from .bounded_json import read_bounded_json
from .native_cli_runtime import write_document


def network_addresses():
    addresses = set()
    try:
        addresses.update(r[4][0] for r in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except (OSError, ValueError):
        pass
    try:
        if sys.platform == "linux":
            response = subprocess.run(["ip", "-j", "-4", "address", "show"], capture_output=True, timeout=3, check=True)
            if len(response.stdout) > 128 * 1024:
                raise ValueError("Network address response exceeds its bound")
            for interface in json.loads(response.stdout):
                addresses.update(r["local"] for r in interface.get("addr_info", []) if r.get("family") == "inet")
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    if sys.platform == "linux":
        # Minimal portable images need not include iproute2 or advertise their
        # hostname in DNS. Read interface addresses directly, without a network
        # connection, installation, privilege or outbound discovery request.
        import fcntl
        import struct
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            for _, interface in socket.if_nameindex():
                try:
                    result = fcntl.ioctl(probe.fileno(), 0x8915, struct.pack("256s", interface.encode()[:15]))
                    addresses.add(socket.inet_ntoa(result[20:24]))
                except OSError:
                    continue
    return sorted(a for a in addresses if not ipaddress.ip_address(a).is_loopback and a != "0.0.0.0")


def _host(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 253:
        raise ValueError("Enter the server's network IP address or DNS name")
    try:
        address = ipaddress.IPv4Address(value)
        if address.is_unspecified or address.is_multicast or address.is_loopback:
            raise ValueError("Choose a network address, not loopback or wildcard")
    except ipaddress.AddressValueError:
        if not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                   for label in value.split(".")):
            raise ValueError("The network hostname is invalid") from None
    return value


def _interface(value):
    """One concrete IPv4 network interface; nothing else may reach the listener or the Windows helper."""
    if not isinstance(value, str):
        raise ValueError("Choose an IPv4 network interface")
    address = ipaddress.IPv4Address(value)
    if address.is_loopback or address.is_unspecified or address.is_multicast:
        raise ValueError("Select one concrete network interface; the local UI remains on loopback")
    return str(address)


class ServerAccessManager:
    participant_id = "server-network-access"

    def __init__(self, state_root, *, port=10190):
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("The shared gateway port must be between 0 and 65535")
        self.root = Path(state_root) / "gateway"
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.root / "network.json"
        self.port = port
        self._lock = threading.RLock()
        self._windows_lock = threading.Lock()
        self._server = self._thread = None
        self._factory = None
        self._closing = False
        self.last_error = None
        self.local_url = f"http://127.0.0.1:{port}"
        self.addresses = network_addresses()
        self.config = {"enabled": False, "listen_address": "", "public_host": ""}
        try:
            if self.path.exists():
                self.config = self._normalize(read_bounded_json(self.path, max_bytes=16384))
        except (OSError, ValueError, TypeError):
            self.last_error = "Saved network settings are invalid. Local access is available; save corrected network settings."

    def _normalize(self, value):
        if not isinstance(value, dict) or set(value) != {"enabled", "listen_address", "public_host"} or type(value["enabled"]) is not bool:
            raise ValueError("Network settings require enabled, listen_address and public_host")
        value = dict(value)
        if value["enabled"]:
            value["listen_address"] = _interface(value["listen_address"])
            value["public_host"] = _host(value["public_host"])
        elif any(not isinstance(value[k], str) or len(value[k]) > 253 for k in ("listen_address", "public_host")):
            raise ValueError("Network settings contain invalid addresses")
        else:
            # Disabled settings are saved and later reach the Windows helper: only an empty field skips its check.
            if value["listen_address"]:
                value["listen_address"] = _interface(value["listen_address"])
            if value["public_host"]:
                value["public_host"] = _host(value["public_host"])
        return value

    def snapshot(self):
        with self._lock:
            ca = self.root / "network-ca.pem"
            pem = ca.read_text(encoding="ascii") if ca.is_file() and not ca.is_symlink() else None
            public = f"https://{self.config['public_host']}:{self.port}" if self.config["enabled"] else None
            windows = None
            if pem:
                identity = hashlib.sha256(pem.encode("ascii")).hexdigest()[:16]
                marker = self.root / ("network-windows-" + identity + ".json")
                try:
                    record = read_bounded_json(marker, max_bytes=16384)
                    if not isinstance(record, dict): raise ValueError("Invalid forwarding record")
                    windows = {"state": "configured" if record.get("connect_address") == self.config["listen_address"]
                        and record.get("listen_address") == self.config["public_host"] and record.get("port") == self.port else "needs_refresh"}
                except (OSError, ValueError, TypeError):
                    windows = {"state": "not_configured"}
            return {"config": dict(self.config), "local_url": self.local_url, "public_url": public,
                "openai_base_url": public + "/v1" if public else self.local_url + "/v1",
                "port": self.port, "network_addresses": list(self.addresses),
                "state": "ready" if self._server else "unavailable" if self.config["enabled"] else "disabled",
                "last_error": self.last_error, "certificate_pem": pem,
                "certificate_sha256": hashlib.sha256(pem.encode("ascii")).hexdigest() if pem else None,
                "windows_forwarding_required": bool(os.environ.get("WSL_DISTRO_NAME")),
                "windows_forwarding": windows,
                "native_api": "/api/v1", "openai_paths": ["/v1/models", "/v1/chat/completions"],
                "authentication": "scoped_bearer", "local_ui_preserved": True}

    def _write_private(self, path, data):
        if self.root.is_symlink() or path.is_symlink():
            raise ValueError("Network certificate paths must not be linked")
        import tempfile
        fd, temporary = tempfile.mkstemp(dir=self.root, prefix=".certificate-")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data); stream.flush(); os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _tls(self, config):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
        now = datetime.now(timezone.utc)
        ca_file, ca_key_file = self.root / "network-ca.pem", self.root / "network-ca-key.pem"
        if ca_file.exists() != ca_key_file.exists():
            raise ValueError("Network CA is incomplete; restore its matching certificate/key pair")
        if ca_file.is_symlink() or ca_key_file.is_symlink():
            raise ValueError("Network CA must not be linked")
        if ca_file.exists():
            ca = x509.load_pem_x509_certificate(ca_file.read_bytes())
            ca_key = serialization.load_pem_private_key(ca_key_file.read_bytes(), password=None)
            if (ca.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
                    != ca_key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
                    or ca.not_valid_after_utc <= now + timedelta(days=1)):
                raise ValueError("Network CA identity is mismatched or expired")
        else:
            ca_key = ec.generate_private_key(ec.SECP256R1())
            name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Agent Rocko portable network CA")])
            ca = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(ca_key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
                .not_valid_after(now + timedelta(days=3650)).add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
                .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), False).sign(ca_key, hashes.SHA256()))
            self._write_private(ca_key_file, ca_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            self._write_private(ca_file, ca.public_bytes(serialization.Encoding.PEM))
        key = ec.generate_private_key(ec.SECP256R1())
        names = []
        for host in sorted({config["public_host"], config["listen_address"]}):
            try: names.append(x509.IPAddress(ipaddress.ip_address(host)))
            except ValueError: names.append(x509.DNSName(host))
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, config["public_host"][:64])])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(ca.subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=365)).add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
            .add_extension(x509.SubjectAlternativeName(names), False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
            .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), True)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False).sign(ca_key, hashes.SHA256()))
        key_file, cert_file = self.root / "network-server-key.pem", self.root / "network-server.pem"
        self._write_private(key_file, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        self._write_private(cert_file, cert.public_bytes(serialization.Encoding.PEM))
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert_file, key_file)
        return context

    def attach(self, factory, *, local_url=None):
        """The factory binds this gateway's same registry, authority and port."""
        with self._lock:
            self._factory = factory
            if local_url is not None:
                self.local_url = local_url
            if self.config["enabled"]:
                try: self._start(self.config)
                except Exception as exc: self.last_error = f"Network access could not start ({type(exc).__name__}); local access remains available."

    def _start(self, config):
        if self._factory is None or self._closing:
            raise RuntimeError("The gateway is not ready for network publication")
        server = self._factory(config["listen_address"], self.port, self._tls(config))
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True, name="ar-network-ingress")
        try: thread.start()
        except BaseException:
            server.server_close(); raise
        self._server, self._thread = server, thread

    def _stop_server(self):
        server, thread = self._server, self._thread
        self._server = self._thread = None
        if server is not None:
            server.shutdown(); server.server_close()
            thread.join(timeout=2)
            if thread.is_alive(): raise RuntimeError("Network ingress is still stopping")

    def configure(self, value):
        value = self._normalize(value)
        with self._lock:
            if self._closing: raise RuntimeError("The gateway is stopping")
            # Held for the whole change, so Windows setup can't start between this check and the new settings.
            if not self._windows_lock.acquire(blocking=False):
                raise RuntimeError("Windows network setup is still in progress")
            try:
                return self._configure_locked(value)
            finally:
                self._windows_lock.release()

    def _configure_locked(self, value):
        if value == self.config and self.last_error is None and (not value["enabled"] or self._server is not None):
            return self.snapshot()
        previous = dict(self.config)
        self._stop_server()
        try:
            if value["enabled"]: self._start(value)
            write_document(self.path, value)
        except Exception:
            self._stop_server()
            if previous["enabled"]:
                try: self._start(previous)
                except Exception as rollback: self.last_error = f"Previous network listener could not resume ({type(rollback).__name__})."
            raise
        self.config, self.last_error = value, None
        return self.snapshot()

    def stop(self):
        with self._lock:
            self._closing = True
            self._stop_server()
            return {"network_listener_closed": True}

    def windows_command(self, *, remove=False):
        """A bounded operator command; no tokens or private keys leave Linux."""
        distro = os.environ.get("WSL_DISTRO_NAME")
        if not distro or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", distro):
            raise ValueError("Windows forwarding applies only to this portable WSL distro")
        with self._lock:
            config, port = dict(self.config), self.port
        if not config["listen_address"] or not config["public_host"]:
            raise ValueError("Configure the network addresses first")
        # These two become arguments of an elevated command, so they are checked again here.
        listen, connect = _interface(config["public_host"]), _interface(config["listen_address"])
        ca = self.root / "network-ca.pem"
        if not ca.is_file() or ca.is_symlink():
            raise ValueError("Enable HTTPS network access first to generate the network CA")
        identity = hashlib.sha256(ca.read_bytes()).hexdigest()[:16]
        from .product_source import resolve_product_source_root
        script = resolve_product_source_root() / "packaging/windows/configure_network_access.ps1"
        converted = subprocess.run(["wslpath", "-w", str(script)], capture_output=True, text=True, timeout=3, check=True).stdout.strip()
        if not converted or '"' in converted: raise ValueError("The Windows helper path is invalid")
        state_path = self.root / ("network-windows-" + identity + ".json")
        state_windows = subprocess.run(["wslpath", "-w", str(state_path)], capture_output=True, text=True, timeout=3, check=True).stdout.strip()
        if not state_windows or '"' in state_windows: raise ValueError("The Windows state path is invalid")
        return {"script": converted, "distro": distro, "listen_address": listen,
            "connect_address": connect, "port": port, "owner_id": identity,
            "state_path": state_windows, "remove": remove, "requires_windows_admin": True}

    def windows_addresses(self):
        if not os.environ.get("WSL_DISTRO_NAME"):
            raise ValueError("Windows address discovery applies only to portable WSL")
        script = ("$r=@([Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() | "
                  "Where-Object {$_.OperationalStatus -eq 'Up' -and $_.GetIPProperties().GatewayAddresses.Count -gt 0} | "
                  "ForEach-Object {$_.GetIPProperties().UnicastAddresses} | "
                  "Where-Object {$_.Address.AddressFamily -eq 'InterNetwork'} | "
                  "ForEach-Object {$_.Address.ToString()} | Sort-Object -Unique);ConvertTo-Json -InputObject $r -Compress")
        try:
            result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, timeout=10, check=True)
        except (OSError, subprocess.SubprocessError):
            raise RuntimeError("Windows network address discovery could not finish; enter this computer's LAN IP manually") from None
        if len(result.stdout) > 16384: raise ValueError("Windows address inventory exceeds its bound")
        addresses = json.loads(result.stdout.decode("utf-8-sig"))
        if not isinstance(addresses, list): raise ValueError("Windows returned an invalid address inventory")
        return {"addresses": [str(ipaddress.IPv4Address(v)) for v in addresses if not ipaddress.IPv4Address(v).is_loopback]}

    def apply_windows_forwarding(self, *, remove=False):
        if not self._windows_lock.acquire(blocking=False):
            raise RuntimeError("Windows network setup is already running")
        try:
            return self._apply_windows_forwarding(remove=remove)
        finally:
            self._windows_lock.release()

    def _apply_windows_forwarding(self, *, remove=False):
        import uuid
        args = self.windows_command(remove=remove)
        args["operation_id"] = uuid.uuid4().hex
        # JSON/base64 passes fixed validated arguments to a fixed bundled script;
        # no shell fragment, credential or provider output is interpolated.
        import base64
        text = json.dumps(args, separators=(",", ":"))
        encoded = base64.b64encode(text.encode()).decode()
        entry = ("$v=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + encoded + "'))|ConvertFrom-Json;"
            "$a=@('-NoProfile','-ExecutionPolicy','Bypass','-File',([string][char]34+$v.script+[string][char]34),"
            "'-ListenAddress',$v.listen_address,'-ConnectAddress',$v.connect_address,'-Port',$v.port,'-OwnerId',$v.owner_id,"
            "'-StatePath',([string][char]34+$v.state_path+[string][char]34),'-OperationId',$v.operation_id);"
            "if($v.remove){$a+='-Remove'};"
            "$p=Start-Process -FilePath powershell.exe -ArgumentList $a -Verb RunAs -WindowStyle Hidden -Wait -PassThru;exit $p.ExitCode")
        command = base64.b64encode(entry.encode("utf-16-le")).decode()
        try:
            result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", command],
                                    capture_output=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            raise RuntimeError("Windows did not acknowledge network setup. Inspect its administrator dialog and refresh before retrying") from None
        try:
            status = read_bounded_json(self.root / ("network-windows-" + args["owner_id"] + ".result.json"), max_bytes=16384)
            if not isinstance(status, dict) or status.get("operation_id") != args["operation_id"]:
                raise ValueError("Unrelated acknowledgement")
        except (OSError, ValueError, TypeError):
            status = {}
        if result.returncode or status.get("completed") is not True:
            detail = status.get("error")
            raise RuntimeError(str(detail)[:512] if detail else "Windows network setup was not completed; approve its administrator dialog or use the documented manual command")
        return {"completed": True, "removed": remove, "port": self.port}
