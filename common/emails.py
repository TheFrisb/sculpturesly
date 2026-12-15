def normalize_email(email: str) -> str:
    """Return an email address trimmed and lowercased, for storage and comparison."""
    return email.strip().lower()
