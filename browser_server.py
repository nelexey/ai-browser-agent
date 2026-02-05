"""
Browser Server - runs browser as persistent daemon.
Accepts commands via Unix socket, browser stays open between agent calls.
"""
import asyncio
import json
import os
import signal
import sys
from pathlib import Path

# Add parent dir to path for imports
sys.path.insert(0, str(Path(__file__).parent))

from browser import BrowserController

SOCKET_PATH = Path.home() / ".browser-agent" / "browser.sock"
PID_FILE = Path.home() / ".browser-agent" / "browser.pid"


class BrowserServer:
    def __init__(self):
        self.browser = BrowserController()
        self.server = None
        self.running = False

    async def start(self):
        """Start browser and socket server."""
        # Ensure directory exists
        SOCKET_PATH.parent.mkdir(parents=True, exist_ok=True)

        # Remove old socket if exists
        if SOCKET_PATH.exists():
            SOCKET_PATH.unlink()

        # Start browser
        print("Starting browser...")
        await self.browser.start()
        print("Browser started!")

        # Save PID
        PID_FILE.write_text(str(os.getpid()))

        # Start socket server
        self.server = await asyncio.start_unix_server(
            self.handle_client,
            path=str(SOCKET_PATH)
        )
        self.running = True

        print(f"Browser server listening on {SOCKET_PATH}")
        print("Browser will stay open until 'shutdown' command or Ctrl+C")

        # Handle signals for graceful shutdown
        loop = asyncio.get_event_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, lambda: asyncio.create_task(self.shutdown()))

        async with self.server:
            await self.server.serve_forever()

    async def handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        """Handle incoming client connection."""
        try:
            while True:
                # Read command length
                try:
                    length_bytes = await reader.readexactly(4)
                except asyncio.IncompleteReadError:
                    break  # Client disconnected

                length = int.from_bytes(length_bytes, 'big')

                # Read full command
                try:
                    data = await reader.readexactly(length)
                except asyncio.IncompleteReadError:
                    break

                command = json.loads(data.decode())
                result = await self.execute_command(command)

                # Send response (length-prefixed)
                response = json.dumps(result).encode()
                writer.write(len(response).to_bytes(4, 'big'))
                writer.write(response)
                await writer.drain()

                # Check for shutdown
                if command.get("action") == "shutdown":
                    break

        except Exception as e:
            print(f"Client error: {e}")
        finally:
            writer.close()
            await writer.wait_closed()

    async def execute_command(self, command: dict) -> dict:
        """Execute browser command and return result."""
        action = command.get("action")
        params = command.get("params", {})

        try:
            if action == "ping":
                return {"success": True, "status": "alive"}

            elif action == "shutdown":
                asyncio.create_task(self.shutdown())
                return {"success": True, "message": "Shutting down..."}

            elif action == "navigate":
                return await self.browser.navigate(params["url"])

            elif action == "screenshot":
                data = await self.browser.screenshot(params.get("full_page", False))
                return {"success": True, "screenshot": data}

            elif action == "get_page_content":
                return await self.browser.get_page_content(params.get("use_cache", True))

            elif action == "click":
                return await self.browser.click(params["selector"])

            elif action == "click_at":
                return await self.browser.click_at(params["x"], params["y"])

            elif action == "click_by_text":
                return await self.browser.click_by_text(
                    params["text"],
                    params.get("tag"),
                    params.get("exact", False)
                )

            elif action == "type_text":
                return await self.browser.type_text(
                    params["selector"],
                    params["text"],
                    params.get("clear", True)
                )

            elif action == "press_key":
                return await self.browser.press_key(params["key"])

            elif action == "scroll":
                return await self.browser.scroll(
                    params.get("direction", "down"),
                    params.get("amount", 500)
                )

            elif action == "go_back":
                return await self.browser.go_back()

            elif action == "wait":
                return await self.browser.wait(params["seconds"])

            elif action == "get_info":
                return await self.browser.get_info()

            else:
                return {"success": False, "error": f"Unknown action: {action}"}

        except Exception as e:
            return {"success": False, "error": str(e)}

    async def shutdown(self):
        """Gracefully shutdown server and browser."""
        if not self.running:
            return

        self.running = False
        print("\nShutting down browser server...")

        if self.server:
            self.server.close()

        await self.browser.stop()

        # Cleanup files
        if SOCKET_PATH.exists():
            SOCKET_PATH.unlink()
        if PID_FILE.exists():
            PID_FILE.unlink()

        print("Browser server stopped.")

        # Force exit
        os._exit(0)


async def main():
    server = BrowserServer()
    await server.start()


if __name__ == "__main__":
    asyncio.run(main())
