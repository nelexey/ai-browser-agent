"""
Tool definitions for the browser agent.
"""

TOOLS = [
    {
        "name": "navigate_to_url",
        "description": "Navigate browser to a specific URL. Use this to open websites.",
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Full URL to navigate to (including https://)"
                }
            },
            "required": ["url"]
        }
    },
    {
        "name": "take_screenshot",
        "description": "See current page state. Use sparingly - only after navigation, when stuck, or to verify after 3-4 actions. Viewport: 1280x900.",
        "input_schema": {
            "type": "object",
            "properties": {
                "full_page": {
                    "type": "boolean",
                    "description": "Capture full scrollable page (default: viewport only)",
                    "default": False
                }
            },
            "required": []
        }
    },
    {
        "name": "query_dom",
        "description": "FALLBACK tool: Query page DOM structure. Use ONLY when: 1) need input field selector for type_text, 2) click_by_text failed and need exact selector, 3) need to understand non-visible page structure. This is EXPENSIVE - prefer visual analysis from screenshots.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Your question about page structure. Be specific."
                }
            },
            "required": ["query"]
        }
    },
    {
        "name": "click_element",
        "description": "Click element by CSS selector. Use as LAST RESORT when click_by_text and click_at_coordinates don't work.",
        "input_schema": {
            "type": "object",
            "properties": {
                "selector": {
                    "type": "string",
                    "description": "CSS selector of the element to click (e.g., '#submit-btn', '.menu-item')"
                }
            },
            "required": ["selector"]
        }
    },
    {
        "name": "click_by_text",
        "description": "Click an element by its visible text. PREFERRED method for buttons, links, menu items. Examples: click_by_text('Download'), click_by_text('Sign in'), click_by_text('Submit').",
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "The visible text of the element to click"
                },
                "tag": {
                    "type": "string",
                    "description": "Optional: filter by tag (button, a, div, etc.)"
                },
                "exact": {
                    "type": "boolean",
                    "description": "If true, match text exactly. Default false (partial match).",
                    "default": False
                }
            },
            "required": ["text"]
        }
    },
    {
        "name": "click_at_coordinates",
        "description": "Click at specific screen coordinates (x, y). Use when you SEE an element on screenshot but can't click it by text. Coordinates are relative to viewport (0,0 = top-left corner).",
        "input_schema": {
            "type": "object",
            "properties": {
                "x": {
                    "type": "integer",
                    "description": "X coordinate (pixels from left edge)"
                },
                "y": {
                    "type": "integer",
                    "description": "Y coordinate (pixels from top edge)"
                }
            },
            "required": ["x", "y"]
        }
    },
    {
        "name": "type_text",
        "description": "Type text into an input field. Use query_dom to find the input's selector first. The field is cleared by default.",
        "input_schema": {
            "type": "object",
            "properties": {
                "selector": {
                    "type": "string",
                    "description": "CSS selector of the input element (use query_dom to find it)"
                },
                "text": {
                    "type": "string",
                    "description": "Text to type into the field"
                },
                "clear": {
                    "type": "boolean",
                    "description": "Whether to clear the field before typing. Default true.",
                    "default": True
                }
            },
            "required": ["selector", "text"]
        }
    },
    {
        "name": "press_key",
        "description": "Press a keyboard key. Useful for submitting forms (Enter), navigation (Tab), closing popups (Escape), etc.",
        "input_schema": {
            "type": "object",
            "properties": {
                "key": {
                    "type": "string",
                    "description": "Key to press: Enter, Tab, Escape, ArrowDown, ArrowUp, Backspace, etc."
                }
            },
            "required": ["key"]
        }
    },
    {
        "name": "scroll_page",
        "description": "Scroll page. Use large amounts (800-1000px) to move efficiently. Don't screenshot after each scroll.",
        "input_schema": {
            "type": "object",
            "properties": {
                "direction": {
                    "type": "string",
                    "enum": ["up", "down"],
                    "description": "Direction to scroll"
                },
                "amount": {
                    "type": "integer",
                    "description": "Pixels to scroll. Default 800.",
                    "default": 800
                }
            },
            "required": ["direction"]
        }
    },
    {
        "name": "go_back",
        "description": "Go back to the previous page in browser history.",
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": []
        }
    },
    {
        "name": "wait",
        "description": "Wait for seconds. RARELY needed - actions have built-in waits. Only use for slow-loading dynamic content.",
        "input_schema": {
            "type": "object",
            "properties": {
                "seconds": {
                    "type": "number",
                    "description": "Seconds to wait (0.5-10)",
                    "minimum": 0.5,
                    "maximum": 10
                }
            },
            "required": ["seconds"]
        }
    },
    {
        "name": "get_page_info",
        "description": "Get basic information about the current page (URL, title).",
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": []
        }
    },
    {
        "name": "task_complete",
        "description": "Call this when the task is fully completed. Provide a summary of what was accomplished.",
        "input_schema": {
            "type": "object",
            "properties": {
                "summary": {
                    "type": "string",
                    "description": "Summary of what was accomplished during the task"
                },
                "success": {
                    "type": "boolean",
                    "description": "Whether the task was completed successfully"
                }
            },
            "required": ["summary", "success"]
        }
    },
    {
        "name": "ask_user",
        "description": "Ask the user for additional information or clarification when you cannot proceed without their input.",
        "input_schema": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "The question to ask the user"
                }
            },
            "required": ["question"]
        }
    }
]


def get_tools():
    """Return tool definitions for Claude API."""
    return TOOLS
