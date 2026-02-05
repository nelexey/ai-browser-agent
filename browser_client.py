"""
Browser Client - connects to browser_server daemon.
Provides same interface as BrowserController but via socket.
"""
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

SOCKET_PATH = Path.home() / ".browser-agent" / "browser.sock"
PID_FILE = Path.home() / ".browser-agent" / "browser.pid"
SERVER_SCRIPT = Path(__file__).parent / "browser_server.py"


class BrowserClient:
    """Client that communicates with browser_server daemon."""

    def __init__(self):
        self.reader = None
        self.writer = None
        self._lock = asyncio.Lock()

    async def start(self):
        """Connect to browser server, starting it if needed."""
        if not await self._is_server_running():
            await self._start_server()

        # Connect to server
        for attempt in range(10):
            try:
                self.reader, self.writer = await asyncio.open_unix_connection(
                    path=str(SOCKET_PATH)
                )
                # Verify connection
                result = await self._send_command({"action": "ping"})
                if result.get("success"):
                    return self
            except (FileNotFoundError, ConnectionRefusedError):
                await asyncio.sleep(0.5)

        raise RuntimeError("Failed to connect to browser server")

    async def stop(self):
        """Disconnect from server (browser keeps running)."""
        if self.writer:
            self.writer.close()
            await self.writer.wait_closed()
            self.writer = None
            self.reader = None

    async def shutdown_server(self):
        """Tell server to shutdown (closes browser)."""
        try:
            await self._send_command({"action": "shutdown"})
        except:
            pass
        await self.stop()

    async def _is_server_running(self) -> bool:
        """Check if browser server is running."""
        if not PID_FILE.exists():
            return False

        try:
            pid = int(PID_FILE.read_text().strip())
            # Check if process exists
            import os
            os.kill(pid, 0)
            return SOCKET_PATH.exists()
        except (ProcessLookupError, ValueError, PermissionError):
            # Clean up stale files
            if PID_FILE.exists():
                PID_FILE.unlink()
            if SOCKET_PATH.exists():
                SOCKET_PATH.unlink()
            return False

    async def _start_server(self):
        """Start browser server as background process."""
        print("Starting browser server...")

        # Get the venv python path
        venv_python = Path(__file__).parent / "venv" / "bin" / "python"
        if not venv_python.exists():
            venv_python = sys.executable

        # Start server as detached process
        subprocess.Popen(
            [str(venv_python), str(SERVER_SCRIPT)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            cwd=str(Path(__file__).parent)
        )

        # Wait for server to be ready
        for _ in range(20):
            await asyncio.sleep(0.5)
            if await self._is_server_running() and SOCKET_PATH.exists():
                print("Browser server started!")
                return

        raise RuntimeError("Failed to start browser server")

    async def _send_command(self, command: dict) -> dict:
        """Send command to server and return result."""
        async with self._lock:
            if not self.writer:
                raise RuntimeError("Not connected to browser server")

            # Send command (length-prefixed JSON)
            data = json.dumps(command).encode()
            self.writer.write(len(data).to_bytes(4, 'big'))
            self.writer.write(data)
            await self.writer.drain()

            # Read response length
            length_bytes = await self.reader.readexactly(4)
            length = int.from_bytes(length_bytes, 'big')

            # Read full response (may come in chunks)
            response_data = await self.reader.readexactly(length)
            return json.loads(response_data.decode())

    # Browser API methods - delegate to server

    async def navigate(self, url: str) -> dict:
        return await self._send_command({"action": "navigate", "params": {"url": url}})

    async def screenshot(self, full_page: bool = False) -> str:
        result = await self._send_command({
            "action": "screenshot",
            "params": {"full_page": full_page}
        })
        return result.get("screenshot", "")

    async def get_page_content(self, use_cache: bool = True) -> dict:
        return await self._send_command({
            "action": "get_page_content",
            "params": {"use_cache": use_cache}
        })

    async def click(self, selector: str) -> dict:
        return await self._send_command({
            "action": "click",
            "params": {"selector": selector}
        })

    async def click_at(self, x: int, y: int) -> dict:
        return await self._send_command({
            "action": "click_at",
            "params": {"x": x, "y": y}
        })

    async def click_by_text(self, text: str, tag: str = None, exact: bool = False) -> dict:
        return await self._send_command({
            "action": "click_by_text",
            "params": {"text": text, "tag": tag, "exact": exact}
        })

    async def type_text(self, selector: str, text: str, clear: bool = True) -> dict:
        return await self._send_command({
            "action": "type_text",
            "params": {"selector": selector, "text": text, "clear": clear}
        })

    async def press_key(self, key: str) -> dict:
        return await self._send_command({
            "action": "press_key",
            "params": {"key": key}
        })

    async def scroll(self, direction: str = "down", amount: int = 500) -> dict:
        return await self._send_command({
            "action": "scroll",
            "params": {"direction": direction, "amount": amount}
        })

    async def go_back(self) -> dict:
        return await self._send_command({"action": "go_back", "params": {}})

    async def wait(self, seconds: float) -> dict:
        return await self._send_command({
            "action": "wait",
            "params": {"seconds": seconds}
        })

    async def get_info(self) -> dict:
        return await self._send_command({"action": "get_info", "params": {}})
