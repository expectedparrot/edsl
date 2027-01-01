"""The only component that knows about Modal."""

import asyncio
import json
from pathlib import Path
from contextlib import asynccontextmanager
from dataclasses import dataclass

from edsl.file_trees import FileTree
from edsl.file_trees.file_tree import classify, validate_path

_WORK = "/work"
# Use a fixed unprivileged user for commands and for reading untrusted outputs.
_WORKER = (
    "/usr/bin/setpriv",
    "--reuid=worker",
    "--regid=worker",
    "--clear-groups",
    "--no-new-privs",
    "/usr/bin/env",
    "-i",
    "HOME=/home/worker",
    "PATH=/usr/local/bin:/usr/bin:/bin",
    "LANG=C.UTF-8",
)
# Walk the workspace relative to directory descriptors. Reject links (including
# intermediate ones), FIFOs and devices. Never extract an archive on the host.
_READ = """
import os, stat, sys
parts = sys.argv[1].split('/')
try:
    fd = os.open('.', os.O_DIRECTORY)
    for part in parts[:-1]:
        fd = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
    f = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    if not stat.S_ISREG(os.fstat(f).st_mode):
        sys.exit(2)
    sys.stdout.buffer.write(os.fdopen(f, 'rb').read(int(sys.argv[2]) + 1))
except OSError:
    sys.exit(2)
"""


# Deliver to an already running workspace only as the worker. A previous turn
# may have replaced any component with a link. Never follow it or overwrite.
_DELIVER = """
import os, sys
parts = sys.argv[1].split('/')
data = sys.stdin.buffer.read()
if len(data) != int(sys.argv[2]):
    sys.exit(3)
fd = os.open('.', os.O_DIRECTORY)
for part in parts[:-1]:
    try:
        os.mkdir(part, mode=0o700, dir_fd=fd)
    except FileExistsError:
        pass
    fd = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
with os.fdopen(os.open(parts[-1], flags, 0o600, dir_fd=fd), 'wb') as out:
    out.write(data)
"""


# A fork copies /work, including scratch files never selected as Results.
# Run in isolation as the worker. Read by directory descriptor and reject
# links and special files rather than following or silently dropping them.
_CHECKPOINT = """
import base64, json, os, stat, sys
remaining = int(sys.argv[1])
files, directories, executables = {}, [], []
for root, dirs, paths, fd in os.fwalk(".", follow_symlinks=False, onerror=sys.exit):
    for name in dirs + paths:
        path = os.path.relpath(os.path.join(root, name), ".")
        remaining -= len(path.encode()) + 64
        if remaining < 0:
            sys.exit(3)
        mode = os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
        if stat.S_ISDIR(mode):
            directories.append(path)
            continue
        if not stat.S_ISREG(mode):
            sys.exit(2)
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(handle, "rb") as stream:
            if not stat.S_ISREG(os.fstat(handle).st_mode):
                sys.exit(2)
            data = stream.read(remaining + 1)
        remaining -= len(data)
        if remaining < 0:
            sys.exit(3)
        files[path] = {"base64": base64.b64encode(data).decode("ascii")}
        if mode & stat.S_IXUSR:
            executables.append(path)
print(json.dumps(dict(files=files, directories=directories, executables=executables)))
"""


def agent_image():
    import modal

    return (
        modal.Image.from_registry("node:22-bookworm-slim")
        .apt_install("git", "python3-venv", "ca-certificates")
        .run_commands(
            "python3 -m venv /opt/edsl && /opt/edsl/bin/pip install --no-cache-dir edsl==1.0.10",
            "mkdir /opt/agent /work && useradd --create-home --user-group worker && test -x /usr/bin/setpriv",
            "cd /opt/agent && npm install --no-audit --no-fund --ignore-scripts @earendil-works/pi-coding-agent@1.5.2",
            "/opt/edsl/bin/ep --help >/dev/null",
        )
    )


# A sandbox can only use a credential at its matching host. Never inherit the
# controller's environment or forward the Modal management token.
_SERVICES = {
    "openai": ("api.openai.com", "OPENAI_API_KEY", "Authorization", "Bearer "),
    "anthropic": ("api.anthropic.com", "ANTHROPIC_API_KEY", "x-api-key", ""),
    "ep": (
        "api.expectedparrot.com",
        "EXPECTED_PARROT_API_KEY",
        "Authorization",
        "Bearer ",
    ),
}


@dataclass(frozen=True, kw_only=True)
class ModalSandbox:
    """Provision a fresh workspace. Only explicitly selected services have egress."""

    image: object | None = None
    app_name: str = "edsl-agent-interviews"
    lifetime: int = 300
    command_timeout: int = 30
    max_bytes: int = 4 * 1024 * 1024

    model_secret: str | None = None
    env_file: Path | None = None
    ep_secret: str | None = None
    enable_ep: bool = False
    ep_remote_jobs: bool = False

    def _credentials(self, modal, provider):
        from dotenv import dotenv_values

        if provider not in ("openai", "anthropic"):
            raise ValueError("Use openai or anthropic")
        if self.ep_remote_jobs and not self.enable_ep:
            raise ValueError("Set enable_ep to allow EP job transfers")
        if self.ep_secret and not self.enable_ep:
            raise ValueError("Set enable_ep to use an Expected Parrot secret")
        values = {}
        if self.env_file is not None:
            if not self.env_file.is_file():
                raise ValueError("Missing agent environment file")
            values = dotenv_values(self.env_file, interpolate=False)
        selected = {provider: self.model_secret}
        if self.enable_ep:
            selected["ep"] = self.ep_secret
        for service, name in selected.items():
            domain, key, header, prefix = _SERVICES[service]
            if name:
                secret = modal.Secret.from_name(name, required_keys=[key])
            elif values.get(key):
                secret = modal.Secret.from_dict({key: values[key]})
            else:
                raise ValueError(f"Supply a named secret or env file containing {key}")
            yield domain, secret, {header: prefix + "$" + key}

    def _options(self, modal, provider):
        routes = [
            modal.OutboundRoute.https(
                domains=[domain],
                header_replacements=[dict(secret=secret, headers=headers)],
            )
            for domain, secret, headers in self._credentials(modal, provider)
        ]
        if self.ep_remote_jobs:
            # EP returns signed URLs for job uploads and result downloads.
            # Never send the EP Authorization header to the object store.
            routes.append(modal.OutboundRoute.https(domains=["storage.googleapis.com"]))
        policy = modal.OutboundPolicy(
            allow_tls_decryption=True,
            routes=[*routes, modal.OutboundRoute.any().block()],
        )
        image = (
            self.image if self.image is not None else agent_image()
        ).add_local_file(
            Path(__file__).with_name("assets") / "native.mjs",
            "/opt/agent/native.mjs",
            copy=True,
        )
        return dict(image=image, outbound_policy=policy)

    @asynccontextmanager
    async def __call__(self, model):
        try:
            import modal
        except ImportError as exc:
            raise ImportError("Install modal==1.7.1 to use ModalSandbox") from exc

        if min(self.lifetime, self.command_timeout, self.max_bytes) <= 0:
            raise ValueError("Expected positive Modal limits")
        options = self._options(modal, model._inference_service_)
        app = await modal.App.lookup.aio(self.app_name, create_if_missing=True)
        box = await modal.Sandbox.create.aio(
            app=app,
            **options,
            workdir=_WORK,
            timeout=self.lifetime,
            cpu=(1.0, 1.0),
            memory=(1024, 1024),
        )
        try:
            yield _Workspace(box, self)
        finally:
            await box.terminate.aio()


class _Workspace:
    def __init__(self, box, limits):
        self.box = box
        self.limits = limits

    async def _exec(self, *args):
        process = await self.box.exec.aio(
            *args, timeout=self.limits.command_timeout, workdir=_WORK, text=False
        )
        return await asyncio.gather(
            process.wait.aio(), process.stdout.read.aio(), process.stderr.read.aio()
        )

    async def put(self, files):
        # Called exactly once, while the new sandbox contains no agent processes.
        if files.directories:
            await self._setup("mkdir", "-p", "--", *files.directories)
        for path, content in files.items():
            data = content.encode() if isinstance(content, str) else content
            await self.box.filesystem.write_bytes.aio(data, f"{_WORK}/{path}")
        if files.executables:
            await self._setup("chmod", "u+x", "--", *files.executables)
        await self._setup("chown", "-R", "worker:worker", _WORK)

    async def checkpoint(self):
        code, data, _ = await self._exec(
            *_WORKER, "python3", "-IS", "-c", _CHECKPOINT, str(self.limits.max_bytes)
        )
        if code == 3:
            raise ValueError("Workspace exceeds the fork checkpoint byte limit")
        if code:
            raise ValueError(
                "Fork requires a readable workspace with regular files and directories only"
            )
        return FileTree.from_dict(json.loads(data))

    async def deliver(self, files):
        """Create fresh input files without touching the live agent's other files."""
        if (
            sum(len(v.encode() if isinstance(v, str) else v) for v in files.values())
            > self.limits.max_bytes
        ):
            raise ValueError("Incoming files exceed the snapshot byte limit")
        for path, content in files.items():
            data = content.encode() if isinstance(content, str) else content
            proc = await self.box.exec.aio(
                *_WORKER,
                "python3",
                "-IS",
                "-c",
                _DELIVER,
                validate_path(path),
                str(len(data)),
                timeout=self.limits.command_timeout,
                workdir=_WORK,
                text=False,
            )
            for offset in range(0, len(data), 65536):
                proc.stdin.write(data[offset : offset + 65536])
                await proc.stdin.drain.aio()
            proc.stdin.write_eof()
            await proc.stdin.drain.aio()
            if await proc.wait.aio():
                raise ValueError(
                    f"Cannot deliver {path!r}. Use a new path in the recipient workspace."
                )

    async def _setup(self, *args):
        code, _, _ = await self._exec(*args)
        if code:
            raise RuntimeError("Could not prepare the Modal workspace")

    async def get(self, paths):
        files = {}
        remaining = self.limits.max_bytes
        for path in paths:
            code, data, _ = await self._exec(
                *_WORKER,
                "python3",
                "-IS",
                "-c",
                _READ,
                validate_path(path),
                str(remaining),
            )
            if code:
                raise FileNotFoundError(f"Expected a readable regular file at {path!r}")
            remaining -= len(data)
            if remaining < 0:
                raise ValueError("Declared outputs exceed the snapshot byte limit")
            files[path] = classify(data)
        return FileTree(files)

    @asynccontextmanager
    async def open_agent(self):
        # setpriv drops privileges and env -i removes ambient environment variables.
        env = [
            "PATH=/opt/edsl/bin:/usr/local/bin:/usr/bin:/bin",
            "NODE_EXTRA_CA_CERTS=/etc/modal/sandbox-egress-ca.crt",
            "REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt",
            "SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt",
        ]
        if self.limits.enable_ep:
            env.append("EXPECTED_PARROT_API_KEY=modal-injected")
        proc = await self.box.exec.aio(
            *_WORKER,
            *env,
            "node",
            "/opt/agent/native.mjs",
            timeout=self.limits.lifetime,
            workdir="/work",
            text=True,
            bufsize=1,
        )
        try:
            yield _Channel(proc, self.box.object_id)
        finally:
            if await proc.poll.aio() is None:
                proc.stdin.write_eof()
                await proc.stdin.drain.aio()


class _Channel:
    def __init__(self, proc, sandbox_id):
        self.sandbox_id = sandbox_id
        self.proc = proc
        self.lines = aiter(proc.stdout)

    async def send(self, data):
        self.proc.stdin.write((json.dumps(data) + "\n").encode())
        await self.proc.stdin.drain.aio()

    async def receive(self):
        line = await anext(self.lines, None)
        if not line:
            raise RuntimeError("Sandbox agent stopped unexpectedly")
        if len(line) > 1024 * 1024:
            raise ValueError("Oversized agent message")
        return json.loads(line)
