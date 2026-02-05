"""
Security layer - asks for confirmation before destructive actions.
"""
import re
from typing import Optional


# Patterns that indicate potentially destructive actions
DESTRUCTIVE_PATTERNS = [
    # Payment/Purchase
    r'(оплат|купи|заказ|checkout|pay|purchase|buy|order|корзин|cart)',
    r'(подтверд|confirm|submit).*(заказ|order|покупк|purchase)',
    # Deletion
    r'(удал|delete|remove|убра).*(аккаунт|account|профил|profile|данн|data|файл|file|письм|email|mail|сообщ|message)',
    # Account actions
    r'(выйти|logout|sign.?out|отписа|unsubscribe)',
    r'(закры|close|деактив|deactivate).*(аккаунт|account)',
    # Sending/Publishing
    r'(отправ|send|опублик|publish|пост|post).*(сообщ|message|письм|email|mail)',
    # Financial
    r'(перевод|transfer|вывод|withdraw|deposit)',
]

DESTRUCTIVE_KEYWORDS = [
    'оплатить', 'купить', 'заказать', 'удалить', 'отправить',
    'pay', 'buy', 'purchase', 'delete', 'remove', 'send', 'submit',
    'checkout', 'confirm order', 'place order', 'complete purchase'
]


class SecurityLayer:
    """Checks actions for potential destructive operations."""

    def __init__(self, auto_approve: bool = False):
        self.auto_approve = auto_approve
        self._patterns = [re.compile(p, re.IGNORECASE) for p in DESTRUCTIVE_PATTERNS]

    def is_destructive(self, action: str, context: str = "") -> bool:
        """Check if action might be destructive."""
        combined = f"{action} {context}".lower()

        # Check patterns
        for pattern in self._patterns:
            if pattern.search(combined):
                return True

        # Check keywords
        for keyword in DESTRUCTIVE_KEYWORDS:
            if keyword.lower() in combined:
                return True

        return False

    async def check_action(self, action_type: str, details: dict, confirm_callback) -> tuple[bool, Optional[str]]:
        """
        Check action and request confirmation if needed.

        Returns:
            (approved, reason) - whether to proceed and why
        """
        # Build action description
        action_desc = f"{action_type}: {details}"

        # Check if it's potentially destructive
        context = ""
        if action_type == "click":
            context = details.get("text", "") + " " + details.get("selector", "")
        elif action_type == "navigate":
            context = details.get("url", "")
        elif action_type == "type":
            context = details.get("text", "")

        if not self.is_destructive(action_desc, context):
            return True, None

        # This looks destructive - need confirmation
        if self.auto_approve:
            return True, "Auto-approved (dangerous mode)"

        # Ask for confirmation via callback
        message = f"""
⚠️  POTENTIALLY DESTRUCTIVE ACTION DETECTED

Action: {action_type}
Details: {details}

This action may:
- Make a purchase or payment
- Delete data permanently
- Send messages or emails
- Modify account settings

Proceed? (y/n): """

        approved = await confirm_callback(message)
        if approved:
            return True, "User approved"
        else:
            return False, "User rejected destructive action"


def check_task_safety(task: str) -> tuple[bool, str]:
    """
    Quick check if the task description mentions destructive operations.
    Returns (needs_warning, warning_message)
    """
    task_lower = task.lower()

    warnings = []

    if any(w in task_lower for w in ['оплат', 'купи', 'pay', 'buy', 'purchase', 'checkout']):
        warnings.append("This task involves payments/purchases")

    if any(w in task_lower for w in ['удал', 'delete', 'remove']):
        warnings.append("This task involves deletion")

    if any(w in task_lower for w in ['отправ', 'send', 'опублик', 'publish']):
        warnings.append("This task involves sending/publishing")

    if warnings:
        return True, "⚠️  Warning: " + "; ".join(warnings) + ". Agent will ask for confirmation before these actions."

    return False, ""
