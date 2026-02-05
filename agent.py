"""
Main AI Agent - orchestrates browser automation using Claude.
"""
import json
import asyncio
import time
from typing import Callable, Optional, Coroutine, Any
from collections import deque
import anthropic

from browser import BrowserController
from dom_analyzer import DOMAnalyzer
from security import SecurityLayer
from tools import get_tools
from model_resolver import ModelResolver


class TaskState:
    """
    Persistent state that survives context trimming.
    Maintains memory of what agent has done and learned.
    """

    def __init__(self):
        self.reset()

    def reset(self):
        """Reset state for new task."""
        self.stage = ""  # Current stage: "reading_resume", "searching", "applying"
        self.stage_progress = ""  # What's been done in current stage
        self.collected_data = {}  # Important data: {"resume": {...}, "vacancies": [...]}
        self.completed_steps = []  # ["Read resume", "Found 3 vacancies", ...]
        self.failed_approaches = []  # ["Click 'Опыт работы' opens edit form, not view"]
        self.recent_actions = deque(maxlen=10)  # Last 10 actions for loop detection
        self.current_url = ""
        self.current_page = ""

    def add_action(self, action: str, outcome: str = ""):
        """Track an action. Returns warning if loop detected."""
        action_key = action.strip().lower()
        self.recent_actions.append(action_key)

        # Detect loops: same action 3+ times in last 6 actions
        recent = list(self.recent_actions)[-6:]
        if recent.count(action_key) >= 3:
            return f"WARNING: You've done '{action}' 3 times recently. This approach isn't working. Try something different."
        return None

    def mark_failed(self, approach: str):
        """Remember that an approach didn't work."""
        if approach not in self.failed_approaches:
            self.failed_approaches.append(approach)
            # Keep only last 10 failed approaches
            if len(self.failed_approaches) > 10:
                self.failed_approaches = self.failed_approaches[-10:]

    def complete_step(self, step: str):
        """Mark a step as completed."""
        if step not in self.completed_steps:
            self.completed_steps.append(step)

    def save_data(self, key: str, value):
        """Save important data."""
        self.collected_data[key] = value

    def get_summary(self) -> str:
        """Generate compact state summary for system prompt."""
        lines = []

        if self.stage:
            lines.append(f"CURRENT STAGE: {self.stage}")
            if self.stage_progress:
                lines.append(f"Progress: {self.stage_progress}")

        if self.completed_steps:
            lines.append(f"COMPLETED: {', '.join(self.completed_steps)}")

        if self.collected_data:
            lines.append("SAVED DATA:")
            for key, value in self.collected_data.items():
                # Compact representation
                if isinstance(value, dict):
                    summary = ", ".join(f"{k}: {str(v)[:50]}" for k, v in list(value.items())[:5])
                    lines.append(f"  {key}: {{{summary}}}")
                elif isinstance(value, list):
                    lines.append(f"  {key}: [{len(value)} items]")
                else:
                    lines.append(f"  {key}: {str(value)[:100]}")

        if self.failed_approaches:
            lines.append(f"FAILED APPROACHES (don't repeat): {'; '.join(self.failed_approaches[-5:])}")

        if self.current_page:
            lines.append(f"CURRENT PAGE: {self.current_page}")

        return "\n".join(lines) if lines else ""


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
        self.max_messages = 12  # Can be aggressive since state is preserved separately

        # Persistent state (survives context trimming)
        self.state = TaskState()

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

    def _get_action_description(self, tool_name: str, tool_input: dict) -> str:
        """Get human-readable description of action for tracking."""
        if tool_name == "navigate_to_url":
            return f"navigate to {tool_input.get('url', '')}"
        elif tool_name == "click_by_text":
            return f"click '{tool_input.get('text', '')}'"
        elif tool_name == "click_element":
            return f"click selector {tool_input.get('selector', '')}"
        elif tool_name == "click_at_coordinates":
            return f"click at ({tool_input.get('x')}, {tool_input.get('y')})"
        elif tool_name == "type_text":
            return f"type into {tool_input.get('selector', '')}"
        elif tool_name == "scroll_page":
            return f"scroll {tool_input.get('direction', 'down')}"
        elif tool_name == "go_back":
            return "go back"
        return tool_name

    async def _execute_tool(self, tool_name: str, tool_input: dict) -> dict:
        """Execute a tool and return the result."""

        # Track action and check for loops
        action_desc = self._get_action_description(tool_name, tool_input)
        loop_warning = self.state.add_action(action_desc)

        if tool_name == "navigate_to_url":
            result = await self.browser.navigate(tool_input["url"])
            if result.get("success"):
                self.state.current_url = tool_input["url"]
                self.state.current_page = result.get("title", "")
            return result

        elif tool_name == "take_screenshot":
            full_page = tool_input.get("full_page", False)
            screenshot = await self.browser.screenshot(full_page)
            result = {"success": True, "screenshot": screenshot}
            if loop_warning:
                result["warning"] = loop_warning
            return result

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

            if loop_warning:
                result["warning"] = loop_warning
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

            result = await self.browser.click_by_text(text, tag, exact)
            if loop_warning:
                result["warning"] = loop_warning
            return result

        elif tool_name == "click_at_coordinates":
            x = tool_input["x"]
            y = tool_input["y"]
            result = await self.browser.click_at(x, y)
            if loop_warning:
                result["warning"] = loop_warning
            return result

        elif tool_name == "type_text":
            clear = tool_input.get("clear", True)
            return await self.browser.type_text(tool_input["selector"], tool_input["text"], clear)

        elif tool_name == "press_key":
            return await self.browser.press_key(tool_input["key"])

        elif tool_name == "scroll_page":
            amount = tool_input.get("amount", 500)
            result = await self.browser.scroll(tool_input["direction"], amount)
            if loop_warning:
                result["warning"] = loop_warning
            return result

        elif tool_name == "go_back":
            return await self.browser.go_back()

        elif tool_name == "wait":
            return await self.browser.wait(tool_input["seconds"])

        elif tool_name == "get_page_info":
            return await self.browser.get_info()

        # New tools for state management
        elif tool_name == "save_info":
            key = tool_input["key"]
            data = tool_input["data"]
            self.state.save_data(key, data)
            self.on_message(f"  💾 Saved: {key}")
            return {"success": True, "message": f"Saved '{key}' to memory. This data persists even if context is trimmed."}

        elif tool_name == "set_stage":
            self.state.stage = tool_input["stage"]
            self.state.stage_progress = tool_input.get("progress", "")
            return {"success": True}

        elif tool_name == "mark_step_done":
            step = tool_input["step"]
            self.state.complete_step(step)
            return {"success": True, "completed_steps": self.state.completed_steps}

        elif tool_name == "mark_failed":
            approach = tool_input["approach"]
            self.state.mark_failed(approach)
            return {"success": True, "message": f"Noted: '{approach}' doesn't work. Will avoid this approach."}

        elif tool_name == "task_complete":
            self.task_completed = True
            self.task_result = {
                "summary": tool_input["summary"],
                "success": tool_input["success"],
                "collected_data": self.state.collected_data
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
        State summary is injected via system prompt, so we can be aggressive here.
        """
        if len(self.messages) <= self.max_messages:
            return False

        # Keep first message (original task) + last (max_messages - 2) messages
        keep_recent = self.max_messages - 2
        self.messages = [self.messages[0]] + self.messages[-keep_recent:]
        self.on_message("  ⚙️  Context trimmed (state preserved in system prompt)")
        return True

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
                    block["content"] = [{"type": "text", "text": "[screenshot removed]"}]

    def _build_system_prompt(self) -> str:
        """Build system prompt including persistent state summary."""
        base_prompt = """Browser automation agent. Viewport: 1280x900.

EFFICIENCY RULES:
- Screenshot ONLY: after navigation, when stuck, or every 3-4 actions
- Scroll in large chunks (800-1000px)
- Chain 2-4 actions before screenshotting

CLICK PRIORITY: click_by_text > click_at_coordinates > click_element
USE query_dom ONLY for: input field selectors, when click_by_text fails

MEMORY TOOLS (IMPORTANT - use these to remember things!):
- save_info: Save important data (resume info, vacancy details). Survives context trimming!
- set_stage: Mark what phase you're in ("reading resume", "searching", "applying")
- mark_step_done: Mark completed milestones
- mark_failed: Remember approaches that didn't work, so you don't repeat them

WORKFLOW:
1. Screenshot → understand page
2. Save any important data you see (save_info)
3. Do 2-4 actions
4. If something doesn't work, mark_failed and try different approach
5. Screenshot to verify
6. When stage complete, mark_step_done and move to next
7. Call task_complete when done

AVOID LOOPS: If you get a warning about repeating an action, STOP and try a completely different approach.
If stuck: press Escape, scroll elsewhere, go_back, or ask_user."""

        # Add state summary if we have any
        state_summary = self.state.get_summary()
        if state_summary:
            return f"{base_prompt}\n\n=== YOUR CURRENT STATE ===\n{state_summary}\n=========================="

        return base_prompt

    def _get_tools(self):
        """Get tools including state management tools."""
        tools = get_tools()

        # Add state management tools
        state_tools = [
            {
                "name": "save_info",
                "description": "Save important information to persistent memory. Use this to remember key data like names, skills, vacancy details. This data survives even when conversation history is trimmed.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string", "description": "Key name for this data (e.g., 'resume', 'vacancy_1', 'skills')"},
                        "data": {"type": "object", "description": "The data to save (can be any JSON object)"}
                    },
                    "required": ["key", "data"]
                }
            },
            {
                "name": "set_stage",
                "description": "Set the current stage of the task. Helps track progress.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "stage": {"type": "string", "description": "Current stage name (e.g., 'reading_resume', 'searching_vacancies', 'applying')"},
                        "progress": {"type": "string", "description": "Brief progress description"}
                    },
                    "required": ["stage"]
                }
            },
            {
                "name": "mark_step_done",
                "description": "Mark a step/milestone as completed.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "step": {"type": "string", "description": "Description of completed step"}
                    },
                    "required": ["step"]
                }
            },
            {
                "name": "mark_failed",
                "description": "Mark an approach as failed so you remember not to repeat it.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "approach": {"type": "string", "description": "Description of what didn't work"}
                    },
                    "required": ["approach"]
                }
            }
        ]

        return tools + state_tools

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
        self.state.reset()  # Fresh state for new task

        # Initial message
        self.messages.append({
            "role": "user",
            "content": f"Task: {task}\n\nStart working on this task. Use save_info to remember important data, set_stage to track progress."
        })

        iteration = 0
        while not self.task_completed and iteration < max_iterations:
            iteration += 1

            # Context management: truncate old messages
            self._truncate_context()

            # Build dynamic system prompt with state
            system_prompt = self._build_system_prompt()

            # Call Claude (with retry on 429)
            response = self._call_api(
                model=self.resolver.get("sonnet"),
                max_tokens=2048,
                system=system_prompt,
                tools=self._get_tools(),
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
                        content_blocks = [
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
                                "text": "Screenshot captured." + (f" {result['warning']}" if result.get('warning') else "")
                            }
                        ]
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": tool_id,
                            "content": content_blocks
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
                    "content": "Continue the task. If blocked, use mark_failed for what didn't work and try a different approach. If done, call task_complete."
                })

        if not self.task_completed:
            self.on_message(f"⚠️  Reached maximum iterations ({max_iterations})")
            return {"success": False, "reason": "max_iterations_reached", "collected_data": self.state.collected_data}

        return self.task_result
