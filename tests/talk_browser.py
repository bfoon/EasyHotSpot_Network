"""Helpers for the browser test of the Talk web app: a front door like the box's nginx (/talk/ws → the call server,
the rest → the app) and two Chromium phones with fake microphones."""
import asyncio
import threading


class FrontDoor:
    """http://127.0.0.1:<port>: /talk/ws goes to Asterisk's WebSocket (as /ws), everything else to the app."""

    def __init__(self, app_port, ws_port):
        self.app_port, self.ws_port = app_port, ws_port
        self.loop = asyncio.new_event_loop()
        self.port = None
        self.ready = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()
        self.ready.wait(10)

    def _run(self):
        asyncio.set_event_loop(self.loop)

        async def handle(reader, writer):
            try:
                head = await reader.readuntil(b"\r\n")
            except Exception:
                writer.close()
                return
            parts = head.split(b" ")
            if len(parts) > 1 and parts[1].startswith(b"/talk/ws"):
                port, head = self.ws_port, head.replace(b"/talk/ws", b"/ws", 1)
            else:
                port = self.app_port
            try:
                ur, uw = await asyncio.open_connection("127.0.0.1", port)
            except OSError:
                writer.close()
                return
            uw.write(head)

            async def pipe(a, b):
                try:
                    while True:
                        d = await a.read(65536)
                        if not d:
                            break
                        b.write(d)
                        await b.drain()
                except Exception:
                    pass
                finally:
                    try:
                        b.close()
                    except Exception:
                        pass
            await asyncio.gather(pipe(reader, uw), pipe(ur, writer))

        async def main():
            srv = await asyncio.start_server(handle, "127.0.0.1", 0)
            self.port = srv.sockets[0].getsockname()[1]
            self.ready.set()
            await srv.serve_forever()
        self.loop.run_until_complete(main())


CHROME_ARGS = ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
               "--allow-loopback-in-peer-connection", "--disable-features=WebRtcHideLocalIpsWithMdns",
               "--autoplay-policy=no-user-gesture-required"]
