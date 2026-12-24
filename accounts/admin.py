import logging

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.db.models import QuerySet

from accounts.models import Address, User
from accounts.services import delete_user
from common.forms import NORMALIZED_EMAILS

logger = logging.getLogger(__name__)


class AddressInline(admin.StackedInline):
    model = Address
    extra = 0


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ["username"]
    list_display = [
        "username",
        "email",
        "first_name",
        "last_name",
        "is_staff",
        "is_active",
        "email_verified_at",
    ]
    list_filter = ["is_staff", "is_superuser", "is_active"]
    search_fields = ["username", "email", "first_name", "last_name"]
    readonly_fields = ["last_login", "date_joined"]
    fieldsets = [
        (None, {"fields": ["username", "email", "password"]}),
        ("Personal", {"fields": ["first_name", "last_name", "email_verified_at"]}),
        (
            "Permissions",
            {
                "fields": [
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                ]
            },
        ),
        ("Dates", {"fields": ["last_login", "date_joined"]}),
    ]
    add_fieldsets = [
        (
            None,
            {
                "classes": ["wide"],
                "fields": ["username", "email", "password1", "password2"],
            },
        ),
    ]
    formfield_overrides = NORMALIZED_EMAILS
    inlines = [AddressInline]

    def delete_model(self, request, obj: User) -> None:
        user_id = obj.pk
        delete_user(user=obj)
        logger.info("User %s deleted by user %s", user_id, request.user.pk)

    def delete_queryset(self, request, queryset: QuerySet[User]) -> None:
        for user in queryset:
            self.delete_model(request, user)


@admin.register(Address)
class AddressAdmin(admin.ModelAdmin):
    list_display = [
        "first_name",
        "last_name",
        "city",
        "postal_code",
        "country",
        "user",
        "is_default_shipping",
        "is_default_billing",
    ]
    list_filter = ["country", "is_default_shipping", "is_default_billing"]
    list_select_related = ["user"]
    search_fields = [
        "first_name",
        "last_name",
        "company",
        "vat_number",
        "city",
        "postal_code",
        "user__username",
        "user__email",
    ]
    autocomplete_fields = ["user"]
