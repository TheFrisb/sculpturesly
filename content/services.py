from content.models import Post
from content.prose import reading_minutes, to_plain

SENTENCE_ENDS = (".", "!", "?", "…", ":")


def update_post_text(*, post: Post) -> Post:
    """Rewrite the post's body_text and reading_minutes from its sections.

    body_text is what search matches and quotes: each section's heading, text, quote
    and caption without their marks, each closed as a sentence. The database
    rebuilds search_vector from it.

    Args:
        post: Saved post whose sections changed.

    Returns:
        The post with both fields saved.
    """
    parts = []
    for section in post.sections.all():
        parts += [
            section.heading,
            to_plain(section.text),
            to_plain(section.quote),
            to_plain(section.caption),
        ]
    post.body_text = " ".join(
        part if part.endswith(SENTENCE_ENDS) else f"{part}." for part in parts if part
    )
    post.reading_minutes = reading_minutes(f"{post.standfirst} {post.body_text}")
    post.save(update_fields=["body_text", "reading_minutes", "last_updated_at"])
    return post
