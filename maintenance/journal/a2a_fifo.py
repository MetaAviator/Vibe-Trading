"""Local single-caller A2A 1.0 JSON-RPC subset for read-only journal evidence."""

from __future__ import annotations

import argparse
from base64 import b64encode
import csv
from datetime import datetime, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
from uuid import uuid4
from zipfile import BadZipFile

from .a2a_analysis import PROFILES, analyze
from .review_bundle import verify_bundle
from .review_receipt import render_receipt
from .review_trades import _unique_object, _reject_json_constant

VERSION = "0.1.0-dev"
MAX_BYTES = 1024 * 1024
REFERENCE = "review"
JSON = "application/json"


def card(url: str, scope: str = REFERENCE) -> dict:
    info = dict(
        name="Journal FIFO verifier",
        description="Read-only verification of one local synthetic review ZIP.",
        version=VERSION,
        supportedInterfaces=[
            dict(url=url, protocolBinding="JSONRPC", protocolVersion="1.0")
        ],
        capabilities=dict(streaming=False, pushNotifications=False),
        securitySchemes={"local": {"httpAuthSecurityScheme": {"scheme": "Bearer"}}},
        securityRequirements=[{"schemes": {"local": {"list": []}}}],
        defaultInputModes=[JSON],
        defaultOutputModes=[JSON, "text/html"],
        skills=[
            dict(
                id="verify-fifo",
                name="Check FIFO evidence",
                tags=["fifo", "verification"],
                description='Send one data part with evidenceId "review" and expectedSha256. Returns a JSON receipt and, on success, offline HTML.',
            )
        ],
    )

    if scope != REFERENCE:
        info.update(
            name=f"Journal {scope} verifier",
            description=PROFILES[scope][0],
            defaultOutputModes=[JSON],
            skills=[
                dict(
                    id="verify-" + scope,
                    name=PROFILES[scope][0],
                    tags=[scope, "verification"],
                    description=f"Send evidenceId {scope} and expectedSha256 for one local JSON envelope.",
                )
            ],
        )
    return info


def canonical(obj: dict) -> bytes:
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def audit(event: str, **fields) -> None:
    print(
        json.dumps(
            dict(at=datetime.now(timezone.utc).isoformat(), event=event, **fields)
        ),
        file=sys.stderr,
        flush=True,
    )


class RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def require(condition: object) -> None:
    if not condition:
        raise RpcError(-32602, "Invalid parameters")


def _result(path: Path, expected: str, scope: str) -> tuple[dict, bytes | None]:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise OSError("expected a regular file")
    with path.open("rb") as handle:
        raw = handle.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise OSError("evidence exceeds local service limit")
    digest = sha256(raw).hexdigest()
    result = dict(
        evidenceId=scope,
        expectedSha256=expected,
        observedSha256=digest,
        verifierVersion=VERSION,
    )
    if digest != expected:
        return (
            dict(
                result,
                outcome="discrepancy",
                reason=(
                    "bundle_digest_mismatch"
                    if scope == REFERENCE
                    else "digest_mismatch"
                ),
            ),
            None,
        )
    if scope != REFERENCE:
        return analyze(raw, scope, result), None
    try:
        receipt = verify_bundle(raw, expected_sha256=expected, verify_fifo=True)
    except (
        ValueError,
        BadZipFile,
        csv.Error,
        ArithmeticError,
        NotImplementedError,
    ) as exc:
        return (
            dict(
                result,
                outcome="discrepancy",
                reason="invalid_evidence",
                detail=str(exc)[:256],
            ),
            None,
        )
    html = render_receipt(receipt, matched_expected_sha256=True)
    return (
        dict(
            result,
            outcome="verified",
            receipt=receipt,
            htmlSha256=sha256(html).hexdigest(),
        ),
        html,
    )


def _run(task: dict, path: Path, expected: str, scope: str) -> None:
    try:
        result, html = _result(path, expected, scope)
    except (OSError, RecursionError) as exc:
        missing = isinstance(exc, FileNotFoundError)
        task["status"] = dict(
            state="TASK_STATE_INPUT_REQUIRED" if missing else "TASK_STATE_FAILED",
            message=dict(
                messageId=str(uuid4()),
                role="ROLE_AGENT",
                taskId=task["id"],
                contextId=task["contextId"],
                parts=[
                    dict(
                        text=(
                            (
                                "Supply review ZIP and resume with the original digest."
                                if scope == REFERENCE
                                else f"Supply {scope} evidence and resume with the original digest."
                            )
                            if missing
                            else "Cannot process local evidence."
                        )
                    )
                ],
            ),
        )
        return
    parts = [dict(data=result, mediaType=JSON)]
    if html is not None:
        parts.append(
            dict(
                raw=b64encode(html).decode(),
                mediaType="text/html",
                filename="receipt.html",
            )
        )
    task["artifacts"] = [
        dict(
            artifactId=str(uuid4()),
            name="FIFO check" if scope == REFERENCE else f"{scope} check",
            parts=parts,
            metadata=dict(resultSha256=sha256(canonical(result)).hexdigest()),
        )
    ]
    task["status"] = dict(state="TASK_STATE_COMPLETED")


class Verifier:
    """One token, one in-memory task store, one operator-selected input."""

    def __init__(self, path: Path, caller: str, scope: str = REFERENCE):
        if scope not in (REFERENCE, *PROFILES):
            raise ValueError("unknown scope")
        self.scope = scope
        self.path = path
        self.caller = caller
        self.tasks: dict[str, dict] = {}
        self.requests: dict[str, tuple[bytes, str]] = {}

    def get(self, task_id: str) -> dict:
        require(isinstance(task_id, str) and task_id)
        if task_id not in self.tasks:
            raise RpcError(-32001, "Task not found")
        return self.tasks[task_id]

    def dispatch(self, method: str, params: dict) -> dict:
        require(isinstance(params, dict))
        if method == "GetTask":
            task = self.get(params.get("id"))
        elif method == "SendMessage":
            task = self.send(params)
        elif method == "CancelTask":
            task = self.get(params.get("id"))
            if task["status"]["state"] != "TASK_STATE_INPUT_REQUIRED":
                raise RpcError(-32002, "Task not cancelable")
            task["status"] = dict(state="TASK_STATE_CANCELED")
        else:
            raise RpcError(-32601, "Method not found")
        audit(
            method,
            caller=self.caller,
            task=task["id"],
            scope=self.scope,
            state=task["status"]["state"],
        )
        return {"task": task} if method == "SendMessage" else task

    def send(self, params: dict) -> dict:
        msg = params.get("message")
        require(isinstance(msg, dict) and msg.get("role") == "ROLE_USER")
        key = msg.get("messageId")
        require(isinstance(key, str) and 0 < len(key) <= 128)
        parts = msg.get("parts")
        require(
            isinstance(parts, list) and len(parts) == 1 and isinstance(parts[0], dict)
        )
        part = parts[0]
        require(
            set(part) <= {"data", "mediaType"} and part.get("mediaType", JSON) == JSON
        )
        data = part.get("data")
        require(
            isinstance(data, dict) and set(data) == {"evidenceId", "expectedSha256"}
        )
        require(data["evidenceId"] == self.scope)
        digest = data["expectedSha256"]
        require(isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest))
        try:
            fingerprint = sha256(canonical(params)).digest()
        except (ValueError, RecursionError):
            raise RpcError(-32602, "Invalid parameters") from None
        if key in self.requests:
            previous, task_id = self.requests[key]
            require(previous == fingerprint)
            return self.get(task_id)
        if len(self.requests) >= 64:
            raise RpcError(-32004, "Local session full")
        if "taskId" in msg:
            task = self.get(msg["taskId"])
            require(
                msg.get("contextId") == task["contextId"] and task["metadata"] == data
            )
            require(task["status"]["state"] == "TASK_STATE_INPUT_REQUIRED")
        else:
            context = msg.get("contextId", str(uuid4()))
            require(isinstance(context, str) and 0 < len(context) <= 128)
            task = dict(id=str(uuid4()), contextId=context, metadata=data)
        audit(
            "read",
            caller=self.caller,
            task=task["id"],
            scope=self.scope,
            expected=digest,
        )
        _run(task, self.path, digest, self.scope)
        self.tasks[task["id"]] = task
        self.requests[key] = (fingerprint, task["id"])
        return task


def handler(verifier: Verifier, token: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, *args):
            pass

        def reply(self, code: int, body: dict) -> None:
            raw = canonical(body)
            self.send_response(code)
            self.send_header("Content-Type", JSON)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            if code == 401:
                self.send_header("WWW-Authenticate", "Bearer")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path != "/.well-known/agent-card.json":
                return self.reply(404, {})
            self.reply(
                200,
                card(f"http://127.0.0.1:{self.server.server_port}/a2a", verifier.scope),
            )

        def do_POST(self):
            if self.path != "/a2a":
                return self.reply(404, {})
            if not secrets.compare_digest(
                self.headers.get("Authorization", "").encode(),
                f"Bearer {token}".encode(),
            ):
                audit("denied", scope=verifier.scope)
                return self.reply(401, {})
            length = self.headers.get("Content-Length", "")
            if (
                self.headers.get_content_type() != JSON
                or not re.fullmatch("[0-9]{1,5}", length)
                or int(length) > 16384
            ):
                return self.reply(400, {})
            rid = None
            try:
                try:
                    request = json.loads(
                        self.rfile.read(int(length)).decode(),
                        object_pairs_hook=_unique_object,
                        parse_constant=_reject_json_constant,
                    )
                except (ValueError, RecursionError):
                    raise RpcError(-32700, "Invalid JSON payload") from None
                if not (
                    isinstance(request, dict)
                    and request.get("jsonrpc") == "2.0"
                    and type(request.get("id")) in (str, int)
                    and isinstance(request.get("method"), str)
                ):
                    raise RpcError(-32600, "Invalid request")
                rid = request["id"]
                if self.headers.get("A2A-Version") != "1.0":
                    raise RpcError(-32009, "Use A2A-Version 1.0")
                result = verifier.dispatch(request["method"], request.get("params", {}))
                response = {"result": result}
            except RpcError as error:
                audit("rpc_error", caller=verifier.caller, code=error.code)
                response = {"error": {"code": error.code, "message": str(error)}}
            self.reply(200, dict(jsonrpc="2.0", id=rid, **response))

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument(
        "--caller", required=True, help="Session label for the sole token holder"
    )
    parser.add_argument("--scope", choices=(REFERENCE, *PROFILES), default=REFERENCE)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    token = os.environ.get("JOURNAL_A2A_TOKEN", "")
    if not re.fullmatch("[A-Za-z0-9_-]{32,128}", token):
        parser.error(
            "set JOURNAL_A2A_TOKEN to a random URL-safe token of 32 to 128 characters"
        )
    service = Verifier(args.bundle, args.caller, args.scope)
    with HTTPServer(("127.0.0.1", args.port), handler(service, token)) as server:
        print(f"http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
