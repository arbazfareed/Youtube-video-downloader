"""Evidence-based, local Wi-Fi problem trend analysis."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime

@dataclass(frozen=True)
class ProblemSample:
    timestamp: str
    connected: bool
    ssid: str
    signal_percent: int | None
    dns_ok: bool | None
    ping_replies: int
    ping_average_ms: float | None
    health_status: str

class WifiProblemPredictor:
    """Bounded heuristic analysis of observed symptoms, not guaranteed forecasting."""
    def __init__(self, max_samples: int = 40) -> None:
        if max_samples < 2:
            raise ValueError("max_samples must be at least 2")
        self.max_samples = max_samples
        self.samples: list[ProblemSample] = []
        self.events: list[str] = []

    @property
    def sample_count(self) -> int:
        return len(self.samples)

    def observe(self, observation: dict[str, object], timestamp: datetime | None = None) -> ProblemSample:
        connected = bool(observation.get("connected"))
        raw_signal = observation.get("signal_percent")
        signal = None if raw_signal is None else max(0, min(100, int(raw_signal)))
        raw_latency = observation.get("ping_average_ms")
        latency = None if raw_latency is None else max(0.0, float(raw_latency))
        dns_value = observation.get("dns_ok")
        dns_ok = dns_value if isinstance(dns_value, bool) else None
        sample = ProblemSample(
            timestamp=(timestamp or datetime.now().astimezone()).astimezone().isoformat(timespec="seconds"),
            connected=connected, ssid=str(observation.get("ssid") or ""),
            signal_percent=signal, dns_ok=dns_ok,
            ping_replies=max(0, min(5, int(observation.get("ping_replies", 0) or 0))),
            ping_average_ms=latency, health_status=str(observation.get("health_status") or ""),
        )
        previous = self.samples[-1] if self.samples else None
        if previous:
            if previous.connected and not connected:
                self.events.append(f"{sample.timestamp} — Wi-Fi disconnected.")
            elif not previous.connected and connected:
                self.events.append(f"{sample.timestamp} — Wi-Fi reconnected.")
            elif previous.ssid and sample.ssid and previous.ssid.casefold() != sample.ssid.casefold():
                self.events.append(f"{sample.timestamp} — Connected network changed.")
            if previous.signal_percent is not None and signal is not None and signal <= 35 < previous.signal_percent:
                self.events.append(f"{sample.timestamp} — Signal entered the weak range.")
            if previous.dns_ok is True and dns_ok is False:
                self.events.append(f"{sample.timestamp} — DNS lookup began failing.")
        self.samples.append(sample)
        self.samples = self.samples[-self.max_samples:]
        self.events = self.events[-self.max_samples:]
        return sample

    def assessment(self) -> dict[str, object]:
        if not self.samples:
            return {"risk": "unknown", "score": 0, "findings": ["No samples collected yet."], "recommendations": []}
        latest = self.samples[-1]
        recent = self.samples[-min(6, len(self.samples)):]
        score, findings, advice = 0, [], []
        if not latest.connected:
            score += 60
            findings.append("Wi-Fi is currently disconnected.")
            advice.append("Check router power and reconnect to your usual network.")
        else:
            signals = [s.signal_percent for s in recent if s.signal_percent is not None]
            weak = sum(v <= 35 for v in signals)
            if signals and weak >= max(2, (len(signals) + 1) // 2):
                score += 30
                findings.append(f"Weak signal appeared in {weak} of {len(signals)} measurable recent samples.")
                advice.append("Move closer to the router and check for walls or interference.")
            elif signals and signals[-1] <= 35:
                score += 12
                findings.append("The latest signal reading is weak.")
                advice.append("Try a closer position and observe whether signal improves.")
            dns_failures = sum(s.dns_ok is False for s in recent)
            if dns_failures >= 2:
                score += 30
                findings.append(f"DNS lookup failed in {dns_failures} recent samples.")
                advice.append("Review configured DNS servers and router settings; a change is not automatically an attack.")
            elif dns_failures == 1:
                score += 10
                findings.append("One DNS lookup failure was observed; confirm with another sample.")
                advice.append("Repeat the check before changing DNS settings.")
            ping_failures = sum(s.ping_replies == 0 for s in recent if s.dns_ok is True)
            if ping_failures >= 2:
                score += 12
                findings.append("ICMP replies were absent in multiple samples despite successful DNS.")
                advice.append("Check routing or firewall behavior; some networks block ping.")
            latencies = [s.ping_average_ms for s in recent if s.ping_average_ms is not None]
            if len(latencies) >= 3 and sum(v >= 180 for v in latencies) >= 2:
                score += 18
                findings.append("High ping latency (180 ms or more) recurred across recent samples.")
                advice.append("Pause heavy network activity and compare latency again.")
        if len(recent) >= 3:
            drops = sum(1 for before, after in zip(recent, recent[1:])
                        if before.signal_percent is not None and after.signal_percent is not None
                        and before.signal_percent - after.signal_percent >= 20)
            if drops:
                score += min(15, drops * 8)
                findings.append(f"Large signal drops occurred {drops} time(s) in the recent sample window.")
                advice.append("Check movement, interference, or adapter placement.")
        score = min(100, score)
        risk = "high" if score >= 60 else "medium" if score >= 30 else "low"
        if not findings:
            findings.append("No repeated warning pattern is visible in the collected samples.")
            advice.append("Keep monitoring; a short healthy sample window cannot guarantee future stability.")
        return {"risk": risk, "score": score, "findings": findings, "recommendations": list(dict.fromkeys(advice))}

    def report_lines(self) -> list[str]:
        result = self.assessment()
        if not self.samples:
            return ["Smart Wi-Fi Problem Predictor", "No samples yet. Start monitoring to collect evidence."]
        latest = self.samples[-1]
        signal = f"{latest.signal_percent}%" if latest.signal_percent is not None else "unknown"
        dns = "OK" if latest.dns_ok is True else "failed" if latest.dns_ok is False else "unknown"
        lines = ["Smart Wi-Fi Problem Predictor",
            f"Current assessment: {str(result['risk']).upper()} risk (evidence score {result['score']}/100).",
            f"Latest link: {'connected' if latest.connected else 'disconnected'} · signal {signal} · DNS {dns}.",
            f"Samples analyzed: {len(self.samples)} (maximum {self.max_samples}, in-memory only).",
            "Observed evidence:"]
        lines.extend(f"• {x}" for x in result["findings"])
        lines.append("Suggested next steps:")
        lines.extend(f"• {x}" for x in result["recommendations"])
        lines.append("Recent events:")
        lines.extend(self.events[-8:] or ["No connection changes observed."])
        lines.extend(["Risk is a heuristic summary of observed symptoms, not a guaranteed prediction or proof of an attack.",
            "ICMP may be blocked; failed ping alone is not proof of internet failure.",
            "Only local connection metadata and bounded DNS/ICMP checks are used. No passwords, traffic contents, or persistent logs are accessed."])
        return lines

def build_report(predictor: WifiProblemPredictor) -> list[str]:
    return predictor.report_lines()
