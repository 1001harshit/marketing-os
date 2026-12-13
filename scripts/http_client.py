#!/usr/bin/env python3
"""Resilient HTTP, Method-Safe Retry & Pagination Helper (`scripts/http_client.py`).

Safety Guarantees:
1. Configurable API versions (`META_GRAPH_VERSION` default `v22.0`, `SHOPIFY_API_VERSION` default `2025-10`).
2. Method-aware retries:
   - `GET` / `HEAD` retry with exponential backoff on `429`, `5xx`, and network errors.
   - `POST` / `PUT` / `DELETE` NEVER auto-retry after request transmission (prevents double-sending
     WhatsApp messages or creating duplicate Meta campaigns/posts). They retry ONLY on pre-send
     `ConnectionError` (or when `allow_post_retry=True` for idempotent reads like GraphQL queries).
   - On a `POST` `ReadTimeout` (ambiguous delivery), raises `AmbiguousDeliveryError` so callers
     mark the item `UNKNOWN` instead of resending.
3. Upload retry safety: `upload_file_bytes()` reads binary bytes into memory before requests so
   retrying a pre-send connection error never uploads an exhausted 0-byte stream.
4. Pagination truncation warnings: `meta_paginate()` and `shopify_paginate()` warn loudly when
   `max_items` or `max_pages` cuts off remaining pages.
"""
from __future__ import annotations

import os
import re
import socket
import time
from typing import Any, Dict, List, Optional, Tuple

import requests
from urllib3.exceptions import NewConnectionError

try:
    from urllib3.exceptions import NameResolutionError  # type: ignore
except ImportError:  # pragma: no cover
    NameResolutionError = socket.gaierror  # type: ignore

DEFAULT_META_GRAPH_VERSION = "v22.0"
DEFAULT_SHOPIFY_API_VERSION = "2025-10"
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
SAFE_RETRY_METHODS = {"GET", "HEAD", "OPTIONS"}
_LINK_NEXT_RE = re.compile(r'<([^>]+)>;\s*rel="next"', flags=re.IGNORECASE)


class AmbiguousDeliveryError(RuntimeError):
    """Raised when a mutating POST/PUT/DELETE times out or drops after connect so caller reconciles instead of resending."""


def is_strictly_pre_connect_error(exc: BaseException) -> bool:
    """Return True ONLY when a network error is guaranteed to have occurred BEFORE the TCP request reached the server.

    `ConnectTimeout`, `NewConnectionError`, `NameResolutionError`, and `socket.gaierror` happen during DNS/TCP connect.
    Post-connect errors (`RemoteDisconnected`, `ConnectionResetError`, `ConnectionAbortedError`, `ProtocolError`,
    or generic `ConnectionError` without a pre-connect cause) may have occurred AFTER the server processed the POST.
    """
    if isinstance(exc, requests.ConnectTimeout):
        return True
    seen: set[int] = set()
    stack: List[Any] = [exc]
    while stack:
        cur = stack.pop()
        if cur is None or id(cur) in seen:
            continue
        seen.add(id(cur))
        if isinstance(cur, (requests.ConnectTimeout, NewConnectionError, NameResolutionError, socket.gaierror)):
            return True
        for attr in ("__cause__", "__context__", "reason"):
            nxt = getattr(cur, attr, None)
            if nxt is not None:
                stack.append(nxt)
        if isinstance(cur, BaseException):
            for arg in getattr(cur, "args", ()):
                if isinstance(arg, BaseException):
                    stack.append(arg)
    return False


def meta_graph_url(env: Optional[Dict[str, str]] = None) -> str:
    ver = (
        (env or {}).get("META_GRAPH_VERSION")
        or os.environ.get("META_GRAPH_VERSION")
        or DEFAULT_META_GRAPH_VERSION
    ).strip()
    if not ver.startswith("v"):
        ver = "v" + ver
    return f"https://graph.facebook.com/{ver}"


def shopify_api_version(env: Optional[Dict[str, str]] = None) -> str:
    return (
        (env or {}).get("SHOPIFY_API_VERSION")
        or os.environ.get("SHOPIFY_API_VERSION")
        or DEFAULT_SHOPIFY_API_VERSION
    ).strip()


def request_with_retry(
    method: str,
    url: str,
    *,
    max_attempts: int = 3,
    base_delay_s: float = 1.0,
    timeout: int = 30,
    session: Optional[requests.Session] = None,
    allow_post_retry: bool = False,
    **kwargs: Any,
) -> requests.Response:
    """Perform an HTTP request with method-safe retries."""
    http = session or requests
    verb = (method or "GET").upper()
    is_safe_method = verb in SAFE_RETRY_METHODS or allow_post_retry
    last_exc: Optional[Exception] = None

    for attempt in range(1, max_attempts + 1):
        try:
            resp = http.request(verb, url, timeout=timeout, **kwargs)
            if not is_safe_method:
                # Never auto-retry mutating POST/PUT/DELETE after server received the request
                return resp
            if resp.status_code not in RETRYABLE_STATUS_CODES or attempt == max_attempts:
                return resp
            retry_after = resp.headers.get("Retry-After")
            delay = float(retry_after) if (retry_after and retry_after.isdigit()) else base_delay_s * (2 ** (attempt - 1))
        except requests.ReadTimeout as exc:
            if not is_safe_method:
                raise AmbiguousDeliveryError(
                    f"Mutating {verb} timed out after transmission (do NOT auto-resend; verify status first): {exc}"
                ) from exc
            last_exc = exc
            if attempt == max_attempts:
                raise
            delay = base_delay_s * (2 ** (attempt - 1))
        except (requests.ConnectTimeout, requests.ConnectionError) as exc:
            if not is_safe_method and not is_strictly_pre_connect_error(exc):
                raise AmbiguousDeliveryError(
                    f"Mutating {verb} dropped connection after connect (server may have received request — reconcile before retrying): {exc}"
                ) from exc
            # Guaranteed pre-connect failure (ConnectTimeout / DNS / NewConnectionError) — safe to retry
            last_exc = exc
            if attempt == max_attempts:
                raise
            delay = base_delay_s * (2 ** (attempt - 1))
        except requests.RequestException as exc:
            if not is_safe_method:
                raise AmbiguousDeliveryError(f"Mutating {verb} failed with ambiguous state: {exc}") from exc
            last_exc = exc
            if attempt == max_attempts:
                raise
            delay = base_delay_s * (2 ** (attempt - 1))
        time.sleep(min(delay, 15.0))

    if last_exc:
        raise last_exc
    raise RuntimeError(f"HTTP request failed after {max_attempts} attempts: {url}")


def upload_file_bytes(
    url: str,
    file_path: str,
    *,
    field_name: str = "file",
    mime_type: str = "application/octet-stream",
    data: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 60,
    max_attempts: int = 2,
    session: Optional[requests.Session] = None,
    allow_post_retry: bool = False,
) -> requests.Response:
    """Read file bytes into memory so strictly pre-connect retries never transmit an exhausted 0-byte handle.

    Post-connect `ConnectionError` and `ReadTimeout` raise `AmbiguousDeliveryError` (never double-upload).
    """
    with open(file_path, "rb") as f:
        payload_bytes = f.read()
    fname = os.path.basename(file_path)
    last_exc: Optional[Exception] = None
    http = session or requests
    for attempt in range(1, max_attempts + 1):
        try:
            return http.request(
                "POST",
                url,
                data=data,
                headers=headers,
                files={field_name: (fname, payload_bytes, mime_type)},
                timeout=timeout,
            )
        except requests.ReadTimeout as exc:
            raise AmbiguousDeliveryError(
                f"File upload timed out after transmission (reconcile before re-uploading): {exc}"
            ) from exc
        except (requests.ConnectTimeout, requests.ConnectionError) as exc:
            if not allow_post_retry and not is_strictly_pre_connect_error(exc):
                raise AmbiguousDeliveryError(
                    f"File upload dropped connection after connect (reconcile before re-uploading): {exc}"
                ) from exc
            last_exc = exc
            if attempt == max_attempts:
                raise
            time.sleep(min(1.0 * attempt, 5.0))
    if last_exc:
        raise last_exc
    raise RuntimeError(f"Upload failed: {url}")


def meta_paginate(
    url: str,
    params: Optional[Dict[str, Any]] = None,
    *,
    max_items: int = 1000,
    max_pages: int = 10,
    timeout: int = 30,
) -> List[Dict[str, Any]]:
    """Follow Meta Graph API `paging.next` cursors and warn loudly if results are truncated."""
    items: List[Dict[str, Any]] = []
    next_url: Optional[str] = url
    next_params: Optional[Dict[str, Any]] = dict(params or {})
    pages = 0
    while next_url and pages < max_pages and len(items) < max_items:
        resp = request_with_retry("GET", next_url, params=next_params, timeout=timeout)
        payload = resp.json()
        if "error" in payload:
            raise RuntimeError(f"Meta API error: {payload['error'].get('message', payload['error'])}")
        batch = payload.get("data") or []
        if isinstance(batch, list):
            items.extend(batch)
        next_url = ((payload.get("paging") or {}).get("next")) if batch else None
        next_params = None
        pages += 1

    if next_url or len(items) > max_items:
        print(
            f"[TRUNCATION WARNING] Meta pagination stopped at {min(len(items), max_items)} items / {pages} pages "
            f"while more pages remain ({url}). Increase max_items/max_pages if complete history is required."
        )
    return items[:max_items]


def parse_shopify_next_link(link_header: str) -> Optional[str]:
    if not link_header:
        return None
    m = _LINK_NEXT_RE.search(link_header)
    return m.group(1) if m else None


def shopify_paginate(
    url: str,
    headers: Dict[str, str],
    result_key: str,
    params: Optional[Dict[str, Any]] = None,
    *,
    max_items: int = 1000,
    max_pages: int = 10,
    timeout: int = 30,
) -> List[Dict[str, Any]]:
    """Follow Shopify REST `Link: rel='next'` headers and warn loudly if results are truncated."""
    items: List[Dict[str, Any]] = []
    next_url: Optional[str] = url
    next_params: Optional[Dict[str, Any]] = dict(params or {})
    pages = 0
    while next_url and pages < max_pages and len(items) < max_items:
        resp = request_with_retry("GET", next_url, headers=headers, params=next_params, timeout=timeout)
        resp.raise_for_status()
        payload = resp.json()
        batch = payload.get(result_key) or []
        if isinstance(batch, list):
            items.extend(batch)
        next_url = parse_shopify_next_link(resp.headers.get("Link", ""))
        next_params = None
        pages += 1

    if next_url or len(items) > max_items:
        print(
            f"[TRUNCATION WARNING] Shopify pagination stopped at {min(len(items), max_items)} {result_key} / {pages} pages "
            f"while more pages remain ({url}). Increase max_items/max_pages if complete history is required."
        )
    return items[:max_items]
