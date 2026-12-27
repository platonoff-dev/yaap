import asyncio
import json
from unittest.mock import AsyncMock

from aiohttp.test_utils import make_mocked_request

from yaap.hub import Hub
from yaap.redact import Redactor
from yaap.server import application
from yaap.store import Store
from yaap.workspace import Local


def test_reader_reset_during_replay(tmp_path):
    async def replay():
        store = Store(tmp_path / "db", Redactor())
        try:
            with store.db:
                store.create("a", "mock", "echo", "hello")
            app = application(Hub(store, Local(tmp_path, b""), {}), "test")

            async def read(write):
                request = make_mocked_request("GET", "/stream", app=app)
                request.writer.write = write
                route = await app.router.resolve(request)
                await route.handler(request)

            disconnected = AsyncMock(side_effect=ConnectionResetError)
            await read(disconnected)
            disconnected.assert_awaited_once()
            reconnected = AsyncMock()
            await read(reconnected)
            replayed = [json.loads(call.args[0]) for call in reconnected.await_args_list]
            assert replayed == store.query()
        finally:
            store.db.close()

    asyncio.run(replay())
