from typing import Annotated

from pydantic import AfterValidator, StringConstraints


def _reject_null_characters(text: str) -> str:
    if "\0" in text:
        raise ValueError("must not contain null characters")
    return text


# Text for a String(255) column. PostgreSQL can't store null characters.
ShortText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=255),
    AfterValidator(_reject_null_characters),
]
