"""The error saying that a file's text does not parse as its format."""


def parse_error(file_format: str) -> ValueError:
    """Return the error saying that a file's text is not valid in the format."""
    return ValueError(f"it is not valid {file_format}")
