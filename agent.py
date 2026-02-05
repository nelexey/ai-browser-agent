"""
Main AI Agent - orchestrates browser automation using Claude.
"""
import json
import asyncio
import time
from typing import Callable, Optional, Coroutine, Any
import anthropic

from browser import BrowserController
from dom_analyzer import DOMAnalyzer
from security import SecurityLayer
from tools import get_tools
from model_resolver import ModelResolver


class BrowserAgent:
    """AI Agent that controls browser to complete tasks."""

    def __init__(
        self,
        api_key: str = None,
        resolver: ModelResolver = None,
        browser=None,  # BrowserClient or BrowserController
        on_message: Callable[[str], None] = None,
        on_tool_call: Callable[[str, dict], None] = None,
        on_tool_result: Callable[[str, dict], None] = None,
        confirm_callback: Callable[[str], Coroutine[Any, Any, bool]] = None,
    ):
        self.client = anthropic.Anthropic(api_key=api_key)
        self.resolver = resolver
        self.browser = browser  # Can be passed in (persistent) or created in start()
        self._owns_browser = browser is None  # Track if we created browser
        self.dom_analyzer: Optional[DOMAnalyzer] = None
        self.security = SecurityLayer()

        # Callbacks for UI
        self.on_message = on_message or (lambda x: print(x))
        self.on_tool_call = on_tool_call or (lambda t, i: print(f"  Using tool: {t}\n    Input: {json.dumps(i, ensure_ascii=False, indent=2)}"))
        self.on_tool_result = on_tool_result or (lambda t, r: print(f"    Result: {json.dumps(r, ensure_ascii=False)[:500]}"))
        self.confirm_callback = confirm_callback

        # Conversation history
        self.messages = []
        self.task_completed = False
        self.task_result = None
        self.max_messages = 12  # Reduced for efficiency

        # Initialize DOM analyzer
        self.dom_analyzer = DOMAnalyzer(self.client, self.resolver)

    async def start(self):
        """Initialize browser (only if not passed in constructor)."""
        if self._owns_browser:
            self.browser = BrowserController()
            await self.browser.start()
        return self

    async def stop(self):
        """Cleanup (only if we created the browser)."""
        if self._owns_browser and self.browser:
            await self.browser.stop()

    def _call_api(self, **kwargs):
        """Call Claude API with retry on 429 (rate limit). Backoff: 5s, 10s, 30s."""
        delays = [5, 10, 30]
        for attempt, delay in enumerate(delays + [None]):
            try:
                return self.client.messages.create(**kwargs)
            except anthropic.RateLimitError as e:
                if delay is None:
                    raise  # out of retries
                self.on_message(f"  ⏳ Rate limit hit. Retrying in {delay}s... (attempt {attempt+1}/{len(delays)})")
                time.sleep(delay)

    async def _execute_tool(self, tool_name: str, tool_input: dict) -> dict:
        """Execute a tool and return the result."""

        if tool_name == "navigate_to_url":
            return await self.browser.navigate(tool_input["url"])

        elif tool_name == "take_screenshot":
            full_page = tool_input.get("full_page", False)
            screenshot = await self.browser.screenshot(full_page)
            return {"success": True, "screenshot": screenshot}

        elif tool_name == "query_dom":
            # Use sub-agent to analyze DOM
            page_content = await self.browser.get_page_content()
            screenshot = await self.browser.screenshot(full_page=False)
            self.on_message("  🔍 DOM Sub-agent: Processing query...")
            answer = await self.dom_analyzer.analyze(page_content, tool_input["query"], screenshot)
            return {"answer": answer}

        elif tool_name == "click_element":
            selector = tool_input["selector"]
            # Security check for click
            page_content = await self.browser.get_page_content()
            element_text = ""
            for el in page_content.get("elements", []):
                if el.get("selector") == selector:
                    element_text = el.get("text", "")
                    break

            if self.security.is_destructive("click", f"{selector} {element_text}"):
                approved, reason = await self.security.check_action(
                    "click",
                    {"selector": selector, "text": element_text},
                    self.confirm_callback
                )
                if not approved:
                    return {"success": False, "error": reason}

            result = await self.browser.click(selector)

            # Retry with scroll if click failed due to visibility
            if not result.get("success") and any(kw in result.get("error", "") for kw in ["obscured", "not visible", "detached", "intercept"]):
                self.on_message("  ⟳ Retry: scrolling to element and clicking again...")
                await self.browser.wait(0.5)
                result = await self.browser.click(selector)

            return result

        elif tool_name == "click_by_text":
            text = tool_input["text"]
            tag = tool_input.get("tag")
            exact = tool_input.get("exact", False)

            # Security check
            if self.security.is_destructive("click", text):
                approved, reason = await self.security.check_action(
                    "click",
                    {"text": text},
                    self.confirm_callback
                )
                if not approved:
                    return {"success": False, "error": reason}

            return await self.browser.click_by_text(text, tag, exact)

        elif tool_name == "click_at_coordinates":
            x = tool_input["x"]
            y = tool_input["y"]
            return await self.browser.click_at(x, y)

        elif tool_name == "type_text":
            clear = tool_input.get("clear", True)
            return await self.browser.type_text(tool_input["selector"], tool_input["text"], clear)

        elif tool_name == "press_key":
            return await self.browser.press_key(tool_input["key"])

        elif tool_name == "scroll_page":
            amount = tool_input.get("amount", 500)
            return await self.browser.scroll(tool_input["direction"], amount)

        elif tool_name == "go_back":
            return await self.browser.go_back()

        elif tool_name == "wait":
            return await self.browser.wait(tool_input["seconds"])

        elif tool_name == "get_page_info":
            return await self.browser.get_info()

        elif tool_name == "task_complete":
            self.task_completed = True
            self.task_result = {
                "summary": tool_input["summary"],
                "success": tool_input["success"]
            }
            return {"acknowledged": True}

        elif tool_name == "ask_user":
            if self.confirm_callback:
                answer = await self.confirm_callback(f"\n❓ Agent asks: {tool_input['question']}\nYour answer: ")
                return {"user_response": answer}
            return {"error": "No way to ask user"}

        else:
            return {"error": f"Unknown tool: {tool_name}"}

    def _truncate_context(self):
        """
        Keep context within limits.
        Strategy: always keep first message (task), drop oldest middle messages,
        keep recent N messages for continuity.
        """
        if len(self.messages) <= self.max_messages:
            return

        # Keep first message (original task) + last (max_messages - 2) messages
        keep_recent = self.max_messages - 2
        self.messages = [self.messages[0]] + self.messages[-keep_recent:]
        self.on_message("  ⚙️  Context trimmed (old messages dropped)")

    def _strip_old_screenshots(self):
        """Remove all screenshots from history except the very last one."""
        # Collect indices of messages that contain a screenshot image
        screenshot_indices = []
        for i, msg in enumerate(self.messages):
            if msg["role"] != "user" or not isinstance(msg.get("content"), list):
                continue
            for block in msg["content"]:
                if not isinstance(block, dict) or block.get("type") != "tool_result":
                    continue
                content = block.get("content")
                if isinstance(content, list) and any(
                    isinstance(item, dict) and item.get("type") == "image"
                    for item in content
                ):
                    screenshot_indices.append(i)

        # Replace all but the last screenshot with a text placeholder
        for i in screenshot_indices[:-1]:
            for block in self.messages[i]["content"]:
                if not isinstance(block, dict) or block.get("type") != "tool_result":
                    continue
                content = block.get("content")
                if isinstance(content, list) and any(
                    isinstance(item, dict) and item.get("type") == "image"
                    for item in content
                ):
                    block["content"] = [{"type": "text", "text": "[previous screenshot removed to save context]"}]

    async def run_task(self, task: str, max_iterations: int = 50):
        """
        Execute a task autonomously.

        Args:
            task: Natural language description of what to do
            max_iterations: Maximum number of agent iterations (safety limit)
        """
        self.task_completed = False
        self.task_result = None
        self.messages = []

        system_prompt = """Browser automation agent. Viewport: 1280x900.

EFFICIENCY RULES (CRITICAL):
- Take screenshot ONLY: after navigation, when stuck, or every 3-4 actions
- DO NOT screenshot after every click/scroll - trust the action succeeded
- Scroll in large chunks (800-1000px), not small steps
- DO NOT use wait() unless page is loading - actions have built-in waits
- Chain multiple actions before taking a screenshot to verify

CLICK PRIORITY: click_by_text > click_at_coordinates > click_element
USE query_dom ONLY for: input field selectors, when click_by_text fails

WORKFLOW:
1. Screenshot to see page
2. Do 2-4 actions (click, scroll, type) WITHOUT screenshotting between each
3. Screenshot to verify progress
4. Repeat until done
5. Call task_complete with summary

If stuck: Escape (close popup), scroll, go_back. If blocked (login needed): ask_user."""

        # Initial message
        self.messages.append({
            "role": "user",
            "content": f"Task: {task}\n\nStart working on this task. Begin by navigating to an appropriate website if needed, or analyzing the current page."
        })

        iteration = 0
        while not self.task_completed and iteration < max_iterations:
            iteration += 1

            # Context management: truncate old messages, keep task context
            self._truncate_context()

            # Call Claude (with retry on 429)
            response = self._call_api(
                model=self.resolver.get("sonnet"),
                max_tokens=2048,  # Reduced - agent responses are usually short
                system=system_prompt,
                tools=get_tools(),
                messages=self.messages
            )

            # Process response
            assistant_content = []
            tool_results = []

            for block in response.content:
                if block.type == "text":
                    if block.text.strip():
                        self.on_message(f"🤖 Assistant: {block.text}")
                    assistant_content.append({"type": "text", "text": block.text})

                elif block.type == "tool_use":
                    tool_name = block.name
                    tool_input = block.input
                    tool_id = block.id

                    self.on_tool_call(tool_name, tool_input)

                    assistant_content.append({
                        "type": "tool_use",
                        "id": tool_id,
                        "name": tool_name,
                        "input": tool_input
                    })

                    # Execute tool
                    result = await self._execute_tool(tool_name, tool_input)
                    self.on_tool_result(tool_name, result)

                    # Handle screenshot specially - include as image in response
                    if tool_name == "take_screenshot" and result.get("success"):
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": tool_id,
                            "content": [
                                {
                                    "type": "image",
                                    "source": {
                                        "type": "base64",
                                        "media_type": "image/jpeg",
                                        "data": result["screenshot"]
                                    }
                                },
                                {
                                    "type": "text",
                                    "text": "Screenshot captured. Analyze what you see."
                                }
                            ]
                        })
                    else:
                        # Regular tool result
                        result_for_message = {k: v for k, v in result.items() if k != "screenshot"}
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": tool_id,
                            "content": json.dumps(result_for_message, ensure_ascii=False)
                        })

            # Add assistant message
            self.messages.append({"role": "assistant", "content": assistant_content})

            # Add tool results if any
            if tool_results:
                self.messages.append({"role": "user", "content": tool_results})
                self._strip_old_screenshots()

            # Check if we should stop
            if response.stop_reason == "end_turn" and not tool_results:
                # Model finished without tool calls and task not marked complete
                self.on_message("⚠️  Agent stopped without completing task. Prompting to continue...")
                self.messages.append({
                    "role": "user",
                    "content": "Please continue working on the task. If you're done, call task_complete. If you're stuck, explain what's blocking you."
                })

        if not self.task_completed:
            self.on_message(f"⚠️  Reached maximum iterations ({max_iterations})")
            return {"success": False, "reason": "max_iterations_reached"}

        return self.task_result
