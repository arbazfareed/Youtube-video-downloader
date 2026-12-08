"""Bounded Windows path-MTU probe using ICMP echo with Don't Fragment."""
from __future__ import annotations

import ipaddress
import re
import subprocess
from dataclasses import dataclass
from typing import Callable

PAYLOAD_SIZES = (1200, 1300, 1400, 1472)
REPEATS = 2
WINDOWS_IP_ICMP_OVERHEAD = 28


@dataclass(frozen=True)
class Probe:
    payload_size: int
    successes: int
    attempts: int = REPEATS

    @property
    def passed(self) -> bool:
        return self.successes == self.attempts


@dataclass(frozen=True)
class MtuResult:
    target: str
    status: str
    probes: tuple[Probe, ...]
    lower_bound: int | None = None
    upper_bound: int | None = None
    detail: str = ""


def validate_target(target: str) -> str:
    """Accept IPv4 addresses or DNS hostnames; reject shell syntax and IPv6."""
    value = str(target or "").strip()
    if not value or len(value) > 253:
        raise ValueError("Enter a valid IPv4 address or host name.")
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        address = None
    if address is not None:
        if address.version != 4:
            raise ValueError("This Windows Don't Fragment diagnostic currently supports IPv4 targets only.")
        return value
    label = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    # Length is checked above; keep quantifier braces out of formatted strings.
    hostname_pattern = label + r"(?:\." + label + r")*"
    if not re.fullmatch(hostname_pattern, value):
        raise ValueError("Enter a valid IPv4 address or DNS host name (no URL or command text).")
    return value

def _windows_ping(target: str, payload_size: int, timeout_ms: int = 1500):
    return subprocess.run(
        ["ping", "-4", "-n", "1", "-w", str(timeout_ms), "-f", "-l", str(payload_size), target],
        capture_output=True, text=True, timeout=(timeout_ms / 1000.0) + 2.0,
        check=False,
    )


def run_mtu_diagnostic(
    target: str = "1.1.1.1",
    runner: Callable[[str, int], object] | None = None,
) -> MtuResult:
    """Probe four bounded payload sizes twice; treat loss/filtering as inconclusive."""
    host = validate_target(target)
    ping = runner or (lambda address, size: _windows_ping(address, size))
    probes: list[Probe] = []
    for size in PAYLOAD_SIZES:
        successes = 0
        for _ in range(REPEATS):
            try:
                completed = ping(host, size)
            except (OSError, subprocess.SubprocessError) as error:
                return MtuResult(host, "inconclusive", tuple(probes),
                                 detail=f"Probe could not run: {error}")
            if getattr(completed, "returncode", 1) == 0:
                successes += 1
        probes.append(Probe(size, successes))

    if not probes[0].passed:
        return MtuResult(
            host, "inconclusive", tuple(probes),
            detail="The smallest test size did not receive two replies. The target may block ICMP or the route may be unstable.",
        )

    outcomes = [probe.passed for probe in probes]
    partial = any(0 < probe.successes < REPEATS for probe in probes)
    first_failure = next((i for i, passed in enumerate(outcomes) if not passed), None)
    later_success = first_failure is not None and any(outcomes[first_failure + 1:])
    if partial or later_success:
        highest = max(
            (p.payload_size + WINDOWS_IP_ICMP_OVERHEAD for p in probes if p.passed),
            default=None,
        )
        return MtuResult(
            host, "inconclusive", tuple(probes), lower_bound=highest,
            detail="Replies were inconsistent across probe sizes. Packet loss or ICMP filtering prevents a reliable MTU estimate.",
        )

    if first_failure is None:
        return MtuResult(
            host, "at_least_1500", tuple(probes), lower_bound=1500,
            detail="All tested sizes, including a 1472-byte ICMP payload, received replies. This supports a 1500-byte path-MTU lower bound for this target.",
        )

    lower = probes[first_failure - 1].payload_size + WINDOWS_IP_ICMP_OVERHEAD
    upper = probes[first_failure].payload_size + WINDOWS_IP_ICMP_OVERHEAD - 1
    return MtuResult(
        host, "possible_size_limit", tuple(probes),
        lower_bound=lower, upper_bound=upper,
        detail="Larger probes stopped receiving replies after smaller probes succeeded. This may indicate a path-MTU or size-based filtering issue; ICMP filtering can produce the same pattern.",
    )


def build_report(result: MtuResult) -> list[str]:
    lines = [
        "Wi-Fi Path MTU & Fragmentation Diagnostic",
        f"Target: {result.target}",
        "Method: Windows ICMP echo with Don't Fragment; four payload sizes, two attempts each.",
    ]
    for probe in result.probes:
        lines.append(f"{probe.payload_size}-byte payload: {probe.successes}/{probe.attempts} replies")
    if result.status == "at_least_1500":
        lines.append("Finding: At least 1500 bytes of path MTU were supported by this target during the test.")
    elif result.status == "possible_size_limit":
        lines.append(
            f"Finding: Possible size-related path limit. Observed boundary is approximately "
            f"{result.lower_bound}–{result.upper_bound} bytes (not a definitive MTU measurement)."
        )
    else:
        lines.append("Finding: Inconclusive. No reliable path-MTU estimate can be made.")
    lines.append(result.detail)
    lines.append(
        "Limitations: ICMP may be blocked, rate-limited, or treated differently from application traffic. "
        "This test does not change MTU settings or prove that Wi-Fi radio interference exists."
    )
    return lines
