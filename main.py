#!/usr/bin/env python3
"""
Browser Agent CLI - Interactive interface for the AI browser agent.

Browser runs as persistent daemon - stays open between agent invocations.
Commands:
  - 'quit' or 'exit' - disconnect from browser (browser stays open)
  - 'shutdown' - close browser completely
  - 'new' - restart browser with fresh session
"""
import asyncio
import sys
import os
from datetime import datetime

# Rich for nice terminal output
try:
    from rich.console import Console
    from rich.panel import Panel
    from rich.markdown import Markdown
    from rich.prompt import Prompt
    from rich import print as rprint
    RICH_AVAILABLE = True
except ImportError:
    RICH_AVAILABLE = False

from agent import BrowserAgent
from security import check_task_safety
from model_resolver import ModelResolver
from browser_client import BrowserClient


console = Console() if RICH_AVAILABLE else None


def print_message(msg: str):
    """Print agent message."""
    if RICH_AVAILABLE:
        if msg.startswith("🤖"):
            console.print(Panel(msg[2:].strip(), title="Assistant", border_style="blue"))
        elif msg.startswith("⚠️"):
            console.print(f"[yellow]{msg}[/yellow]")
        elif msg.startswith("🔍"):
            console.print(f"[dim]{msg}[/dim]")
        else:
            console.print(msg)
    else:
        print(msg)


def print_tool_call(tool_name: str, tool_input: dict):
    """Print tool invocation."""
    import json
    if RICH_AVAILABLE:
        input_str = json.dumps(tool_input, ensure_ascii=False, indent=2)
        console.print(f"  [cyan]Using tool:[/cyan] [bold]{tool_name}[/bold]")
        console.print(f"    [dim]Input: {input_str}[/dim]")
    else:
        print(f"  Using tool: {tool_name}")
        print(f"    Input: {json.dumps(tool_input, ensure_ascii=False)}")


def print_tool_result(tool_name: str, result: dict):
    """Print tool result."""
    import json
    # Don't print full screenshot data
    display_result = {k: v for k, v in result.items() if k != "screenshot"}
    if "screenshot" in result:
        display_result["screenshot"] = "<captured>"

    result_str = json.dumps(display_result, ensure_ascii=False)
    if len(result_str) > 500:
        result_str = result_str[:500] + "..."

    if RICH_AVAILABLE:
        console.print(f"    [green]Result:[/green] {result_str}")
    else:
        print(f"    Result: {result_str}")


async def confirm_action(prompt: str) -> str:
    """
    Read user input directly from /dev/tty.
    Works even when stdin is piped (e.g. ./run.sh "task").
    """
    try:
        with open('/dev/tty', 'r') as tty:
            sys.stderr.write(prompt)
            sys.stderr.flush()
            return tty.readline().strip()
    except OSError:
        # Fallback if no tty available
        return input(prompt)


async def main():
    """Main CLI loop."""
    # Check for API key
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        print("Error: ANTHROPIC_API_KEY environment variable not set")
        print("Export it: export ANTHROPIC_API_KEY=your-key-here")
        sys.exit(1)

    # Header
    if RICH_AVAILABLE:
        console.print(Panel.fit(
            "[bold blue]Browser Agent[/bold blue]\n"
            "AI-powered browser automation\n\n"
            "[dim]Commands:[/dim]\n"
            "[dim]  'quit' - disconnect (browser stays open)[/dim]\n"
            "[dim]  'shutdown' - close browser completely[/dim]\n"
            "[dim]  'new' - restart browser with fresh session[/dim]",
            border_style="blue"
        ))
    else:
        print("=" * 50)
        print("Browser Agent - AI-powered browser automation")
        print("Commands:")
        print("  'quit' - disconnect (browser stays open)")
        print("  'shutdown' - close browser completely")
        print("  'new' - restart browser with fresh session")
        print("=" * 50)

    # Probe available models once at startup
    resolver = ModelResolver.instance(api_key=api_key)
    resolver.check(print_fn=print)

    # Create browser client (connects to persistent daemon)
    browser = BrowserClient()
    print("\nConnecting to browser...")
    await browser.start()
    print("Browser ready! Enter a task or URL.\n")

    # Create agent with the browser
    agent = BrowserAgent(
        api_key=api_key,
        resolver=resolver,
        browser=browser,
        on_message=print_message,
        on_tool_call=print_tool_call,
        on_tool_result=print_tool_result,
        confirm_callback=confirm_action
    )

    # If task passed as CLI argument, run it first
    initial_task = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else None

    # Open /dev/tty for interactive input (works even when stdin is piped)
    try:
        tty_input = open('/dev/tty', 'r')
    except OSError:
        tty_input = sys.stdin

    # Main loop
    while True:
        try:
            if initial_task:
                task = initial_task
                initial_task = None  # only once
            else:
                sys.stderr.write("\nYou: ")
                sys.stderr.flush()
                task = tty_input.readline()
                if not task:  # EOF
                    break
                task = task.strip()

            if not task:
                continue

            if task.lower() in ('quit', 'exit'):
                print("\nDisconnecting from browser (browser stays open)...")
                break

            if task.lower() == 'shutdown':
                print("\nShutting down browser completely...")
                await browser.shutdown_server()
                print("Browser closed.")
                break

            if task.lower() == 'new':
                print("Restarting browser with fresh session...")
                await browser.shutdown_server()
                await asyncio.sleep(1)
                await browser.start()
                print("Fresh browser session ready!")
                continue

            # Check for potentially destructive tasks
            needs_warning, warning = check_task_safety(task)
            if needs_warning:
                print_message(warning)

            # Run the task
            print(f"\n{'='*50}")
            print(f"Starting task at {datetime.now().strftime('%H:%M:%S')}")
            print(f"{'='*50}\n")

            result = await agent.run_task(task)

            print(f"\n{'='*50}")
            if result and result.get("success"):
                if RICH_AVAILABLE:
                    console.print(Panel(
                        f"[green]✓ Task completed successfully[/green]\n\n{result.get('summary', '')}",
                        title="Result",
                        border_style="green"
                    ))
                else:
                    print("✓ Task completed successfully")
                    print(f"Summary: {result.get('summary', '')}")
            else:
                if RICH_AVAILABLE:
                    console.print(Panel(
                        f"[red]✗ Task not completed[/red]\n\n{result.get('summary', result.get('reason', 'Unknown error'))}",
                        title="Result",
                        border_style="red"
                    ))
                else:
                    print("✗ Task not completed")
                    print(f"Reason: {result.get('summary', result.get('reason', 'Unknown error'))}")
            print(f"{'='*50}\n")

        except KeyboardInterrupt:
            print("\nInterrupted by user")
            break
        except Exception as e:
            print(f"Error: {e}")
            import traceback
            traceback.print_exc()

    # Cleanup - just disconnect, browser stays open
    await browser.stop()
    print("Goodbye! (Browser is still running)")


if __name__ == "__main__":
    asyncio.run(main())
