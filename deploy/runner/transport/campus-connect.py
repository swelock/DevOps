"""Loopback-only GitHub HTTPS transport. Never decrypt TLS or retry application requests."""

import asyncio
import re
import socket


async def copy(source, target):
    while data := await source.read(65536):
        target.write(data)
        await target.drain()


async def relay(client, reply):
    peer = None
    tasks = []
    try:
        req = await asyncio.wait_for(client.readuntil(b"\r\n\r\n"), 10)
        match = re.fullmatch(rb"CONNECT ([a-z0-9.-]+):443 HTTP/1\.[01]", req.splitlines()[0], re.I)
        if not match:
            return
        host = match[1].decode().lower()
        if not any(
            host == d or host.endswith("." + d)
            for d in (
                "github.com",
                "githubusercontent.com",
                "githubassets.com",
                "blob.core.windows.net",
            )
        ):
            reply.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
            await reply.drain()
            return
        reply.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await reply.drain()
        # The only data retried on a silent connection is the initial TLS ClientHello.
        header = await asyncio.wait_for(client.readexactly(5), 10)
        size = int.from_bytes(header[3:5], "big")
        if header[0] != 22 or not 4 <= size <= 16384:
            return
        hello = await asyncio.wait_for(client.readexactly(size), 10)
        if hello[0] != 1 or int.from_bytes(hello[1:4], "big") != size - 4:
            return
        for _ in range(6):
            try:
                upstream, peer = await asyncio.wait_for(
                    asyncio.open_connection(host, 443, family=socket.AF_INET), 5
                )
                peer.write(header + hello)
                await peer.drain()
                first = await asyncio.wait_for(upstream.readexactly(1), 4)
            except (OSError, EOFError, TimeoutError):
                if peer:
                    peer.close()
                continue
            reply.write(first)
            await reply.drain()
            tasks = [
                asyncio.create_task(copy(client, peer)),
                asyncio.create_task(copy(upstream, reply)),
            ]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            return
    except (OSError, EOFError, TimeoutError, asyncio.LimitOverrunError):
        pass
    finally:
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if peer:
            peer.close()
        reply.close()


async def main():
    server = await asyncio.start_server(relay, "127.0.0.1", 31843, limit=32768, backlog=30)
    async with server:
        await server.serve_forever()


asyncio.run(main())
