"""Durable, fail-closed ownership of one study model container and GPU lease."""

from __future__ import annotations

import argparse
import ctypes
import fcntl
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Sequence

from matric_eval.studies.device_memory import (
    assert_free_from_status,
    foreign_intrusions,
    legacy_record_reservation_mib,
)
from matric_eval.studies.gpu import GpuAllocation
from matric_eval.studies.preflight import (
    execute_plan,
    execute_target_checks,
    validate_admission,
)
from matric_eval.studies.run_status import RunStatus

DISPATCH_ADMISSION_MAX_AGE_SECONDS = 300


class BrokerRejected(RuntimeError):
    """The broker returned a well-formed, terminal rejection response."""


def process_identity(pid: int) -> dict[str, Any] | None:
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        if fields[0] == "Z":
            return None
        return {
            "pid": pid,
            "start_ticks": fields[19],
            "boot_id": boot(),
            "host": socket.gethostname(),
        }
    except FileNotFoundError:
        return None


def alive(identity: dict[str, Any]) -> bool:
    return process_identity(identity["pid"]) == identity


def _pidfd_open(pid: int) -> int:
    """Open a pidfd even when the Python runtime omits its optional wrapper."""
    native = getattr(os, "pidfd_open", None)
    if native is not None:
        return int(native(pid))
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        operation = libc.pidfd_open
    except AttributeError as error:
        raise RuntimeError("this Linux runtime does not provide pidfd_open") from error
    operation.argtypes = (ctypes.c_int, ctypes.c_uint)
    operation.restype = ctypes.c_int
    descriptor = int(operation(pid, 0))
    if descriptor < 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))
    return descriptor


def _pidfd_send_signal(descriptor: int, signum: int) -> None:
    """Signal a pidfd through libc when Python lacks pidfd_send_signal."""
    native = getattr(signal, "pidfd_send_signal", None)
    if native is not None:
        native(descriptor, signum)
        return
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        operation = libc.pidfd_send_signal
    except AttributeError as error:
        raise RuntimeError("this Linux runtime does not provide pidfd_send_signal") from error
    operation.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint)
    operation.restype = ctypes.c_int
    if operation(descriptor, signum, None, 0) < 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))


def atomic(path: Path, value: dict[str, Any]) -> None:
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(name).unlink(missing_ok=True)


def boot() -> str:
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


#: Verbs that can force the broker to unload its own lanes before answering.
#: `prepare` returns a scoped lease to pending, which blocks its cards, so it
#: carries the same eviction cost as `acquire` and must not be held to the quick
#: control-request budget. See issue 222.
RECLAIMING_ACTIONS = frozenset({"acquire", "prepare"})

#: Budget for a broker call that only reads or updates state.
CONTROL_TIMEOUT_SECONDS = 10.0


def call_timeout(action: str, acquire_timeout: float) -> float:
    """Seconds to allow a broker verb, by whether it can reclaim capacity."""
    return acquire_timeout if action in RECLAIMING_ACTIONS else CONTROL_TIMEOUT_SECONDS


class Broker:
    def __init__(self, path: str, acquire_timeout: float = 10) -> None:
        if not 0 < acquire_timeout <= 300:
            raise ValueError("broker acquire timeout must be in (0, 300] seconds")
        self.path = path
        self.acquire_timeout = acquire_timeout

    def call(self, action: str, **fields: Any) -> dict[str, Any]:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(call_timeout(action, self.acquire_timeout))
            client.connect(self.path)
            client.sendall(json.dumps({"action": action, **fields}).encode() + b"\n")
            with client.makefile("rb") as stream:
                result = json.loads(stream.readline(1024 * 1024))
        if not isinstance(result, dict):
            raise RuntimeError(f"broker {action} returned an invalid response")
        if result.get("ok") is False:
            # A structured response is a terminal acknowledgment from the
            # synchronous control request. Error details may echo lease tokens,
            # so distinguish the outcome without persisting or printing them.
            if not all(
                isinstance(result.get(field), str) and result[field].strip()
                for field in ("error", "error_type")
            ):
                raise RuntimeError(f"broker {action} returned an invalid rejection")
            raise BrokerRejected(f"broker {action} rejected request")
        if result.get("ok") is not True:
            raise RuntimeError(f"broker {action} returned an invalid response")
        return result


class Docker:
    def __init__(self, host: str, timeout: float = 30) -> None:
        self.host = host
        self.timeout = timeout

    def command(self, *args: str) -> list[str]:
        return ["docker", "--host", self.host, *args]

    def inspect(self, name: str) -> dict[str, Any] | None:
        result = subprocess.run(
            self.command("container", "ls", "-a", "--no-trunc", "--format", "{{.Names}}"),
            check=True,
            capture_output=True,
            text=True,
            timeout=self.timeout,
        )
        if name not in result.stdout.splitlines():
            return None
        payload: list[dict[str, Any]] = json.loads(
            subprocess.check_output(self.command("inspect", name), timeout=self.timeout)
        )
        return payload[0]

    def stop(self, identifier: str) -> None:
        subprocess.run(
            self.command("stop", "--time", "10", identifier),
            check=True,
            capture_output=True,
            timeout=self.timeout,
        )

    def remove(self, identifier: str) -> None:
        subprocess.run(
            self.command("rm", identifier), check=True, capture_output=True, timeout=self.timeout
        )

    def cuda(self) -> list[tuple[str, int]]:
        output = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-compute-apps=gpu_uuid,pid",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=self.timeout,
        )
        return [
            (row.split(",")[0].strip(), int(row.split(",")[1]))
            for row in output.splitlines()
            if row.strip()
        ]

    def cgroup(self, pid: int) -> str:
        return Path(f"/proc/{pid}/cgroup").read_text()


def acquisition_settled(record: dict[str, Any]) -> bool:
    """Absence proves nothing about an RPC that may still create a lease.

    Legacy completion alone is not evidence. A persisted lease identity or
    release acknowledgment does establish that the single acquisition finished.
    """
    outcome = record.get("acquisition_outcome")
    if outcome is not None:
        return outcome in {"not-sent", "acknowledged", "rejected"}
    return bool(record.get("lease_sha256") or record.get("lease_release_acknowledged_at"))


def _baseline_for_token(status: dict[str, Any], token: str) -> dict[str, int]:
    """The foreign allocations the broker saw when it granted this lease."""
    for lease in status.get("leases") or []:
        if isinstance(lease, dict) and lease.get("token") == token:
            baseline = lease.get("foreign_baseline") or {}
            return {str(k): int(v) for k, v in baseline.items() if isinstance(v, int)}
    return {}


def record_allocation(record: dict[str, Any]) -> GpuAllocation:
    """Read a native lifecycle allocation or its version-one list compatibility form."""
    payload = record.get("gpu_allocation")
    if payload is None:
        allocation = GpuAllocation(
            gpu_uuids=tuple(record["gpu_uuids"]),
            memory_mib=record.get("requested_mib", legacy_record_reservation_mib()),
        )
        return allocation
    if not isinstance(payload, dict):
        raise RuntimeError("persisted GPU allocation must be an object")
    allocation = GpuAllocation.from_dict(payload)
    if list(allocation.gpu_uuids) != record.get("gpu_uuids"):
        raise RuntimeError("persisted GPU allocation UUID views disagree")
    if allocation.memory_mib != record.get("requested_mib"):
        raise RuntimeError("persisted GPU allocation memory views disagree")
    if allocation.fingerprint() != record.get("gpu_allocation_sha256"):
        raise RuntimeError("persisted GPU allocation fingerprint disagrees")
    return allocation


class ResourceLifecycle:
    """The directory is private; record.json contains no lease token.

    A single flock serializes launch and reconciliation. An acquiring intent is
    committed before the RPC, so a lost acknowledgment can be recovered by the
    attempt-unique owner. New attempts in the same directory cannot bypass an
    unresolved obligation.
    """

    def __init__(self, directory: Path, broker: Broker, docker: Docker) -> None:
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if directory.stat().st_mode & 0o077:
            raise ValueError("resource directory must be private (0700)")
        self.broker, self.docker = broker, docker
        self.path = directory / "record.json"
        self.private = directory / "lease.private.json"
        self.lock = (directory / "lock").open("a+")
        os.chmod(directory / "lock", 0o600)
        fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.record: dict[str, Any] = (
            json.loads(self.path.read_text()) if self.path.exists() else {}
        )

    def close(self) -> None:
        self.lock.close()

    def note_reason(self, reason: str) -> None:
        """Record why a run is failing, keeping the first and most specific cause.

        A later, vaguer writer must not bury the original diagnosis: the heartbeat
        worker names `foreign_allocation_on_leased_device`, then self-raises
        SIGTERM, so the outer handler would otherwise relabel it `InterruptedError`.
        See issue 219.
        """
        if not self.record.get("reason"):
            self.save(reason=reason)

    def save(self, **fields: Any) -> None:
        self.record.update(fields)
        atomic(self.path, self.record)
        status_directory = os.environ.get("MATRIC_RUN_STATUS_DIR") or self.record.get(
            "status_directory"
        )
        if status_directory:
            with RunStatus(Path(status_directory)).update() as status:
                if (status["run_id"], status["attempt_id"]) != (
                    self.record["run_id"],
                    self.record["attempt_id"],
                ):
                    raise ValueError("resource status run/attempt mismatch")
                status["resources"] = {
                    "resource_id": self.record["resource_id"],
                    "record": str(self.path),
                    "state": self.record["state"],
                    "cleanup": self.record["cleanup"],
                }

    def prepare(
        self,
        run_id: str,
        attempt_id: str,
        gpu: str | Sequence[str] | GpuAllocation,
        owner: str,
        *,
        memory_mib: int,
        topology_policy: str | None = None,
    ) -> None:
        if self.record:
            raise RuntimeError(
                "resource directory already used; reconcile and use a new attempt directory"
            )
        if not run_id or not attempt_id:
            raise ValueError("run and attempt are required")
        if isinstance(gpu, GpuAllocation):
            allocation = gpu
        else:
            gpu_uuids = (gpu,) if isinstance(gpu, str) else tuple(gpu)
            allocation = GpuAllocation(
                gpu_uuids=gpu_uuids,
                memory_mib=memory_mib,
                topology_policy=topology_policy,
            )
        identity = uuid.uuid4().hex
        self.save(
            schema="matric-eval.resource-lifecycle/2",
            run_id=run_id,
            attempt_id=attempt_id,
            resource_id=identity,
            owner=f"{owner}:{identity}",
            gpu_allocation=allocation.to_dict(),
            gpu_allocation_sha256=allocation.fingerprint(),
            gpu_uuids=list(allocation.gpu_uuids),
            requested_mib=allocation.memory_mib,
            container=f"matric-{identity}",
            status_directory=os.environ.get("MATRIC_RUN_STATUS_DIR"),
            controller_type="process",
            controller=process_identity(os.getpid()),
            controller_unit=None,
            host=socket.gethostname(),
            readiness=str(self.directory / f"{identity}.ready"),
            boot_id=boot(),
            state="planned",
            cleanup="pending",
            cuda_pids=[],
            cuda_allocations=[],
            surviving_cuda_allocations=[],
            acquisition_outcome="not-sent",
        )

    def _lease_foreign_baseline(self, token: str) -> dict[str, int]:
        try:
            return _baseline_for_token(self.broker.call("status"), token)
        except (OSError, ValueError, RuntimeError):
            return {}

    def _owned_cuda_pids(self, gpu_uuids: Sequence[str]) -> set[int] | None:
        """The study's own CUDA processes on the leased cards, or None if unknown.

        Mirrors the ownership test used before teardown: a CUDA pid is ours when
        its cgroup names our container. This must be resolved live, because the
        container allocates only after the lease is granted, which is why the
        broker's per-lease baseline cannot cover it.

        Returns None when ownership cannot be established. The caller then skips
        the intrusion check for that tick rather than treating a transient docker
        error as a foreign allocation — failing open for one 30s tick is far
        cheaper than killing a loaded study.
        """
        try:
            info = self.docker.inspect(self.record["container"])
            if info is None:
                return None
            identifier = info["Id"]
            leased = set(gpu_uuids)
            owned: set[int] = set()
            for gpu, pid in self.docker.cuda():
                if gpu not in leased:
                    continue
                try:
                    if identifier in self.docker.cgroup(pid):
                        owned.add(pid)
                except OSError:
                    # The process exited between listing and inspection.
                    continue
            return owned
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            return None

    def acquire(self, mib: int | None = None) -> str:
        allocation = record_allocation(self.record)
        requested_mib = allocation.memory_mib
        if mib is not None and mib != requested_mib:
            raise RuntimeError("aggregate memory differs from the persisted allocation intent")
        with (self.directory.parent / ".allocation.lock").open("a+") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX)
            return self._acquire(requested_mib)

    def _acquire(self, mib: int) -> str:
        if self.record.get("acquisition_outcome") != "not-sent":
            raise RuntimeError("acquisition already attempted; reconcile before a new attempt")
        for candidate in self.directory.parent.glob("*/record.json"):
            if candidate == self.path:
                continue
            existing = json.loads(candidate.read_text())
            if existing.get("cleanup") != "complete" or not acquisition_settled(existing):
                try:
                    existing_allocation = record_allocation(existing)
                except (KeyError, TypeError, ValueError, RuntimeError) as error:
                    raise RuntimeError(
                        "another attempt has invalid unresolved allocation evidence"
                    ) from error
                if set(existing_allocation.gpu_uuids) & set(self.record["gpu_uuids"]):
                    raise RuntimeError("another attempt has an unresolved cleanup obligation")
        # Persist before sending: timeout, cancellation, malformed responses and
        # process death all leave an unresolved, possibly still running request.
        self.save(state="acquiring", acquisition_outcome="unknown")
        try:
            response = self.broker.call(
                "acquire",
                owner=self.record["owner"],
                requested_mib=mib,
                ttl=300,
                gpu_uuids=self.record["gpu_uuids"],
            )
        except BrokerRejected:
            self.save(
                state="acquisition-rejected",
                acquisition_outcome="rejected",
                acquisition_rejection_acknowledged_at=time.time(),
            )
            raise
        lease = response["lease"]
        self.accept_lease(lease)
        return str(lease["token"])

    def accept_lease(self, lease: dict[str, Any]) -> None:
        allocation = record_allocation(self.record)
        if lease["owner"] != self.record["owner"] or lease["gpu_uuids"] != list(
            allocation.gpu_uuids
        ):
            raise RuntimeError("broker lease ownership mismatch")
        if ("requested_mib" in lease or "gpu_allocation" in self.record) and lease.get(
            "requested_mib"
        ) != allocation.memory_mib:
            raise RuntimeError("broker lease aggregate memory mismatch")
        atomic(self.private, {"token": lease["token"]})
        self.save(
            state="leased",
            acquisition_outcome="acknowledged",
            lease_sha256=hashlib.sha256(lease["token"].encode()).hexdigest(),
        )

    def owned_lease(self) -> dict[str, Any] | None:
        leases = self.broker.call("status")["leases"]
        matches = [lease for lease in leases if lease.get("owner") == self.record["owner"]]
        if len(matches) > 1:
            raise RuntimeError("ambiguous lease ownership")
        if not matches:
            return None
        lease = matches[0]
        allocation = record_allocation(self.record)
        if lease["gpu_uuids"] != list(allocation.gpu_uuids):
            raise RuntimeError("lease scope changed")
        if ("requested_mib" in lease or "gpu_allocation" in self.record) and lease.get(
            "requested_mib"
        ) != allocation.memory_mib:
            raise RuntimeError("lease aggregate memory changed")
        if (
            self.private.exists()
            and json.loads(self.private.read_text())["token"] != lease["token"]
        ):
            raise RuntimeError("lease token changed")
        return lease  # type: ignore[no-any-return]

    def launcher_members(self) -> list[dict[str, Any]]:
        """Identify live members even after the session leader exits.

        Inherited attempt identity is required even for a surviving leader;
        unknown or reused groups fail closed before any signal is delivered.
        """
        launcher = self.record.get("launcher")
        if not launcher or launcher["boot_id"] != boot():
            return []
        if launcher["host"] != socket.gethostname():
            raise RuntimeError("launcher belongs to another host")
        members = []
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
                if fields[0] == "Z" or launcher["pid"] not in (int(fields[2]), int(fields[3])):
                    continue
                identity = process_identity(int(entry.name))
                if identity is None:
                    continue
                marker = ("MATRIC_RESOURCE_ID=" + self.record["resource_id"]).encode()
                try:
                    environment = (entry / "environ").read_bytes().split(b"\0")
                except OSError:
                    # Exit can revoke access to environ while stat still exists.
                    # Only proven death is harmless; a live or reused PID stays
                    # an unresolved ownership obligation.
                    if process_identity(int(entry.name)) is None:
                        continue
                    raise
                if marker not in environment:
                    if process_identity(int(entry.name)) is None:
                        continue
                    raise RuntimeError("orphan launcher ownership cannot be established")
                members.append(identity)
            except FileNotFoundError:
                continue
        return members

    def stop_launcher(self) -> None:
        """Signal pinned process identities and prove the entire session extinct."""
        for signum, grace in ((signal.SIGTERM, 10), (signal.SIGKILL, 5)):
            deadline = time.monotonic() + grace
            signaled: set[tuple[int, str]] = set()
            while members := self.launcher_members():
                self.save(
                    cuda_pids=sorted(
                        set(self.record["cuda_pids"]) | {member["pid"] for member in members}
                    )
                )
                for member in members:
                    identity_key = (member["pid"], member["start_ticks"])
                    if identity_key in signaled:
                        continue
                    try:
                        descriptor = _pidfd_open(member["pid"])
                    except ProcessLookupError:
                        continue
                    try:
                        # pidfd pins signal delivery; the recheck rejects PID reuse
                        # between enumeration and opening the descriptor.
                        if process_identity(member["pid"]) != member:
                            continue
                        _pidfd_send_signal(descriptor, signum)
                        signaled.add(identity_key)
                    except ProcessLookupError:
                        pass
                    finally:
                        os.close(descriptor)
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
            if not self.launcher_members():
                self.save(launcher_extinct_at=time.time())
                return
        raise RuntimeError("owned launcher descendants remain alive")

    def reconcile(self, *, recover_storage: bool = True) -> bool:
        if not self.record:
            return True
        try:
            allocation = record_allocation(self.record)
            if self.record.get("host", socket.gethostname()) != socket.gethostname():
                raise RuntimeError("reconciliation requires the owning host")
            if self.record.get("cleanup") == "complete" and acquisition_settled(self.record):
                if recover_storage:
                    from matric_eval.studies.storage_lifecycle import recover_resource_storage

                    recover_resource_storage(self)
                return True
            self.save(state="cleanup-pending", cleanup="pending")
            self.stop_launcher()
            info = self.docker.inspect(self.record["container"])
            owned_pids = (
                set(self.record["cuda_pids"]) if self.record["boot_id"] == boot() else set()
            )
            observed_allocations: set[tuple[str, int]] = set()
            if info is not None:
                if (
                    info["Config"].get("Labels", {}).get("matric.resource")
                    != self.record["resource_id"]
                ):
                    raise RuntimeError("container ownership mismatch")
                identifier = info["Id"]
                if self.record.get("container_id") and self.record["container_id"] != identifier:
                    raise RuntimeError("container identity changed")
                self.save(container_id=identifier, stopped_container_pid=info["State"].get("Pid"))
                # Capture actual per-process CUDA ownership before container teardown.
                for gpu, pid in self.docker.cuda():
                    if gpu in allocation.gpu_uuids and identifier in self.docker.cgroup(pid):
                        owned_pids.add(pid)
                        observed_allocations.add((gpu, pid))
                self.save(
                    cuda_pids=sorted(owned_pids),
                    cuda_allocations=[
                        {"gpu_uuid": gpu, "pid": pid} for gpu, pid in sorted(observed_allocations)
                    ],
                )
                if info["State"]["Running"]:
                    self.docker.stop(identifier)
                after = self.docker.inspect(self.record["container"])
                if after is not None and (after["Id"] != identifier or after["State"]["Running"]):
                    raise RuntimeError("container stop not established")
                # Docker stopped state plus empty container cgroups is the ownership
                # proof; free VRAM is deliberately never used as a release predicate.
                for process in Path("/proc").iterdir():
                    if process.name.isdigit():
                        try:
                            if identifier in self.docker.cgroup(int(process.name)):
                                raise RuntimeError("owned descendant remains alive")
                        except FileNotFoundError:
                            pass
            elif (
                self.record.get("state_before_launch") == "launched"
                and not self.record.get("container_stopped")
                and self.record["boot_id"] == boot()
            ):
                # We never run with --rm; disappearing containers invalidate proof.
                raise RuntimeError("owned container disappeared; cleanup proof unavailable")
            surviving_allocations = [
                {"gpu_uuid": gpu, "pid": pid}
                for gpu, pid in sorted(self.docker.cuda())
                if pid in owned_pids
            ]
            self.save(surviving_cuda_allocations=surviving_allocations)
            if surviving_allocations:
                raise RuntimeError("owned CUDA allocation remains")
            if info is not None:
                self.save(container_stopped=info["Id"])
            self.save(cuda_release_verified_at=time.time())
            lease = self.owned_lease()
            if lease is not None:
                # Recover a lost acquire acknowledgment before release, so a
                # subsequent lost release acknowledgment remains reconcilable.
                self.accept_lease(lease)
                self.broker.call("release", token=lease["token"])
                self.save(lease_release_acknowledged_at=time.time())
                if self.owned_lease() is not None:
                    raise RuntimeError("lease release not established")
            if not acquisition_settled(self.record):
                raise RuntimeError(
                    "acquisition outcome unknown; absent lease is not completion proof"
                )
            private_token = (
                json.loads(self.private.read_text()).get("token") if self.private.exists() else None
            )
            marker_token = lease["token"] if lease is not None else private_token
            if marker_token:
                Path(f"{self.record['readiness']}.{marker_token}.ready").unlink(missing_ok=True)
            if info is not None:
                self.docker.remove(info["Id"])
            self.private.unlink(missing_ok=True)
            Path(self.record["readiness"]).unlink(missing_ok=True)
            # `cleanup="complete"` says teardown succeeded; it says nothing about
            # whether the run did. Clearing `reason` here made every aborted run
            # indistinguishable from a clean one. See issue 219.
            self.save(state="stopped", cleanup="complete")
            if recover_storage:
                from matric_eval.studies.storage_lifecycle import recover_resource_storage

                recover_resource_storage(self)
            return True
        except (
            OSError,
            ValueError,
            KeyError,
            RuntimeError,
            subprocess.SubprocessError,
        ) as error:
            self.note_reason(str(error) if type(error) is RuntimeError else type(error).__name__)
            self.save(state="cleanup-pending", cleanup="pending")
            return False

    def run(
        self,
        command: list[str],
        timeout: float = 900,
        mib: int | None = None,
        *,
        preflight_plan: dict[str, Any],
        storage_plan: dict[str, Any] | None = None,
    ) -> int:
        child = None
        storage = None
        handlers: dict[int, Any] = {}
        heartbeat_stop = threading.Event()
        heartbeat_failed = threading.Event()
        heartbeat_worker = None
        try:
            allocation = record_allocation(self.record)

            def cancel(signum: int, frame: Any) -> None:
                raise InterruptedError(f"cancelled by signal {signum}")

            for signum in (signal.SIGINT, signal.SIGTERM):
                handlers[signum] = signal.signal(signum, cancel)
            if storage_plan is not None:
                from matric_eval.studies.storage_lifecycle import ResidentStorage

                storage = ResidentStorage(storage_plan, self, command)
                storage.admit()
            receipt_directory = storage.session.paths["evidence"] if storage else self.directory
            preflight_plan = {
                **preflight_plan,
                "resource_binding": {
                    "run_id": self.record["run_id"],
                    "attempt_id": self.record["attempt_id"],
                    "gpu_uuids": list(allocation.gpu_uuids),
                    "gpu_allocation": allocation.to_dict(),
                    "gpu_allocation_sha256": allocation.fingerprint(),
                    "command_sha256": hashlib.sha256(json.dumps(command).encode()).hexdigest(),
                },
            }
            admission = execute_plan(
                preflight_plan, receipt_directory / "preflight.json", launch=False
            )
            validate_admission(admission, preflight_plan, DISPATCH_ADMISSION_MAX_AGE_SECONDS)
            self.save(
                preflight_fingerprint=admission["plan_fingerprint"],
                preflight_binding=preflight_plan["resource_binding"],
            )
            token = self.acquire(mib)
            # Free memory, checked before anything launches. The lease-capture
            # check can only compare advertised capacity, because by then the
            # study's own weights are resident; a co-tenant was therefore
            # admitted and OOM-killed mid-load. See issue 213.
            # The broker reservation is aggregate; the launch guard checks each
            # rank. Round up so a non-divisible allocation cannot under-reserve.
            device_count = len(allocation.gpu_uuids)
            required_per_device = (allocation.memory_mib + device_count - 1) // device_count
            assert_free_from_status(
                self.broker.call("status"), allocation.gpu_uuids, required_per_device
            )
            lease_baseline = self._lease_foreign_baseline(token)

            def keep_lease() -> None:
                while not heartbeat_stop.wait(30):
                    try:
                        self.broker.call("heartbeat", token=token)
                        owned = self._owned_cuda_pids(allocation.gpu_uuids)
                        intruders = (
                            foreign_intrusions(
                                self.broker.call("status"),
                                allocation.gpu_uuids,
                                lease_baseline,
                                owned_pids=owned,
                            )
                            if owned is not None
                            else {}
                        )
                        if intruders:
                            # A lease is advisory against the co-resident backend,
                            # so say so plainly rather than let the run surface as
                            # an unexplained readiness timeout.
                            self.note_reason("foreign_allocation_on_leased_device")
                            raise RuntimeError(f"foreign allocation on leased device: {intruders}")
                    except (OSError, ValueError, RuntimeError):
                        heartbeat_failed.set()
                        if not heartbeat_stop.is_set():
                            signal.raise_signal(signal.SIGTERM)
                        return

            heartbeat_worker = threading.Thread(target=keep_lease, daemon=True)
            heartbeat_worker.start()
            env = {
                **os.environ,
                "OLLAMA_UNIFY_GPU_LEASE": token,
                "CUDA_VISIBLE_DEVICES": ",".join(allocation.gpu_uuids),
                "MATRIC_EVAL_GPU_ALLOCATION_JSON": json.dumps(
                    allocation.to_dict(),
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                "MATRIC_RESOURCE_ID": self.record["resource_id"],
            }
            replacements = {
                "{container}": self.record["container"],
                "{resource_id}": self.record["resource_id"],
                "{ready_base}": self.record["readiness"],
            }
            for key, value in replacements.items():
                command = [arg.replace(key, value) for arg in command]
            # Acquisition may block while evidence expires or inputs change.
            # Recheck before recording any launch or opening the dispatch gate.
            validate_admission(admission, preflight_plan, DISPATCH_ADMISSION_MAX_AGE_SECONDS)
            # Persist potential container creation before dispatch. A missing
            # container before dispatch is safe; lost launch acknowledgment stays pending.
            self.save(state="launching", state_before_launch="launched")
            read_fd, write_fd = os.pipe()
            try:
                gate = 'import os,sys; fd=int(sys.argv[1]); ok=os.read(fd,1); os.close(fd); os.execvpe(sys.argv[2],sys.argv[2:],os.environ) if ok == b"1" else sys.exit(125)'
                child = subprocess.Popen(
                    [sys.executable, "-c", gate, str(read_fd), *command],
                    env=env,
                    start_new_session=True,
                    pass_fds=(read_fd,),
                    stdout=storage.log if storage else None,
                    stderr=subprocess.STDOUT if storage else None,
                )
                self.save(state="loading", launcher=process_identity(child.pid))
                if storage:
                    storage.session.check("before-target-load")
                os.write(write_fd, b"1")
                if storage:
                    storage.start()
            finally:
                os.close(read_fd)
                os.close(write_fd)

            deadline, heartbeat = time.monotonic() + timeout, 0.0
            ready = False
            marker = Path(f"{self.record['readiness']}.{token}.ready")
            while child.poll() is None:
                if storage:
                    storage.check_failure()
                if heartbeat_failed.is_set():
                    raise RuntimeError("lease heartbeat failed")
                now = time.monotonic()
                if now >= heartbeat:
                    self.broker.call("heartbeat", token=token)
                    heartbeat = now + 30
                if not ready and marker.exists():
                    value = json.loads(marker.read_text())
                    if value["lease_token_sha256"] != self.record["lease_sha256"]:
                        raise RuntimeError("readiness lease mismatch")
                    self.broker.call("ready", token=token)
                    # `ready` made the lease active, which lets the broker place
                    # its own lanes in the VRAM the ceiling leaves free. `prepare`
                    # returns it to pending, and a pending scoped lease blocks its
                    # cards -- that block is what makes the growth below safe. The
                    # matching `ready` after qualification lifts it again; leaving
                    # the lease pending would hold a co-resident service off the
                    # card for the whole run. A rejection is deliberately left to
                    # propagate: refusing the run is correct when the broker will
                    # not clear the card. See issues 216 and 221.
                    self.broker.call("prepare", token=token)
                    self.save(state="qualifying-target", broker_prepared_at=time.time())
                    target = execute_target_checks(
                        preflight_plan,
                        receipt_directory / "target-preflight.json",
                        admission,
                        # Admission is revalidated against the strict five-minute
                        # dispatch gate immediately before launch. A qualified
                        # model may then consume the full readiness window before
                        # resident checks can run, so that elapsed load time must
                        # not invalidate otherwise-fresh evidence.
                        max_age_seconds=DISPATCH_ADMISSION_MAX_AGE_SECONDS + timeout,
                    )
                    if heartbeat_failed.is_set():
                        raise RuntimeError("lease heartbeat failed during target qualification")
                    if not target["completed"]:
                        raise RuntimeError("resident target preflight failed")
                    # Growth is finished, so lift the block `prepare` put on the
                    # card. See issue 221.
                    self.broker.call("ready", token=token)
                    ready = True
                    info = self.docker.inspect(self.record["container"])
                    if info is None:
                        raise RuntimeError("ready container absent")
                    self.save(
                        state="ready",
                        container_id=info["Id"],
                        container_pid=info["State"].get("Pid"),
                    )
                if not ready and now >= deadline:
                    raise TimeoutError("model readiness timeout")
                time.sleep(0.2)
            if storage:
                storage.check_failure()
            if not ready:
                raise RuntimeError("model exited before readiness")
            return child.returncode
        except BaseException as error:
            # Attribute the cause before unwinding. Only reconcile()'s handler
            # recorded a reason, so anything that aborted the run itself -- a
            # self-raised SIGTERM from a worker, a broker rejection, a readiness
            # timeout -- left `reason` unset and the post-mortem record silent.
            # Three aborts on real hardware were unattributable for exactly this.
            self.note_reason(str(error) if type(error) is RuntimeError else type(error).__name__)
            raise
        finally:
            heartbeat_stop.set()
            if heartbeat_worker is not None:
                heartbeat_worker.join(timeout=11)
            if storage:
                storage.before_cleanup()
            for original_signum, handler in handlers.items():
                signal.signal(original_signum, handler)
            resource_cleanup = self.reconcile(recover_storage=False)
            if storage:
                try:
                    storage.finish(resource_cleanup)
                finally:
                    storage.restore_environment()
            if not resource_cleanup:
                raise RuntimeError("resource cleanup pending; run reconcile before new allocation")
            if child is not None:
                child.wait(timeout=1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["run", "reconcile"])
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--broker-socket", default="/run/ollama-unify/gpu-negotiator.sock")
    parser.add_argument("--docker-host", default="unix:///run/matric-eval-docker.sock")
    parser.add_argument("--preflight-plan", type=Path)
    parser.add_argument("--storage-plan", type=Path)
    parser.add_argument("--broker-acquire-timeout", type=float, default=10)
    parser.add_argument("--run-id")
    parser.add_argument("--attempt-id")
    parser.add_argument("--owner", default="matric-eval")
    parser.add_argument("--gpu", action="append")
    parser.add_argument("--topology-policy")
    parser.add_argument("--ready-timeout", type=float, default=900)
    parser.add_argument("--memory-mib", type=int, default=75000)
    args, command = parser.parse_known_args()
    lifecycle = ResourceLifecycle(
        args.directory,
        Broker(args.broker_socket, args.broker_acquire_timeout),
        Docker(args.docker_host),
    )
    try:
        if args.action == "reconcile":
            return 0 if lifecycle.reconcile() else 1
        if args.preflight_plan is None:
            raise ValueError("run requires --preflight-plan")
        plan = json.loads(args.preflight_plan.read_text())
        lifecycle.prepare(
            args.run_id,
            args.attempt_id,
            tuple(args.gpu or ()),
            args.owner,
            memory_mib=args.memory_mib,
            topology_policy=args.topology_policy,
        )
        command = command[1:] if command[:1] == ["--"] else command
        return lifecycle.run(
            command,
            args.ready_timeout,
            preflight_plan=plan,
            storage_plan=json.loads(args.storage_plan.read_text()) if args.storage_plan else None,
        )
    finally:
        lifecycle.close()


if __name__ == "__main__":
    raise SystemExit(main())
