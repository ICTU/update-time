"""A version's changes as a changelog records them."""

from typing import Final, Self


class Changes(str):
    """A version's changes as a changelog records them, with the markup they are in and the page they come from."""

    __slots__ = ("markdown", "url")

    markdown: bool
    url: str

    def __new__(cls, changes: str, *, markdown: bool, url: str) -> Self:
        """Create the changes."""
        instance = super().__new__(cls, changes)
        instance.markdown = markdown
        instance.url = url
        return instance


# The changes of a version no changelog records, which no markup is written in.
NO_CHANGES: Final[Changes] = Changes("", markdown=False, url="")
