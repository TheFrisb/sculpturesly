def normalize_email(email: str) -> str:
    """Return an email address trimmed and lowercased, the form it is compared in.

    Args:
        email: Address as typed or stored.
    """
    return email.strip().lower()
