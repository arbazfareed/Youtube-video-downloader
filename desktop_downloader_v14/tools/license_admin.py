"""Offline administration tool for issuing device-bound premium codes."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from license_manager import (
    KNOWN_FEATURES,
    generate_private_key,
    issue_license,
    issue_subscription,
    private_key_pem,
    public_key_pem,
)


def generate_keys(private_path: Path, public_path: Path) -> None:
    private_key = generate_private_key()
    private_path.parent.mkdir(parents=True, exist_ok=True)
    public_path.parent.mkdir(parents=True, exist_ok=True)
    private_path.write_bytes(private_key_pem(private_key))
    public_path.write_bytes(public_key_pem(private_key))
    private_path.chmod(0o600)
    print(f"Private key: {private_path}")
    print(f"Public key:  {public_path}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate license keys and issue signed premium codes.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate-keys")
    generate.add_argument("--private", required=True, type=Path)
    generate.add_argument("--public", required=True, type=Path)

    issue = subparsers.add_parser("issue")
    issue.add_argument("--private", required=True, type=Path)
    issue.add_argument("--device", required=True)
    expiry_group = issue.add_mutually_exclusive_group(required=False)
    expiry_group.add_argument("--expires", help="Fixed YYYY-MM-DD expiry")
    expiry_group.add_argument(
        "--duration-days",
        type=int,
        help="Subscription starts on customer activation",
    )
    issue.add_argument(
        "--duration",
        choices=("1-month", "3-month", "6-month", "1-year"),
        help="Named subscription duration",
    )
    expiry_group.add_argument(
        "--duration-seconds",
        type=int,
        help="Exact short subscription duration in seconds",
    )
    issue.add_argument("--customer", default="")
    issue.add_argument("--features", default="*", help="Comma-separated features or *")
    issue.add_argument(
        "--list-features",
        action="store_true",
        help="Print known feature names and exit.",
    )

    args = parser.parse_args()
    if args.command == "generate-keys":
        generate_keys(args.private, args.public)
        return 0
    if args.list_features:
        print("\n".join(KNOWN_FEATURES))
        return 0
    if args.duration:
        duration_days = {
            "1-month": 30,
            "3-month": 90,
            "6-month": 180,
            "1-year": 365,
        }[args.duration]
        if args.duration_days or args.duration_seconds or args.expires:
            parser.error("--duration cannot be combined with another expiry option")
        args.duration_days = duration_days
    if not any((args.expires, args.duration_days, args.duration_seconds, args.duration)):
        parser.error("Choose --expires, --duration, --duration-days, or --duration-seconds")
    key_data = args.private.read_bytes()
    features = (
        ["*"]
        if args.features.strip() == "*"
        else [value.strip() for value in args.features.split(",") if value.strip()]
    )
    if args.duration_seconds:
        code = issue_subscription(
            key_data,
            target_device=args.device,
            duration_seconds=args.duration_seconds,
            features=features,
            customer=args.customer,
        )
    elif args.duration_days:
        code = issue_subscription(
            key_data,
            target_device=args.device,
            duration_days=args.duration_days,
            features=features,
            customer=args.customer,
        )
    else:
        code = issue_license(
            key_data,
            target_device=args.device,
            expires=args.expires,
            features=features,
            customer=args.customer,
        )
    print(code)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
