"""Local, non-persistent strength assessment for a saved Wi-Fi password."""
from __future__ import annotations

import re


_COMMON = {
    "password", "password1", "12345678", "123456789", "1234567890",
    "qwerty123", "admin123", "letmein123", "welcome123", "iloveyou",
}


def assess_password(password: str, ssid: str = "") -> dict[str, object]:
    """Return a qualitative assessment; never include the supplied secret in output."""
    if not isinstance(password, str):
        raise TypeError("Password must be text.")
    if not password:
        return {
            "score": 0, "grade": "No saved password",
            "findings": ["No password is available for this saved profile."],
            "suggestions": ["Set a unique password on the router before sharing this network."],
        }

    folded = password.casefold()
    findings: list[str] = []
    suggestions: list[str] = []
    score = 0

    length = len(password)
    if length >= 20:
        score += 40
    elif length >= 16:
        score += 34
    elif length >= 12:
        score += 26
    elif length >= 8:
        score += 14
        findings.append("The password meets a basic length threshold but could be longer.")
        suggestions.append("Use at least 16 characters.")
    else:
        score += 4
        findings.append("The password is shorter than 8 characters.")
        suggestions.append("Replace it with a longer passphrase of at least 16 characters.")

    categories = sum((
        bool(re.search(r"[a-z]", password)),
        bool(re.search(r"[A-Z]", password)),
        bool(re.search(r"\d", password)),
        bool(re.search(r"[^A-Za-z0-9]", password)),
    ))
    score += categories * 10
    if categories <= 2:
        findings.append("The password uses a limited mix of character types.")
        suggestions.append("Use a few unrelated words or a mix of letters, numbers, and symbols.")

    if folded in _COMMON or folded in {"123456789012", "qwertyuiop"}:
        score = min(score, 10)
        findings.append("The password matches a commonly used password pattern.")
        suggestions.append("Avoid common passwords, keyboard patterns, and predictable substitutions.")

    if ssid and len(ssid.strip()) >= 3 and ssid.casefold() in folded:
        score = min(score, 35)
        findings.append("The network name appears inside the password.")
        suggestions.append("Do not include the Wi-Fi network name in its password.")

    if len(set(password)) <= 2:
        score = min(score, 15)
        findings.append("The password repeats very few distinct characters.")
        suggestions.append("Avoid repeated characters and simple patterns.")

    if re.search(r"(0123|1234|2345|3456|4567|5678|6789|abcd|qwer)", folded):
        score = min(score, 35)
        findings.append("The password contains a predictable sequence.")
        suggestions.append("Avoid consecutive numbers or keyboard sequences.")

    score = max(0, min(100, score))
    if score >= 80:
        grade = "Strong"
    elif score >= 55:
        grade = "Moderate"
    elif score >= 30:
        grade = "Weak"
    else:
        grade = "Very weak"

    if not findings:
        findings.append("No obvious weak patterns were detected by these local checks.")
    if not suggestions:
        suggestions.append("Keep this password unique and share it only with trusted people.")

    return {
        "score": score,
        "grade": grade,
        "findings": findings,
        "suggestions": suggestions,
    }


def build_report(assessment: dict[str, object]) -> list[str]:
    """Create a safe report that never echoes the password."""
    lines = [
        "Saved Wi-Fi Password Strength",
        f"Assessment: {assessment.get('grade', 'Unknown')} ({assessment.get('score', 0)}/100)",
        "",
        "Findings:",
    ]
    lines.extend(f"• {item}" for item in assessment.get("findings", []))
    lines.extend(["", "Suggestions:"])
    lines.extend(f"• {item}" for item in assessment.get("suggestions", []))
    lines.extend([
        "",
        "This is a local heuristic, not a cryptographic audit or proof against guessing.",
        "The password is not displayed, written to a file, or transmitted by this checker.",
    ])
    return lines
