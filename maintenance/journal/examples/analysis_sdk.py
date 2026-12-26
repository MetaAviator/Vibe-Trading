"""Optional SDK transport. Only an isolated loopback test service can be selected."""

import asyncio
from contextlib import contextmanager
from importlib.metadata import version
import os
import re
import secrets
import subprocess
import sys

from a2a.client import A2ACardResolver, ClientConfig, ClientFactory
from a2a.types import a2a_pb2 as api
from google.protobuf.json_format import MessageToDict, ParseDict
import httpx


def _restore(value):
    # The profiles only return integer counts and string-valued exact decimals.
    if isinstance(value, dict):
        return {key: _restore(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_restore(item) for item in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


async def _connect(http, url, scope, token):
    card = await A2ACardResolver(http, url).get_agent_card()
    (interface,) = card.supported_interfaces
    (skill,) = card.skills
    if (
        skill.id != "verify-" + scope
        or interface.url != url + "/a2a"
        or interface.protocol_binding != "JSONRPC"
        or interface.protocol_version != "1.0"
        or card.security_schemes["local"].http_auth_security_scheme.scheme != "Bearer"
    ):
        raise ValueError("unexpected local card")
    if (await http.post(interface.url, json={})).status_code != 401:
        raise ValueError("missing credential accepted")
    http.headers.update({"Authorization": "Bearer " + token, "A2A-Version": "1.0"})
    return ClientFactory(ClientConfig(streaming=False, httpx_client=http)).create(card)


async def _send(http, url, client, scope, message):
    if message["parts"][0]["data"]["evidenceId"] != scope:
        # Check the JSON-RPC error code directly on this intentional negative test.
        response = await http.post(
            url + "/a2a", json=dict(jsonrpc="2.0", id=1, method="SendMessage", params=dict(message=message))
        )
        if response.status_code == 200 and response.json().get("error", {}).get("code") == -32602:
            return None
        raise ValueError("wrong scope was not rejected")
    request = ParseDict(dict(message=message), api.SendMessageRequest())
    (event,) = [event async for event in client.send_message(request)]
    task = event.task
    if (await client.get_task(api.GetTaskRequest(id=task.id))) != task:
        raise ValueError("query mismatch")
    return _restore(MessageToDict(task))


@contextmanager
def transport(scope, path, log):
    if version("a2a-sdk") != "1.4.1":
        raise RuntimeError("expected a2a-sdk 1.4.1")
    token = secrets.token_urlsafe(32)
    cmd = [
        sys.executable,
        "-BS",
        "-m",
        "maintenance.journal.a2a_fifo",
        str(path),
        "--scope",
        scope,
        "--caller",
        "benchmark",
    ]
    with (
        subprocess.Popen(
            cmd, env={**os.environ, "JOURNAL_A2A_TOKEN": token}, stdout=subprocess.PIPE, stderr=log, text=True
        ) as server,
        asyncio.Runner() as loop,
    ):
        try:
            url = server.stdout.readline().strip()
            if not re.fullmatch(r"http://127\.0\.0\.1:[0-9]+", url):
                raise RuntimeError("loopback verifier did not start")
            http = httpx.AsyncClient(trust_env=False, timeout=5)
            try:
                client = loop.run(_connect(http, url, scope, token))
                try:
                    yield lambda message: loop.run(_send(http, url, client, scope, message))
                finally:
                    loop.run(client.close())
            finally:
                loop.run(http.aclose())
        finally:
            if server.poll() is None:
                server.terminate()
