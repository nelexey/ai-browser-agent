"""
Model resolver with fallback chain.
Checks all models once at startup, caches results.
Fallback goes ascending: haiku → sonnet → opus.
"""
import anthropic

MODEL_IDS = {
    "haiku":  "claude-haiku-3-5-20241022",
    "sonnet": "claude-sonnet-4-5-20250929",
    "opus":   "claude-opus-4-5-20251101",
}

# Ascending capability order
FALLBACK_ORDER = ["haiku", "sonnet", "opus"]


class ModelResolver:
    """
    Singleton. Probes all 3 models once at startup.
    get(preferred) → returns preferred if available,
    otherwise walks up: haiku → sonnet → opus.
    """
    _instance: "ModelResolver | None" = None

    def __init__(self, api_key: str | None = None):
        self.client = anthropic.Anthropic(api_key=api_key)
        self.available: dict[str, str] = {}  # name → model_id
        self._checked = False

    @classmethod
    def instance(cls, api_key: str | None = None) -> "ModelResolver":
        if cls._instance is None:
            cls._instance = cls(api_key)
        return cls._instance

    def check(self, print_fn=print):
        """Probe all models once. Must be called before get()."""
        if self._checked:
            return

        print_fn("Probing available models...")
        for name in FALLBACK_ORDER:
            model_id = MODEL_IDS[name]
            try:
                self.client.messages.create(
                    model=model_id,
                    max_tokens=1,
                    messages=[{"role": "user", "content": "."}]
                )
                self.available[name] = model_id
                print_fn(f"  ✓ {name}")
            except Exception as e:
                print_fn(f"  ✗ {name}: {type(e).__name__}")

        self._checked = True
        if not self.available:
            raise RuntimeError("No models available. Check ANTHROPIC_API_KEY.")
        print_fn(f"  → Using models from: {list(self.available.keys())}")

    def get(self, preferred: str) -> str:
        """
        Return model_id for `preferred` tier.
        If unavailable, fallback ascending from that tier up.
        """
        if not self._checked:
            raise RuntimeError("Call check() first")

        try:
            start = FALLBACK_ORDER.index(preferred)
        except ValueError:
            start = 0

        for name in FALLBACK_ORDER[start:]:
            if name in self.available:
                return self.available[name]

        raise RuntimeError(f"No model available at or above '{preferred}'")
