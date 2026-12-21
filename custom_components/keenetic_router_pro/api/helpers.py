"""Pure helper functions for the Keenetic API client."""

from __future__ import annotations

from typing import Any, Dict, List

import aiohttp

from ..utils import coerce_int, usable_ip
from .constants import (
    _CLI_TOKEN_RE,
    _SENSITIVE_NAMES,
    _SENSITIVE_RESPONSE_RE,
)
from .errors import KeeneticApiError


def _validate_cli_arg(value: str, label: str) -> str:
    """Return a safe Keenetic CLI token or raise for command injection input."""
    if value is None:
        raise KeeneticApiError(f"Empty {label}")
    raw_value = str(value)
    candidate = raw_value.strip()
    if not candidate:
        raise KeeneticApiError(f"Empty {label}")
    if candidate != raw_value:
        raise KeeneticApiError(f"Unsafe {label}")
    if not _CLI_TOKEN_RE.fullmatch(candidate):
        raise KeeneticApiError(f"Unsafe {label}")
    return candidate


def _response_summary(text: str, limit: int = 240) -> str:
    """Return a short, single-line response excerpt with obvious secrets redacted."""
    summary = " ".join(str(text).split())
    if not summary:
        return "<empty>"
    summary = _SENSITIVE_RESPONSE_RE.sub(r"\1<redacted>", summary)
    if len(summary) > limit:
        return f"{summary[:limit]}..."
    return summary


def _payload_summary(payload: Any) -> Any:
    """Return a compact, non-secret representation of an outgoing JSON payload."""
    if payload is None:
        return None
    if isinstance(payload, dict):
        return {
            str(key): "<redacted>"
            if str(key).lower() in _SENSITIVE_NAMES
            else type(value).__name__
            for key, value in payload.items()
        }
    if isinstance(payload, list):
        return f"list[{len(payload)}]"
    return type(payload).__name__


def _to_int(value: Any, default: int = 0) -> int:
    """Return an int from loosely typed Keenetic RCI values."""
    return coerce_int(value, default)


def _clean_addr(value: Any) -> str | None:
    """Reject empty Keenetic address placeholders."""
    return usable_ip(value)


def _clean_str(value: Any) -> str | None:
    """Return a stripped string or None for empty values."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def iface_label(iface: dict[str, Any], iface_id: Any = None) -> str:
    """Return a stable display label for a Keenetic interface payload."""
    return str(
        iface.get("description")
        or iface.get("interface-name")
        or iface_id
        or iface.get("id")
    )



def _cookie_header_from_response(resp: aiohttp.ClientResponse) -> str | None:
    """Extract a Cookie header value from Set-Cookie response header(s).

    Firmware can send several Set-Cookie headers (e.g. a CSRF/locale cookie
    before the session cookie); ``headers.get`` would return only the first
    and silently drop the session token, so collect them all.
    """
    getall = getattr(resp.headers, "getall", None)
    if callable(getall):
        raw_cookies = getall("Set-Cookie", [])
    else:
        raw = resp.headers.get("Set-Cookie", "")
        raw_cookies = [raw] if raw else []
    pairs = []
    for raw_cookie in raw_cookies:
        cookie_kv = raw_cookie.split(";", 1)[0].strip()
        if "=" in cookie_kv:
            pairs.append(cookie_kv)
    return "; ".join(pairs) if pairs else None


# ``X-Detail`` codes KeeneticOS 5.1.9+ returns when a request reaches the
# loopback RCI (``127.0.0.1:79``) from anywhere but the router itself.
_RCI_LOCKDOWN_DETAILS = ("0x1237", "0x1867", "rci-local only")


def _is_rci_lockdown(resp: Any) -> bool:
    """Return True if a 403 is the firmware's port-79 lockdown, not bad creds."""
    if getattr(resp, "status", None) != 403:
        return False
    detail = str(resp.headers.get("X-Detail", "")).lower()
    return any(code in detail for code in _RCI_LOCKDOWN_DETAILS)


def _inline_error(data: Any) -> str | None:
    """Return the message of an RCI error delivered inside an HTTP 200 reply.

    The router answers a failed leaf with nothing but status records, e.g.
    ``{"status": [{"status": "error", "message": "..."}]}``.
    """
    if not isinstance(data, dict) or set(data) != {"status"}:
        return None
    records = data["status"] if isinstance(data["status"], list) else [data["status"]]
    for record in records:
        if isinstance(record, dict) and str(record.get("status")).lower() == "error":
            return str(record.get("message") or "no details")
    return None


def _is_endpoint_missing(err: BaseException) -> bool:
    """Return True if ``err`` indicates the router did not recognise the RCI endpoint."""
    status = getattr(err, "status", None)
    if status is not None:
        # A transient 5xx whose body happens to say "not found" must not
        # latch a capability off for the rest of the session.
        return status == 404
    msg = str(err).lower()
    return ("not found" in msg) or ("404" in msg)


def _dict_items(value: Any) -> List[Dict[str, Any]]:
    """Return dict entries from a Keenetic list/dict payload."""
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, dict):
        children = [item for item in value.values() if isinstance(item, dict)]
        if children:
            return children
        if value:
            return [value]
    return []


def _nested_dict_items(data: Any, *keys: str) -> List[Dict[str, Any]]:
    """Return dict entries from a list payload or first matching nested key."""
    if isinstance(data, list):
        return _dict_items(data)
    if not isinstance(data, dict):
        return []

    for key in keys:
        value = data.get(key)
        if isinstance(value, dict) and any(
            marker in value for marker in ("cid", "mac", "id", "ip", "address")
        ):
            return [value]
        items = _dict_items(value)
        if items:
            return items
    return []


def _normalize_interfaces(raw: Any) -> List[Dict[str, Any]]:
    """Convert raw /rci/show/interface output to a universal list."""
    if isinstance(raw, dict):
        result: List[Dict[str, Any]] = []
        for key, val in raw.items():
            if not isinstance(val, dict):
                continue
            if "id" not in val:
                val = {**val, "id": key}
            result.append(val)
        return result
    if isinstance(raw, list):
        return _dict_items(raw)
    return []



def _extract_parse_messages(data: Any) -> List[str]:
    """Return textual log/message lines from a Keenetic response."""
    lines: List[str] = []

    def _walk(value: Any) -> None:
        if value is None:
            return
        if isinstance(value, str):
            lines.extend(line for line in value.splitlines() if line)
            return
        if isinstance(value, list):
            for item in value:
                _walk(item)
            return
        if isinstance(value, dict):
            for key in ("message", "text", "line", "event"):
                if key in value:
                    _walk(value.get(key))
                    return
            parts = [
                str(value[key])
                for key in ("level", "time", "module", "ident", "service")
                if value.get(key) not in (None, "")
            ]
            msg = value.get("msg") or value.get("description")
            if msg:
                parts.append(str(msg))
            if parts:
                lines.append(" ".join(parts))
                return
            for nested in value.values():
                _walk(nested)

    _walk(data)
    return lines


def _extract_command_messages(data: Any) -> List[str]:
    """Return explicit command-status messages without descriptive fields."""
    lines: List[str] = []

    def _walk(value: Any) -> None:
        if isinstance(value, str):
            lines.extend(line for line in value.splitlines() if line)
            return
        if isinstance(value, list):
            for item in value:
                _walk(item)
            return
        if not isinstance(value, dict):
            return
        for key in ("message", "text", "line", "event"):
            if key in value:
                _walk(value[key])
                return
        for nested in value.values():
            if isinstance(nested, (dict, list)):
                _walk(nested)

    _walk(data)
    return lines
