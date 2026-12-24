import pytest

from log_masking import mask_tokens

# Shaped like the API's tokens: 43 URL-safe characters.
TOKEN = "abcdEFGH0123_-ijklMNOP4567qrstUVWX89yz_ABCD"


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("GET /mcp/secret-token/agent-a HTTP/1.1", "GET /mcp/secr.../agent-a HTTP/1.1"),
        (f"token {TOKEN}.", "token abcd...."),
        ("site-packages/mcp/server/lowlevel.py", "site-packages/mcp/server/lowlevel.py"),
        ("apps/mcp-server/main.py", "apps/mcp-server/main.py"),
    ],
)
def test_mask_tokens(text, masked):
    assert mask_tokens(text) == masked
