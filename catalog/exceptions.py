from common.exceptions import BusinessError


class ProductHasNoVariantsError(BusinessError):
    """A product without variants was asked to be published."""

    code = "no_variants"
    message = "A product needs at least one variant before it can be published."


class AttributeNotAssignedError(BusinessError):
    """A value's attribute is not assigned to the product type for that scope."""

    code = "attribute_not_assigned"
    message = "%(value)s is not a %(scope)s attribute value of this product type."


class SingleValueAttributeError(BusinessError):
    """A dropdown attribute was given more than one value."""

    code = "single_value"
    message = "%(attribute)s accepts a single value."


class RequiredAttributeMissingError(BusinessError):
    """A required or variant-selection attribute of the product type has no value."""

    code = "attribute_required"
    message = "Required attributes are missing: %(attributes)s."


class DuplicateVariantError(BusinessError):
    """A sibling variant already has the same selection values."""

    code = "duplicate_variant"
    message = "Another variant of this product already has this combination."


class CategoryCycleError(BusinessError):
    """A category was asked to move under itself or one of its descendants."""

    code = "category_cycle"
    message = "%(category)s cannot be moved under itself or one of its subcategories."
