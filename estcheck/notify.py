"""Delivery of monitor notifications to a local, signed inbox.

The founder's email hold is in force, so nothing here sends mail. What it does is
make a notification a verifiable artifact rather than a log line: each
notification is signed by the collector key under its own signing domain and
written to a per-tenant inbox file. A recipient who holds the public key can
check that the notification came from this ledger and covers this event, and a
delivery that failed is recorded as failed instead of disappearing.

An inbox is a local file, which is also its limit: it proves the operator
produced a notification, not that any human read it.
"""
import json
import os
from pathlib import Path

from . import config, trust
from .ledger import canonical_json, sha256_hex, utcnow

CHANNEL_LOCAL_INBOX = "local_inbox"
CHANNEL_NONE = "none"
NOTIFICATION_VERSION = 1
SUPPORTED_CHANNELS = (CHANNEL_LOCAL_INBOX, CHANNEL_NONE)


def inbox_dir() -> Path:
    path = config.home() / "inbox"
    path.mkdir(parents=True, exist_ok=True)
    return path


def build_notification(ledger, monitor: dict, event: dict, change: dict | None) -> dict:
    body = {
        "format": "estcheck-monitor-notification",
        "format_version": NOTIFICATION_VERSION,
        "notification_id": event["id"],
        "tenant_id": monitor.get("tenant_id"),
        "monitor_id": monitor["id"],
        "domain": monitor["domain"],
        "event_created_at": event["created_at"],
        "note": event.get("note"),
        "change_id": event.get("change_id"),
        "surface_type": (change or {}).get("surface_type"),
        "change_class": (change or {}).get("change_class"),
        "consequential": bool((change or {}).get("consequential")),
        "ledger_head": ledger.chain_head(),
        "ledger_id": ledger.ledger_id(),
        "written_at": utcnow(),
        "establishes": [
            "this ledger observed a stored change on a monitored surface at this time",
            "a notification for this event was produced for this tenant",
        ],
        "does_not_establish": [
            "that the change makes the counterparty unsafe to transact with",
            "that any human received or read this notification",
        ],
    }
    body["notification_hash"] = sha256_hex(canonical_json(body))
    if ledger.keys.available and ledger.keys._signing_capable():
        body["signature_version"] = trust.SIGNATURE_V2
        body["key_id"] = ledger.keys.key_id()
        body["signature"] = ledger.keys.sign(
            trust.signing_digest(trust.ARTIFACT_MONITOR_NOTIFICATION, trust.SIGNATURE_V2,
                                 body["notification_hash"]))
    else:
        body["signature_version"] = None
        body["key_id"] = ""
        body["signature"] = ""
    return body


def verify_notification(notification: dict, public_key_pem: str) -> dict:
    from cryptography.hazmat.primitives import serialization
    body = {k: v for k, v in notification.items()
            if k not in ("notification_hash", "signature", "key_id", "signature_version")}
    digest = sha256_hex(canonical_json(body))
    if digest != notification.get("notification_hash"):
        return {"ok": False, "reason": "notification hash does not match its contents"}
    public = serialization.load_pem_public_key(public_key_pem.encode())
    signed = trust.verify_artifact(public, trust.ARTIFACT_MONITOR_NOTIFICATION, digest,
                                   notification.get("signature", ""),
                                   int(notification.get("signature_version") or 1))
    return {"ok": bool(signed), "signature_valid": bool(signed),
            "notification_id": notification.get("notification_id"),
            "reason": None if signed else "notification signature does not verify"}


def deliver_local(notification: dict, *, tenant_id: str | None = None) -> dict:
    tenant = tenant_id or notification.get("tenant_id") or "public"
    safe = "".join(ch for ch in tenant if ch.isalnum() or ch in "._-") or "public"
    path = inbox_dir() / f"{safe}.jsonl"
    line = canonical_json(notification) + "\n"
    with open(path, "a") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())
    return {"channel": CHANNEL_LOCAL_INBOX, "recipient": str(path), "status": "delivered",
            "notification_hash": notification["notification_hash"]}


def read_inbox(tenant_id: str, *, public_key_pem: str | None = None) -> dict:
    safe = "".join(ch for ch in tenant_id if ch.isalnum() or ch in "._-") or "public"
    path = inbox_dir() / f"{safe}.jsonl"
    if not path.exists():
        return {"tenant_id": tenant_id, "notifications": [], "path": str(path),
                "reason": "no notifications have been delivered to this tenant"}
    notifications, failures = [], []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            failures.append("unparseable line")
            continue
        if public_key_pem:
            check = verify_notification(record, public_key_pem)
            record["verified"] = check["ok"]
            if not check["ok"]:
                failures.append(check.get("reason"))
        notifications.append(record)
    return {"tenant_id": tenant_id, "notifications": notifications,
            "verification_failures": failures, "path": str(path)}


def deliver(ledger, monitor: dict, event: dict, change: dict | None, *,
            channel: str | None = None) -> dict:
    """Build, deliver and account for one monitor notification.

    Delivery is attempted once per (event, channel). A repeated evaluation of the
    same monitor cannot deliver the same event twice, because the ledger refuses
    the second delivery record and this function then reports the existing one.
    """
    policy = monitor.get("policy") or {}
    channel = channel or policy.get("channel") or CHANNEL_LOCAL_INBOX
    recipient = policy.get("recipient")
    if channel not in SUPPORTED_CHANNELS:
        return ledger.record_monitor_delivery(
            event["id"], monitor["id"], monitor.get("tenant_id"), channel, "unsupported",
            recipient=recipient,
            detail=f"channel {channel!r} is not implemented; no notification was sent")
    if channel == CHANNEL_NONE:
        return ledger.record_monitor_delivery(
            event["id"], monitor["id"], monitor.get("tenant_id"), channel, "suppressed",
            recipient=None, detail="no delivery channel is configured for this monitor")
    existing = ledger.conn.execute(
        "SELECT * FROM monitor_deliveries WHERE event_id=? AND channel=?",
        (event["id"], channel)).fetchone()
    if existing is not None:
        return {**dict(existing), "duplicate": True}
    notification = build_notification(ledger, monitor, event, change)
    try:
        result = deliver_local(notification, tenant_id=monitor.get("tenant_id"))
    except OSError as exc:
        return ledger.record_monitor_delivery(
            event["id"], monitor["id"], monitor.get("tenant_id"), channel, "failed",
            recipient=None, detail=f"{type(exc).__name__}: {exc}"[:200],
            notification_hash=notification["notification_hash"])
    delivery = ledger.record_monitor_delivery(
        event["id"], monitor["id"], monitor.get("tenant_id"), channel, result["status"],
        recipient=result["recipient"], detail=None,
        notification_hash=notification["notification_hash"])
    return {**delivery, "notification": notification}
