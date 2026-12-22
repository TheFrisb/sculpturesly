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
