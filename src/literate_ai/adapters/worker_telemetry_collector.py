"""Bounded Linux native metric collection for live actions and worker hosts.

Measurements declare honest scope and status. Per-action network I/O on Linux
without verified per-job network isolation reports UNSUPPORTED (never host NIC
counters). Worker-host aggregate metrics read /proc and /sys/block under strict
read limits and declare WORKER_HOST scope. Collection never mutates or signals
any job and respects cancellation and deadlines.
"""

from __future__ import annotations

import os
import secrets
import select
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass

from literate_ai.adapters.worker_telemetry_processes import (
    NativeProcessObservationError,
    OriginalProcessObservations,
    _io_record,
    _read_record,
)
from literate_ai.application.worker_telemetry_live import LiveActionObservationTarget
from literate_ai.contracts._validation import int_value
from literate_ai.contracts.identity import ContentIdentity, canonical_identity
from literate_ai.contracts.worker_telemetry import (
    MAX_TELEMETRY_ACTIONS,
    TelemetryMeasurementScope,
    TelemetryMetricName,
    TelemetryMetricStatus,
    WorkerTelemetryMetric,
)

_MAX_HOST_PROC_BYTES = 64 * 1024
_MAX_SUBTREE_PROCESSES = 64
_MAX_SUBTREE_DEPTH = 8
_MAX_SUBTREE_TASKS = 64
_MAX_COUNTER = (1 << 63) - 1
_SECTOR_BYTES = 512
_SORTED_METRIC_NAMES = tuple(sorted(TelemetryMetricName, key=lambda n: n.value))


class TelemetryCollectionCancelled(ValueError):
    """Fixed safe failure when observation collection is cancelled or times out."""


def _new_counter_epoch(kind: str) -> ContentIdentity:
    return canonical_identity(
        {f"telemetry_{kind}_counter_epoch": secrets.token_hex(32)}
    )


def _check_budget(is_cancelled, deadline_ns: int, monotonic_ns) -> None:
    if is_cancelled() or monotonic_ns() >= deadline_ns:
        raise TelemetryCollectionCancelled("worker.telemetry_collection_cancelled")


def _read_bounded_proc(path: str, *, max_bytes: int = _MAX_HOST_PROC_BYTES) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
    try:
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, min(8192, max_bytes - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError("proc_limit")
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _metric(
    name: TelemetryMetricName,
    scope: TelemetryMeasurementScope,
    status: TelemetryMetricStatus,
    value: int | None = None,
) -> WorkerTelemetryMetric:
    return WorkerTelemetryMetric(
        name,
        scope,
        status,
        value if status is TelemetryMetricStatus.MEASURED else None,
    )


def _all_metrics_with_status(
    scope: TelemetryMeasurementScope, status: TelemetryMetricStatus
) -> tuple[WorkerTelemetryMetric, ...]:
    return tuple(_metric(name, scope, status) for name in _SORTED_METRIC_NAMES)


def _parse_stat_with_ppid(content: bytes) -> tuple[int, int, int, int, int, int]:
    """Return (pid, ppid, utime, stime, start_ticks, rss_pages)."""
    pid_raw, separator, tail = content.partition(b" (")
    _, end, fields = tail.rpartition(b") ")
    if not separator or not end:
        raise ValueError("stat_invalid")
    values = fields.split()
    if len(values) < 22 or values[0] in (b"Z", b"X", b"x"):
        raise ValueError("not_live")
    observed = tuple(
        int(v)
        for v in (
            pid_raw,
            values[1],
            values[11],
            values[12],
            values[19],
            values[21],
        )
    )
    if any(v < 0 or v > _MAX_COUNTER for v in observed):
        raise ValueError("stat_invalid")
    return observed


def _read_dir_children(
    proc_dir_fd: int, expected_pid: int, *, max_tasks: int, max_children: int
) -> tuple[int, ...]:
    task_fd = os.open(
        "task",
        os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW,
        dir_fd=proc_dir_fd,
    )
    children: list[int] = []
    seen: set[int] = set()
    try:
        tids = os.listdir(task_fd)
        if len(tids) > max_tasks:
            raise ValueError("task_limit")
        for tid in tids:
            if not tid.isdigit():
                continue
            tid_fd = os.open(
                tid,
                os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW,
                dir_fd=task_fd,
            )
            try:
                raw = _read_record(tid_fd, "children")
            finally:
                os.close(tid_fd)
            for token in raw.split():
                child_pid = int(token)
                if child_pid <= 0 or child_pid == expected_pid:
                    continue
                if child_pid not in seen:
                    seen.add(child_pid)
                    if len(children) >= max_children:
                        raise ValueError("child_limit")
                    children.append(child_pid)
    finally:
        os.close(task_fd)
    return tuple(children)


def _sample_verified_child(
    child_pid: int,
    expected_ppid: int,
    ticks: int,
    page_size: int,
) -> tuple[int, int, int, int, tuple[int, ...]]:
    """Sample one live verified child process and return its counters + children."""
    pidfd = None
    proc_fd = None
    try:
        pidfd = os.pidfd_open(child_pid, 0)
        os.set_inheritable(pidfd, False)
        proc_fd = os.open(
            f"/proc/{child_pid}",
            os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW,
        )
        poll = select.poll()
        poll.register(pidfd, select.POLLIN | select.POLLHUP | select.POLLERR)
        if poll.poll(0):
            raise ValueError("not_live")
        before = _parse_stat_with_ppid(_read_record(proc_fd, "stat"))
        if before[0] != child_pid or before[1] != expected_ppid:
            raise ValueError("ppid_mismatch")
        io = _io_record(_read_record(proc_fd, "io"))
        grandchildren = _read_dir_children(
            proc_fd,
            child_pid,
            max_tasks=_MAX_SUBTREE_TASKS,
            max_children=_MAX_SUBTREE_PROCESSES,
        )
        after = _parse_stat_with_ppid(_read_record(proc_fd, "stat"))
        if poll.poll(0) or before[4] != after[4] or after[1] != expected_ppid:
            raise ValueError("child_changed")
        cpu_ns = (after[2] + after[3]) * 1_000_000_000 // ticks
        rss_bytes = after[5] * page_size
        read_bytes = io[b"read_bytes"]
        write_bytes = io[b"write_bytes"]
        if any(
            v < 0 or v > _MAX_COUNTER
            for v in (cpu_ns, rss_bytes, read_bytes, write_bytes)
        ):
            raise ValueError("counter_limit")
        return cpu_ns, rss_bytes, read_bytes, write_bytes, grandchildren
    finally:
        for fd in (proc_fd, pidfd):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass


def _parse_host_cpu_ticks(content: bytes) -> tuple[int, int]:
    """Return (active_ticks, total_ticks) from Linux /proc/stat."""
    for line in content.splitlines():
        if line.startswith(b"cpu "):
            parts = [int(item) for item in line.split()[1:]]
            if len(parts) < 5 or any(v < 0 for v in parts):
                raise ValueError("stat_invalid")
            user, nice, system, idle, iowait = parts[:5]
            irq = parts[5] if len(parts) > 5 else 0
            softirq = parts[6] if len(parts) > 6 else 0
            steal = parts[7] if len(parts) > 7 else 0
            active = user + nice + system + irq + softirq + steal
            total = active + idle + iowait
            if active > _MAX_COUNTER or total > _MAX_COUNTER:
                raise ValueError("stat_limit")
            return active, total
    raise ValueError("stat_missing")


def _parse_host_memory_used_bytes(content: bytes) -> int:
    values: dict[bytes, int] = {}
    for line in content.splitlines():
        key, separator, rest = line.partition(b":")
        if separator and key in {b"MemTotal", b"MemAvailable"}:
            tokens = rest.strip().split()
            if not tokens:
                raise ValueError("meminfo_invalid")
            values[key] = int(tokens[0]) * 1024
    if b"MemTotal" not in values or b"MemAvailable" not in values:
        raise ValueError("meminfo_missing")
    used = max(0, values[b"MemTotal"] - values[b"MemAvailable"])
    if used > _MAX_COUNTER:
        raise ValueError("meminfo_limit")
    return used


def _parse_host_net_bytes(content: bytes) -> tuple[int, int] | None:
    rx_total = 0
    tx_total = 0
    measured_any = False
    lines = content.splitlines()
    for line in lines[2:]:
        iface_raw, separator, rest = line.partition(b":")
        if not separator:
            continue
        iface = iface_raw.strip()
        if iface == b"lo":
            continue
        cols = rest.split()
        if len(cols) < 16:
            raise ValueError("net_dev_invalid")
        rx = int(cols[0])
        tx = int(cols[8])
        if rx < 0 or tx < 0:
            raise ValueError("net_dev_invalid")
        rx_total += rx
        tx_total += tx
        measured_any = True
    if not measured_any:
        return None
    if rx_total > _MAX_COUNTER or tx_total > _MAX_COUNTER:
        raise ValueError("net_dev_limit")
    return rx_total, tx_total


def _whole_block_devices() -> frozenset[str]:
    try:
        entries = os.listdir("/sys/block")
    except OSError:
        return frozenset()
    devices = set()
    for name in entries[:256]:
        if name.startswith(("loop", "ram", "zram")):
            continue
        devices.add(name)
    return frozenset(devices)


def _parse_host_disk_bytes(
    content: bytes, whole_devices: frozenset[str]
) -> tuple[int, int] | None:
    if not whole_devices:
        return None
    read_bytes = 0
    write_bytes = 0
    measured_any = False
    for line in content.splitlines():
        cols = line.split()
        if len(cols) < 10:
            continue
        device = cols[2].decode("ascii", errors="ignore")
        if device not in whole_devices:
            continue
        sectors_read = int(cols[5])
        sectors_written = int(cols[9])
        if sectors_read < 0 or sectors_written < 0:
            raise ValueError("diskstats_invalid")
        read_bytes += sectors_read * _SECTOR_BYTES
        write_bytes += sectors_written * _SECTOR_BYTES
        measured_any = True
    if not measured_any:
        return None
    if read_bytes > _MAX_COUNTER or write_bytes > _MAX_COUNTER:
        raise ValueError("diskstats_limit")
    return read_bytes, write_bytes


@dataclass(frozen=True, slots=True)
class CollectedActionSample:
    process_start_identity: ContentIdentity
    counter_epoch: ContentIdentity
    metrics: tuple[WorkerTelemetryMetric, ...]


@dataclass(frozen=True, slots=True)
class CollectedHostSample:
    counter_epoch: ContentIdentity
    metrics: tuple[WorkerTelemetryMetric, ...]


@dataclass(slots=True)
class _ActionCounterTracker:
    owner_epoch: ContentIdentity
    counter_epoch: ContentIdentity
    process_start_identity: ContentIdentity
    last_monotonic_ns: int
    last_cumulative: dict[TelemetryMetricName, int]


@dataclass(slots=True)
class _HostCounterTracker:
    counter_epoch: ContentIdentity
    last_active_ticks: int | None
    last_total_ticks: int | None
    last_cumulative: dict[TelemetryMetricName, int]


class LinuxTelemetryCollector:
    """Bounded Linux native collector with honest unsupported/unavailable values.

    Maintains only bounded counter-epoch trackers for active actions (<= 64) and
    one worker-host tracker so cumulative counter resets always advance to a new
    counter_epoch rather than producing negative deltas.
    """

    def __init__(
        self,
        *,
        monotonic_ns=time.monotonic_ns,
        platform_name: str | None = None,
        maximum_tracked_actions: int = MAX_TELEMETRY_ACTIONS,
    ) -> None:
        if not callable(monotonic_ns):
            raise ValueError("worker.telemetry_collector_clock_required")
        int_value(
            maximum_tracked_actions,
            "telemetry.collector_actions",
            minimum=1,
            maximum=MAX_TELEMETRY_ACTIONS,
        )
        self._monotonic_ns = monotonic_ns
        self._platform = sys.platform if platform_name is None else platform_name
        self._maximum_tracked = maximum_tracked_actions
        self._lock = threading.Lock()
        self._action_trackers: dict[ContentIdentity, _ActionCounterTracker] = {}
        self._host_tracker: _HostCounterTracker | None = None

    def _is_linux(self) -> bool:
        return self._platform.startswith("linux") and hasattr(os, "pidfd_open")

    def _next_action_tracker(
        self,
        action_identity: ContentIdentity,
        owner_epoch: ContentIdentity,
        process_start_identity: ContentIdentity,
        now_ns: int,
        measured_cumulative: dict[TelemetryMetricName, int],
    ) -> tuple[ContentIdentity, int | None]:
        """Update bounded per-action epoch state and return (epoch, cpu_util_bp)."""
        with self._lock:
            previous = self._action_trackers.get(action_identity)
            reset = (
                previous is None
                or previous.owner_epoch != owner_epoch
                or previous.process_start_identity != process_start_identity
                or now_ns <= previous.last_monotonic_ns
            )
            if not reset:
                for name, value in measured_cumulative.items():
                    prior = previous.last_cumulative.get(name)
                    if prior is not None and value < prior:
                        reset = True
                        break
            if reset:
                epoch = _new_counter_epoch("action")
                cpu_util_bp = None
            else:
                epoch = previous.counter_epoch
                prev_cpu = previous.last_cumulative.get(TelemetryMetricName.CPU_TIME_NS)
                curr_cpu = measured_cumulative.get(TelemetryMetricName.CPU_TIME_NS)
                elapsed = now_ns - previous.last_monotonic_ns
                if prev_cpu is not None and curr_cpu is not None and elapsed > 0:
                    cores = os.cpu_count() or 1
                    delta = curr_cpu - prev_cpu
                    cpu_util_bp = min(
                        10_000, max(0, round(delta * 10_000 / (elapsed * cores)))
                    )
                else:
                    cpu_util_bp = None
            if (
                action_identity not in self._action_trackers
                and len(self._action_trackers) >= self._maximum_tracked
            ):
                # Evict oldest entry to guarantee bounded memory.
                oldest = next(iter(self._action_trackers))
                del self._action_trackers[oldest]
            self._action_trackers[action_identity] = _ActionCounterTracker(
                owner_epoch=owner_epoch,
                counter_epoch=epoch,
                process_start_identity=process_start_identity,
                last_monotonic_ns=now_ns,
                last_cumulative=dict(measured_cumulative),
            )
            return epoch, cpu_util_bp

    def collect_action(
        self,
        target: LiveActionObservationTarget,
        *,
        is_cancelled=lambda: False,
        deadline_ns: int,
    ) -> CollectedActionSample:
        _check_budget(is_cancelled, deadline_ns, self._monotonic_ns)
        snapshot = target.snapshot
        scope = TelemetryMeasurementScope.PROCESS_SUBTREE
        if not self._is_linux():
            epoch, _ = self._next_action_tracker(
                snapshot.action_identity,
                snapshot.owner_epoch,
                snapshot.fallback_process_start_identity,
                self._monotonic_ns(),
                {},
            )
            return CollectedActionSample(
                process_start_identity=snapshot.fallback_process_start_identity,
                counter_epoch=epoch,
                metrics=_all_metrics_with_status(
                    scope, TelemetryMetricStatus.UNSUPPORTED
                ),
            )

        owner = target.process_observations
        if not isinstance(owner, OriginalProcessObservations):
            epoch, _ = self._next_action_tracker(
                snapshot.action_identity,
                snapshot.owner_epoch,
                snapshot.fallback_process_start_identity,
                self._monotonic_ns(),
                {},
            )
            return CollectedActionSample(
                process_start_identity=snapshot.fallback_process_start_identity,
                counter_epoch=epoch,
                metrics=_all_metrics_with_status(
                    scope, TelemetryMetricStatus.UNAVAILABLE
                ),
            )

        try:
            probes = () if owner.registration_failed else owner.active()
        except NativeProcessObservationError:
            probes = ()

        if not probes:
            epoch, _ = self._next_action_tracker(
                snapshot.action_identity,
                snapshot.owner_epoch,
                snapshot.fallback_process_start_identity,
                self._monotonic_ns(),
                {},
            )
            return CollectedActionSample(
                process_start_identity=snapshot.fallback_process_start_identity,
                counter_epoch=epoch,
                metrics=_all_metrics_with_status(
                    scope, TelemetryMetricStatus.UNAVAILABLE
                ),
            )

        ticks = os.sysconf("SC_CLK_TCK")
        page_size = os.sysconf("SC_PAGE_SIZE")
        if ticks <= 0 or page_size <= 0:
            epoch, _ = self._next_action_tracker(
                snapshot.action_identity,
                snapshot.owner_epoch,
                snapshot.fallback_process_start_identity,
                self._monotonic_ns(),
                {},
            )
            return CollectedActionSample(
                process_start_identity=snapshot.fallback_process_start_identity,
                counter_epoch=epoch,
                metrics=_all_metrics_with_status(
                    scope, TelemetryMetricStatus.UNAVAILABLE
                ),
            )

        total_cpu_ns = 0
        total_rss = 0
        total_read = 0
        total_write = 0
        start_identities: list[str] = []
        visited_pids: set[int] = set()
        complete = True

        for probe in probes:
            _check_budget(is_cancelled, deadline_ns, self._monotonic_ns)
            try:
                sample = probe.sample()
                root_pid, direct_children = probe.direct_children(
                    max_tasks=_MAX_SUBTREE_TASKS,
                    max_children=_MAX_SUBTREE_PROCESSES,
                )
            except NativeProcessObservationError:
                complete = False
                break
            visited_pids.add(root_pid)
            start_identities.append(sample.process_start_identity.uri)
            total_cpu_ns += sample.user_cpu_time_ns + sample.system_cpu_time_ns
            total_rss += sample.rss_estimate_bytes
            total_read += sample.storage_read_bytes
            total_write += sample.storage_write_accounted_bytes

            queue: deque[tuple[int, int, int]] = deque(
                (child_pid, root_pid, 1) for child_pid in direct_children
            )
            while queue:
                _check_budget(is_cancelled, deadline_ns, self._monotonic_ns)
                child_pid, parent_pid, depth = queue.popleft()
                if child_pid in visited_pids:
                    continue
                if (
                    depth > _MAX_SUBTREE_DEPTH
                    or len(visited_pids) >= _MAX_SUBTREE_PROCESSES
                ):
                    complete = False
                    break
                visited_pids.add(child_pid)
                try:
                    c_cpu, c_rss, c_read, c_write, grandchildren = (
                        _sample_verified_child(child_pid, parent_pid, ticks, page_size)
                    )
                except (OSError, ValueError):
                    complete = False
                    break
                total_cpu_ns += c_cpu
                total_rss += c_rss
                total_read += c_read
                total_write += c_write
                for grandchild in grandchildren:
                    if grandchild not in visited_pids:
                        queue.append((grandchild, child_pid, depth + 1))

            if not complete:
                break
            # Re-verify root liveness after walking descendants.
            try:
                recheck = probe.sample()
                if recheck.process_start_identity != sample.process_start_identity:
                    complete = False
                    break
            except NativeProcessObservationError:
                complete = False
                break

        _check_budget(is_cancelled, deadline_ns, self._monotonic_ns)
        now_ns = self._monotonic_ns()
        if not complete or any(
            v > _MAX_COUNTER for v in (total_cpu_ns, total_rss, total_read, total_write)
        ):
            process_start_id = (
                canonical_identity({"action_subtree_starts": sorted(start_identities)})
                if start_identities
                else snapshot.fallback_process_start_identity
            )
            epoch, _ = self._next_action_tracker(
                snapshot.action_identity,
                snapshot.owner_epoch,
                process_start_id,
                now_ns,
                {},
            )
            return CollectedActionSample(
                process_start_identity=process_start_id,
                counter_epoch=epoch,
                metrics=tuple(
                    _metric(
                        name,
                        scope,
                        TelemetryMetricStatus.UNSUPPORTED
                        if name
                        in {
                            TelemetryMetricName.NETWORK_IN_BYTES,
                            TelemetryMetricName.NETWORK_OUT_BYTES,
                        }
                        else TelemetryMetricStatus.UNAVAILABLE,
                    )
                    for name in _SORTED_METRIC_NAMES
                ),
            )

        process_start_id = (
            ContentIdentity.parse_uri(start_identities[0])
            if len(start_identities) == 1
            else canonical_identity({"action_subtree_starts": sorted(start_identities)})
        )
        measured_cumulative = {
            TelemetryMetricName.CPU_TIME_NS: total_cpu_ns,
            TelemetryMetricName.DISK_READ_BYTES: total_read,
            TelemetryMetricName.DISK_WRITTEN_BYTES: total_write,
        }
        epoch, cpu_util_bp = self._next_action_tracker(
            snapshot.action_identity,
            snapshot.owner_epoch,
            process_start_id,
            now_ns,
            measured_cumulative,
        )

        # Build all 7 metrics in canonical sorted order.
        # Network I/O at process-subtree scope is explicitly UNSUPPORTED on Linux
        # because host NIC counters are not attributable to a job without an
        # isolated network namespace or verified native attribution mechanism.
        by_name = {
            TelemetryMetricName.CPU_TIME_NS: _metric(
                TelemetryMetricName.CPU_TIME_NS,
                scope,
                TelemetryMetricStatus.MEASURED,
                total_cpu_ns,
            ),
            TelemetryMetricName.CPU_UTILIZATION_BASIS_POINTS: (
                _metric(
                    TelemetryMetricName.CPU_UTILIZATION_BASIS_POINTS,
                    scope,
                    TelemetryMetricStatus.MEASURED,
                    cpu_util_bp,
                )
                if cpu_util_bp is not None
                else _metric(
                    TelemetryMetricName.CPU_UTILIZATION_BASIS_POINTS,
                    scope,
                    TelemetryMetricStatus.UNAVAILABLE,
                )
            ),
            TelemetryMetricName.DISK_READ_BYTES: _metric(
                TelemetryMetricName.DISK_READ_BYTES,
                scope,
                TelemetryMetricStatus.MEASURED,
                total_read,
            ),
            TelemetryMetricName.DISK_WRITTEN_BYTES: _metric(
                TelemetryMetricName.DISK_WRITTEN_BYTES,
                scope,
                TelemetryMetricStatus.MEASURED,
                total_write,
            ),
            TelemetryMetricName.MEMORY_BYTES: _metric(
                TelemetryMetricName.MEMORY_BYTES,
                scope,
                TelemetryMetricStatus.MEASURED,
                total_rss,
            ),
            TelemetryMetricName.NETWORK_IN_BYTES: _metric(
                TelemetryMetricName.NETWORK_IN_BYTES,
                scope,
                TelemetryMetricStatus.UNSUPPORTED,
            ),
            TelemetryMetricName.NETWORK_OUT_BYTES: _metric(
                TelemetryMetricName.NETWORK_OUT_BYTES,
                scope,
                TelemetryMetricStatus.UNSUPPORTED,
            ),
        }
        return CollectedActionSample(
            process_start_identity=process_start_id,
            counter_epoch=epoch,
            metrics=tuple(by_name[name] for name in _SORTED_METRIC_NAMES),
        )

    def collect_host(
        self,
        *,
        is_cancelled=lambda: False,
        deadline_ns: int,
    ) -> CollectedHostSample:
        _check_budget(is_cancelled, deadline_ns, self._monotonic_ns)
        scope = TelemetryMeasurementScope.WORKER_HOST
        if not self._is_linux():
            with self._lock:
                if self._host_tracker is None:
                    self._host_tracker = _HostCounterTracker(
                        counter_epoch=_new_counter_epoch("host"),
                        last_active_ticks=None,
                        last_total_ticks=None,
                        last_cumulative={},
                    )
                epoch = self._host_tracker.counter_epoch
            return CollectedHostSample(
                counter_epoch=epoch,
                metrics=_all_metrics_with_status(
                    scope, TelemetryMetricStatus.UNSUPPORTED
                ),
            )

        measured_cumulative: dict[TelemetryMetricName, int] = {}
        by_name: dict[TelemetryMetricName, WorkerTelemetryMetric] = {}

        # CPU ticks & time
        active_ticks: int | None = None
        total_ticks: int | None = None
        try:
            ticks_per_sec = os.sysconf("SC_CLK_TCK")
            if ticks_per_sec <= 0:
                raise ValueError("ticks_invalid")
            active_ticks, total_ticks = _parse_host_cpu_ticks(
                _read_bounded_proc("/proc/stat")
            )
            cpu_time_ns = active_ticks * 1_000_000_000 // ticks_per_sec
            if cpu_time_ns > _MAX_COUNTER:
                raise ValueError("cpu_limit")
            measured_cumulative[TelemetryMetricName.CPU_TIME_NS] = cpu_time_ns
            by_name[TelemetryMetricName.CPU_TIME_NS] = _metric(
                TelemetryMetricName.CPU_TIME_NS,
                scope,
                TelemetryMetricStatus.MEASURED,
                cpu_time_ns,
            )
        except (OSError, ValueError):
            by_name[TelemetryMetricName.CPU_TIME_NS] = _metric(
                TelemetryMetricName.CPU_TIME_NS,
                scope,
                TelemetryMetricStatus.UNAVAILABLE,
            )

        _check_budget(is_cancelled, deadline_ns, self._monotonic_ns)

        # Memory bytes
        try:
            mem_used = _parse_host_memory_used_bytes(
                _read_bounded_proc("/proc/meminfo")
            )
            by_name[TelemetryMetricName.MEMORY_BYTES] = _metric(
                TelemetryMetricName.MEMORY_BYTES,
                scope,
                TelemetryMetricStatus.MEASURED,
                mem_used,
            )
        except (OSError, ValueError):
            by_name[TelemetryMetricName.MEMORY_BYTES] = _metric(
                TelemetryMetricName.MEMORY_BYTES,
                scope,
                TelemetryMetricStatus.UNAVAILABLE,
            )

        _check_budget(is_cancelled, deadline_ns, self._monotonic_ns)

        # Disk bytes
        try:
            disk = _parse_host_disk_bytes(
                _read_bounded_proc("/proc/diskstats"),
                _whole_block_devices(),
            )
            if disk is None:
                raise ValueError("disk_unavailable")
            measured_cumulative[TelemetryMetricName.DISK_READ_BYTES] = disk[0]
            measured_cumulative[TelemetryMetricName.DISK_WRITTEN_BYTES] = disk[1]
            by_name[TelemetryMetricName.DISK_READ_BYTES] = _metric(
                TelemetryMetricName.DISK_READ_BYTES,
                scope,
                TelemetryMetricStatus.MEASURED,
                disk[0],
            )
            by_name[TelemetryMetricName.DISK_WRITTEN_BYTES] = _metric(
                TelemetryMetricName.DISK_WRITTEN_BYTES,
                scope,
                TelemetryMetricStatus.MEASURED,
                disk[1],
            )
        except (OSError, ValueError):
            by_name[TelemetryMetricName.DISK_READ_BYTES] = _metric(
                TelemetryMetricName.DISK_READ_BYTES,
                scope,
                TelemetryMetricStatus.UNAVAILABLE,
            )
            by_name[TelemetryMetricName.DISK_WRITTEN_BYTES] = _metric(
                TelemetryMetricName.DISK_WRITTEN_BYTES,
                scope,
                TelemetryMetricStatus.UNAVAILABLE,
            )

        _check_budget(is_cancelled, deadline_ns, self._monotonic_ns)

        # Network bytes (host NIC counters explicitly scoped to WORKER_HOST)
        try:
            net = _parse_host_net_bytes(_read_bounded_proc("/proc/net/dev"))
            if net is None:
                raise ValueError("net_unavailable")
            measured_cumulative[TelemetryMetricName.NETWORK_IN_BYTES] = net[0]
            measured_cumulative[TelemetryMetricName.NETWORK_OUT_BYTES] = net[1]
            by_name[TelemetryMetricName.NETWORK_IN_BYTES] = _metric(
                TelemetryMetricName.NETWORK_IN_BYTES,
                scope,
                TelemetryMetricStatus.MEASURED,
                net[0],
            )
            by_name[TelemetryMetricName.NETWORK_OUT_BYTES] = _metric(
                TelemetryMetricName.NETWORK_OUT_BYTES,
                scope,
                TelemetryMetricStatus.MEASURED,
                net[1],
            )
        except (OSError, ValueError):
            by_name[TelemetryMetricName.NETWORK_IN_BYTES] = _metric(
                TelemetryMetricName.NETWORK_IN_BYTES,
                scope,
                TelemetryMetricStatus.UNAVAILABLE,
            )
            by_name[TelemetryMetricName.NETWORK_OUT_BYTES] = _metric(
                TelemetryMetricName.NETWORK_OUT_BYTES,
                scope,
                TelemetryMetricStatus.UNAVAILABLE,
            )

        with self._lock:
            previous = self._host_tracker
            reset = previous is None
            if not reset:
                for name, value in measured_cumulative.items():
                    prior = previous.last_cumulative.get(name)
                    if prior is not None and value < prior:
                        reset = True
                        break
            if reset:
                epoch = _new_counter_epoch("host")
                cpu_util_bp = None
            else:
                epoch = previous.counter_epoch
                if (
                    active_ticks is not None
                    and total_ticks is not None
                    and previous.last_active_ticks is not None
                    and previous.last_total_ticks is not None
                ):
                    delta_active = active_ticks - previous.last_active_ticks
                    delta_total = total_ticks - previous.last_total_ticks
                    if delta_total > 0 and 0 <= delta_active <= delta_total:
                        cpu_util_bp = min(
                            10_000, max(0, round(delta_active * 10_000 / delta_total))
                        )
                    else:
                        cpu_util_bp = None
                else:
                    cpu_util_bp = None
            self._host_tracker = _HostCounterTracker(
                counter_epoch=epoch,
                last_active_ticks=active_ticks,
                last_total_ticks=total_ticks,
                last_cumulative=dict(measured_cumulative),
            )

        by_name[TelemetryMetricName.CPU_UTILIZATION_BASIS_POINTS] = (
            _metric(
                TelemetryMetricName.CPU_UTILIZATION_BASIS_POINTS,
                scope,
                TelemetryMetricStatus.MEASURED,
                cpu_util_bp,
            )
            if cpu_util_bp is not None
            else _metric(
                TelemetryMetricName.CPU_UTILIZATION_BASIS_POINTS,
                scope,
                TelemetryMetricStatus.UNAVAILABLE,
            )
        )
        return CollectedHostSample(
            counter_epoch=epoch,
            metrics=tuple(by_name[name] for name in _SORTED_METRIC_NAMES),
        )
