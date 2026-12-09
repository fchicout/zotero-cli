"""What a user needs to know about a provider's API key, in one place (Issue #772)."""

SEMANTIC_SCHOLAR_KEYS_URL = "https://www.semanticscholar.org/product/api#api-key-form"

# Semantic Scholar removes a key that has not been used for 60 days.
SEMANTIC_SCHOLAR_KEY_EXPIRY = (
    "Semantic Scholar removes an API key that has not been used for 60 days; "
    f"if yours lapsed, request a new one at {SEMANTIC_SCHOLAR_KEYS_URL}."
)
