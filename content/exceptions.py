from common.exceptions import BusinessError


class PairClosedError(BusinessError):
    code = "pair_closed"
    message = "This pair is no longer on the home page."


class BrokenStoryError(BusinessError):
    code = "broken_story"
    message = "This text is not in the form of a story: %(reason)s."


class StoryChangedElsewhereError(BusinessError):
    code = "story_changed_elsewhere"
    message = "This story was changed in another window."


class StoryNotReadyError(BusinessError):
    """Something still stops the story; problems lists what, each with its place."""

    code = "story_not_ready"
    message = "The story is not ready for readers."

    def __init__(self, *, problems: list) -> None:
        super().__init__()
        self.problems = problems


class PublishTimePassedError(BusinessError):
    code = "publish_time_passed"
    message = "This time has passed. Choose a later one, or “Now”."


class StoryHasItsDateError(BusinessError):
    code = "story_has_its_date"
    message = "Readers know this story already, so it cannot wait for a day."


class StoryIsPublicError(BusinessError):
    code = "story_is_public"
    message = "Readers can see this story. Take it offline first."


class StoryNotPublicError(BusinessError):
    code = "story_not_public"
    message = "Readers cannot see this story."


class NothingToUndoError(BusinessError):
    code = "nothing_to_undo"
    message = "This can no longer be undone."


class UnreadablePhotoError(BusinessError):
    code = "unreadable_photo"
    message = "%(name)s cannot be opened. Save it as JPEG or PNG and choose it again."


class NotAPhotoError(BusinessError):
    code = "not_a_photo"
    message = "%(name)s is not a photo. Choose a JPEG, PNG, WebP or AVIF file."


class PhotoTooSmallError(BusinessError):
    code = "photo_too_small"
    message = (
        "%(name)s is %(width)s px wide. That is too small to show. Choose a larger "
        "copy."
    )


class UnreadableDraftError(BusinessError):
    code = "unreadable_draft"
    message = "This file cannot be read: %(reason)s. Nothing was added."
