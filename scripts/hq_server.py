#!/usr/bin/env python3
"""Docker-Isolated Interactive HQ Server (`scripts/hq_server.py`).

Serves `ops/hq.html` at `http://localhost:8765`, safely exposes static previews
from `ops/`, `outputs/`, `docs/`, and `brand/assets/` only (hard-blocking
dotfiles, `.env`, and path traversal), and handles `POST /api/feedback` into
`ops/feedback_queue.jsonl`.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import secrets
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build_hq  # noqa: E402
import ops  # noqa: E402

ALLOWED_STATIC_ROOTS = ("ops", "outputs", "docs", "brand/assets")
# Per-boot in-memory CSRF nonce, HttpOnly browser session cookie, & verified human approval set (never written to disk)
BOOT_CSRF_TOKEN = secrets.token_urlsafe(32)
BOOT_SESSION_COOKIE = secrets.token_urlsafe(32)
VERIFIED_HUMAN_APPROVALS: set[str] = set()


def is_safe_static_path(url_path: str) -> Path | None:
    clean = unquote(urlparse(url_path).path).lstrip("/")
    if not clean or ".." in clean.split("/"):
        return None
    parts = [p for p in clean.split("/") if p]
    if any(p.startswith(".") for p in parts):
        return None
    if not any(clean == r or clean.startswith(r + "/") for r in ALLOWED_STATIC_ROOTS):
        return None
    candidate = (ROOT / clean).resolve()
    try:
        candidate.relative_to(ROOT.resolve())
    except ValueError:
        return None
    if candidate.is_file():
        return candidate
    return None


class HQHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def _send_json(self, code: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path).path
        if parsed in ("/", ""):
            self.send_response(302)
            self.send_header("Location", "/ops/hq.html")
            self.end_headers()
            return

        if parsed == "/api/health":
            aprs = [a for a in ops.read_csv(ops.APPROVALS_CSV) if a.get("status") == "Pending"]
            flags = [f for f in ops.read_csv(ops.RED_FLAGS_CSV) if f.get("status") == "Open"]
            self._send_json(200, {"ok": True, "pending_approvals": len(aprs), "open_red_flags": len(flags)})
            return

        if parsed == "/api/verify-approval":
            qs = parse_qs(urlparse(self.path).query)
            target_id = (qs.get("target") or [""])[0].strip()
            self._send_json(200, {
                "ok": True,
                "target": target_id,
                "verified": bool(target_id and target_id in VERIFIED_HUMAN_APPROVALS),
            })
            return

        target = is_safe_static_path(parsed)
        if target is None:
            self._send_json(403 if "/." in parsed or parsed.startswith("/.") else 404, {"ok": False, "error": "Forbidden or not found"})
            return

        ctype, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        if parsed == "/ops/hq.html":
            html_str = data.decode("utf-8", errors="replace").replace(
                '<meta name="hq-csrf" content=""/>',
                f'<meta name="hq-csrf" content="{BOOT_CSRF_TOKEN}"/>',
            )
            data = html_str.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        if parsed == "/ops/hq.html":
            self.send_header("Set-Cookie", f"hq_session={BOOT_SESSION_COOKIE}; HttpOnly; SameSite=Strict; Path=/")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path).path
        if parsed != "/api/feedback":
            self._send_json(404, {"ok": False, "error": "Unknown endpoint"})
            return
        csrf = (self.headers.get("X-HQ-CSRF") or "").strip()
        raw_cookie = self.headers.get("Cookie") or ""
        cookies = dict(
            part.strip().split("=", 1) for part in raw_cookie.split(";") if "=" in part
        )
        sess_cookie = (cookies.get("hq_session") or "").strip()
        if (
            not csrf
            or not secrets.compare_digest(csrf, BOOT_CSRF_TOKEN)
            or not sess_cookie
            or not secrets.compare_digest(sess_cookie, BOOT_SESSION_COOKIE)
        ):
            self._send_json(403, {"ok": False, "error": "Missing or invalid browser session/CSRF token. Reload /ops/hq.html in your browser."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": f"Invalid JSON: {exc}"})
            return

        work_item = str(body.get("work_item", "")).strip()
        comment = str(body.get("comment", "")).strip()
        if not work_item or not comment:
            self._send_json(400, {"ok": False, "error": "work_item and comment are required"})
            return

        existing = []
        if ops.FEEDBACK_JSONL.exists():
            existing = [ln for ln in ops.FEEDBACK_JSONL.read_text(encoding="utf-8").splitlines() if ln.strip()]
        rec = {
            "id": f"FB-{len(existing) + 1:04d}",
            "created_at": ops.now_iso(),
            "work_item": work_item,
            "approval_id": str(body.get("approval_id", "")).strip(),
            "action": str(body.get("action", "Iterate")).strip(),
            "target_agent": str(body.get("target_agent", "auto")).strip(),
            "scope": str(body.get("scope", "contextual")).strip(),
            "pin_ref": str(body.get("pin_ref", "")).strip(),
            "comment": comment,
            "source": str(body.get("source", "HQ Dashboard")).strip(),
            "consumed": False,
        }
        ops.append_feedback_record(rec)
        if rec["action"] == "Approve":
            # Single exact item approval only — NEVER split pin_ref on commas
            if rec["approval_id"]:
                VERIFIED_HUMAN_APPROVALS.add(rec["approval_id"])
            elif work_item:
                VERIFIED_HUMAN_APPROVALS.add(work_item)
        build_hq.HQ_HTML.write_text(build_hq.build_html(), encoding="utf-8")
        self._send_json(200, {"ok": True, "queued": rec})


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Brand Marketing Studio Interactive HQ Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    build_hq.HQ_HTML.write_text(build_hq.build_html(), encoding="utf-8")
    server = ThreadingHTTPServer((args.host, args.port), HQHandler)
    print(f"Brand Studio HQ Server listening on http://{args.host}:{args.port}/ops/hq.html", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
