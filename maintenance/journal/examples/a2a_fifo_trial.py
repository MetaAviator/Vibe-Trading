"""Exercise a separate local FIFO process with the optional official A2A Python client."""

import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from a2a.client import A2ACardResolver, ClientConfig, ClientFactory
from a2a.types import a2a_pb2 as api
from google.protobuf.json_format import MessageToDict, ParseDict
import httpx

from ..review_bundle import verify_bundle
from ..review_receipt import render_receipt

STARTER = Path(__file__).resolve().parents[1] / "review-starter.zip"


async def exercise(url: str, token: str, path: Path) -> None:
    with ZipFile(STARTER) as source:
        raw = source.read("review.zip")
        digest = source.read("review-sha256.txt").decode().strip()
    async with httpx.AsyncClient(trust_env=False, timeout=5) as http:
        card = await A2ACardResolver(http, url).get_agent_card()
        (interface,) = card.supported_interfaces
        assert (
            interface.protocol_binding == "JSONRPC"
            and interface.protocol_version == "1.0"
        )
        assert interface.url == url + "/a2a" and card.skills[0].id == "verify-fifo"
        assert (
            card.security_schemes["local"].http_auth_security_scheme.scheme == "Bearer"
        )
        assert (await http.post(interface.url, json={})).status_code == 401
        http.headers.update({"Authorization": "Bearer " + token, "A2A-Version": "1.0"})
        client = ClientFactory(ClientConfig(streaming=False, httpx_client=http)).create(
            card
        )

        async def send(key, previous=None):
            message = dict(
                messageId=key,
                role="ROLE_USER",
                parts=[dict(data=dict(evidenceId="review", expectedSha256=digest))],
            )
            if previous is not None:
                message.update(taskId=previous.id, contextId=previous.context_id)
            request = ParseDict({"message": message}, api.SendMessageRequest())
            (event,) = [event async for event in client.send_message(request)]
            task = event.task
            assert await client.get_task(api.GetTaskRequest(id=task.id)) == task
            print(
                json.dumps(
                    dict(
                        caller="synthetic-client",
                        messageId=key,
                        task=task.id,
                        scope="review",
                        state=api.TaskState.Name(task.status.state),
                    )
                )
            )
            return task

        pending = await send("start")
        assert pending.status.state == api.TASK_STATE_INPUT_REQUIRED
        path.write_bytes(raw)
        assert await send("start") == pending
        done = await send("resume", pending)
        assert done.id == pending.id and done.status.state == api.TASK_STATE_COMPLETED
        (artifact,) = done.artifacts
        result = MessageToDict(artifact.parts[0].data)
        assert (
            result["outcome"] == "verified"
            and result["expectedSha256"] == result["observedSha256"] == digest
        )
        receipt = verify_bundle(raw, expected_sha256=digest, verify_fifo=True)
        assert result["receipt"] == receipt
        # ProtoJSON Struct represents numbers as doubles. Restore the verifier's
        # integer count fields before checking its serialized receipt digest.
        result["receipt"] = receipt
        encoded = json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
        assert sha256(encoded).hexdigest() == artifact.metadata["resultSha256"]
        assert (
            receipt["recomputed_fifo_pnl"] == "1.61"
            and receipt["cash_check"]["fees"] == "0.39"
        )
        assert receipt["fifo_match_count"] == 3
        html = artifact.parts[1].raw
        assert html == render_receipt(receipt, matched_expected_sha256=True)
        assert sha256(html).hexdigest() == result["htmlSha256"]
        print(json.dumps(result))
        assert raw == path.read_bytes() and b"S001" in raw
        path.write_bytes(raw.replace(b"S001", b"T001", 1))
        assert await send("resume", pending) == done
        changed = await send("changed")
        assert (
            changed.status.state == api.TASK_STATE_COMPLETED and changed.id != done.id
        )
        diff = MessageToDict(changed.artifacts[0].parts[0].data)
        assert diff["reason"] == "bundle_digest_mismatch" and "receipt" not in diff
        print(json.dumps(diff))
        denied = await http.post(
            interface.url,
            json=dict(jsonrpc="2.0", id=1, method="GetTask", params=dict(id=done.id)),
            headers={"Authorization": "Bearer incorrect"},
        )
        assert denied.status_code == 401 and done.id not in denied.text
        await client.close()


def main():
    if not __debug__:
        raise RuntimeError("Run this acceptance trial with assertions enabled")
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "review.zip"
        token = secrets.token_urlsafe(32)
        with subprocess.Popen(
            [
                sys.executable,
                "-BS",
                "-m",
                "maintenance.journal.a2a_fifo",
                str(path),
                "--caller",
                "synthetic-client",
            ],
            env={**os.environ, "JOURNAL_A2A_TOKEN": token},
            stdout=subprocess.PIPE,
            text=True,
        ) as server:
            try:
                url = server.stdout.readline().strip()
                if not url.startswith("http://127.0.0.1:"):
                    raise RuntimeError("local verifier failed to start")
                asyncio.run(exercise(url, token, path))
            finally:
                server.terminate()


if __name__ == "__main__":
    main()
