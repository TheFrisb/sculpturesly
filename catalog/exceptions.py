from common.exceptions import BusinessError


class ProductHasNoVariantsError(BusinessError):
    code = "no_variants"
    message = "A product needs at least one variant before it can be published."


class ProductHasNoDescriptionError(BusinessError):
    code = "no_description"
    message = "A product needs a short description before it can be published."


class ProductHasNoCategoryError(BusinessError):
    code = "no_category"
    message = "A product needs a category before it can be published."


class ProductHasNoPhotoError(BusinessError):
    code = "no_photo"
    message = "A product needs a photo before it can be published."


class AttributeNotAssignedError(BusinessError):
    code = "attribute_not_assigned"
    message = "%(value)s is not a %(scope)s attribute value of this product type."


class SingleValueAttributeError(BusinessError):
    """Several values for a dropdown attribute."""

    code = "single_value"
    message = "%(attribute)s accepts a single value."


class RequiredAttributeMissingError(BusinessError):
    """No value for a required or variant-selection attribute."""

    code = "attribute_required"
    message = "Required attributes are missing: %(attributes)s."


class DuplicateVariantError(BusinessError):
    """Variant-selection values already used by a sibling variant."""

    code = "duplicate_variant"
    message = "Another variant of this product already has this combination."


class CategoryCycleError(BusinessError):
    code = "category_cycle"
    message = "%(category)s cannot be moved under itself or one of its subcategories."


class AttributeValueInUseError(BusinessError):
    """A value that a collection goes by cannot be deleted."""

    code = "value_in_use"
    message = (
        "%(values)s cannot be deleted while a collection goes by it: "
        "%(collections)s. Change or delete the collection first."
    )


class CollectionCycleError(BusinessError):
    code = "collection_cycle"
    message = "%(collection)s cannot belong to itself or to a collection under it."


class CollectionTargetError(BusinessError):
    """A collection leads straight to a page with pieces, never by way of another."""

    code = "collection_target"
    message = (
        "%(collection)s cannot lead to another page while a collection leads to it."
    )


class EmptyCollectionLineError(BusinessError):
    code = "empty_line"
    message = (
        "A line that names nothing holds no piece. Name a category, a filter value, "
        "a price, a size, the stock or the parcel."
    )


class SearchWordTakenError(BusinessError):
    """A word means one thing, or a search could not know what to open."""

    code = "search_word_taken"
    message = "“%(word)s” already belongs to the search entry %(entry)s."
