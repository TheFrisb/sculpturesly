from collections import defaultdict
from typing import Any

from django.contrib import admin, messages
from django.contrib.admin.widgets import AutocompleteSelectMultiple
from django.core.validators import MaxLengthValidator
from django.db.models import QuerySet
from django.forms import CharField, ModelForm, ModelMultipleChoiceField, Textarea
from django.forms.models import BaseInlineFormSet
from django.http import HttpRequest

from catalog.exceptions import EmptyCollectionLineError
from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Collection,
    CollectionGroup,
    CollectionLine,
    CollectionProduct,
    SearchEntry,
    SearchWord,
)
from catalog.services import (
    check_collection_parent,
    check_collection_target,
    check_search_words,
    make_value_collections,
    remember_collection_slug,
    set_search_words,
    update_search_vectors_of,
)
from common.admin import NoAddMixin, NoDeleteMixin
from discovery.selectors import get_page_url
from discovery.services import count_collection

LINE_CONDITIONS = (
    "categories",
    "values",
    "price_from",
    "price_below",
    "size_from_cm",
    "size_below_cm",
    "is_in_stock",
    "is_parcel",
)
LINE_FIELDS = (
    "categories",
    "values",
    ("price_from", "price_below"),
    ("size_from_cm", "size_below_cm"),
    ("is_in_stock", "is_parcel"),
    "sortable_order",
)
WORD_FIELDS = {f"words_{language.value}": language for language in SearchWord.Language}


def _get_address(page: Collection | CollectionGroup) -> str:
    """Return the address behind the link View on site."""
    return get_page_url(page=page)


class CollectionForm(ModelForm):
    """A collection, which belongs to a wider one and leads to a page with pieces."""

    def clean_parent(self) -> Collection | None:
        parent = self.cleaned_data["parent"]
        check_collection_parent(collection=self.instance, parent=parent)
        return parent

    def clean_opens_category(self) -> Category | None:
        target = self.cleaned_data["opens_category"]
        check_collection_target(collection=self.instance, target=target)
        return target

    def clean_opens_collection(self) -> Collection | None:
        target = self.cleaned_data["opens_collection"]
        check_collection_target(collection=self.instance, target=target)
        return target


class CollectionLineForm(ModelForm):
    """One line of a collection, which must name something."""

    categories = ModelMultipleChoiceField(
        queryset=Category.objects.all(),
        required=False,
        widget=AutocompleteSelectMultiple(
            CollectionLine._meta.get_field("categories"), admin.site
        ),
        help_text="In one of these, or in a subcategory of one.",
    )
    values = ModelMultipleChoiceField(
        queryset=AttributeValue.objects.select_related("attribute"),
        required=False,
        widget=AutocompleteSelectMultiple(
            CollectionLine._meta.get_field("values"), admin.site
        ),
        help_text="Values of one filter are alternatives: Material: Brass and "
        "Material: Copper hold pieces of either. Values of two filters must both "
        "fit: Material: Bronze and Outdoors: All year.",
    )

    def clean(self) -> dict[str, Any]:
        super().clean()
        if not self.errors and not any(map(self.cleaned_data.get, LINE_CONDITIONS)):
            raise EmptyCollectionLineError
        return self.cleaned_data


class CollectionLineInline(admin.StackedInline):
    model = CollectionLine
    form = CollectionLineForm
    extra = 0
    verbose_name = "line"
    verbose_name_plural = (
        "what it holds: the pieces that fit at least one of these lines"
    )

    def get_fieldsets(self, request: HttpRequest, obj: Any = None) -> Any:
        """Return the two pickers first; Django refuses them as a class option."""
        return [(None, {"fields": LINE_FIELDS})]


class CollectionProductInline(admin.TabularInline):
    model = CollectionProduct
    extra = 0
    autocomplete_fields = ["product"]
    verbose_name = "pinned piece"
    verbose_name_plural = (
        "pinned pieces: they always belong and come first, in this order"
    )


@admin.register(Collection)
class CollectionAdmin(admin.ModelAdmin):
    form = CollectionForm
    list_display = [
        "name",
        "group",
        "section",
        "is_published",
        "is_open",
        "stock_count",
        "sortable_order",
    ]
    list_filter = ["group", "is_published", "is_open", "is_in_menu"]
    list_select_related = ["group"]
    search_fields = ["name", "slug"]
    prepopulated_fields = {"slug": ["name"]}
    autocomplete_fields = [
        "theme",
        "parent",
        "listed_in",
        "opens_category",
        "opens_collection",
        "link_attribute",
    ]
    readonly_fields = ["is_open", "stock_count"]
    inlines = [CollectionLineInline, CollectionProductInline]
    fieldsets = [
        (
            None,
            {"fields": ["name", "slug", "is_published", "is_open", "stock_count"]},
        ),
        (
            "Page",
            {
                "description": "The top of the collection's page, and the filter that "
                "its pictures set.",
                "fields": [
                    "heading",
                    "description",
                    "short_line",
                    "long_text",
                    "image",
                    "alt",
                    "link_attribute",
                ],
            },
        ),
        (
            "Place",
            {
                "description": "Where the menus and the index pages show it. Its page "
                "leads back to the index page of its group.",
                "fields": [
                    "group",
                    "section",
                    "short_name",
                    "menu_line",
                    "sortable_order",
                    "theme",
                    "parent",
                    "listed_in",
                    "is_in_menu",
                    "home_order",
                    "all_label",
                ],
            },
        ),
        (
            "Leads elsewhere",
            {
                "description": "For an entry of an index page that opens a page "
                "that exists already.",
                "classes": ["collapse"],
                "fields": ["opens_category", "opens_collection"],
            },
        ),
        (
            "Search",
            {
                "description": "How search results name the collection.",
                "fields": ["seo_title"],
            },
        ),
    ]
    view_on_site = staticmethod(_get_address)

    def save_model(
        self, request: HttpRequest, obj: Collection, form: ModelForm, change: bool
    ) -> None:
        super().save_model(request, obj, form, change)
        if change and "slug" in form.changed_data:
            remember_collection_slug(collection=obj, old_slug=form.initial["slug"])

    def save_related(
        self,
        request: HttpRequest,
        form: ModelForm,
        formsets: list[BaseInlineFormSet],
        change: bool,
    ) -> None:
        super().save_related(request, form, formsets, change)
        collection = count_collection(collection=form.instance)
        enough = "enough" if collection.is_open else "too few"
        self.message_user(
            request,
            f"{collection}: {collection.stock_count} pieces in stock, {enough} for the "
            "menus.",
            messages.SUCCESS,
        )


class GroupCollectionInline(NoAddMixin, NoDeleteMixin, admin.TabularInline):
    model = Collection
    fk_name = "group"
    extra = 0
    fields = [
        "name",
        "section",
        "short_name",
        "menu_line",
        "sortable_order",
        "home_order",
        "is_open",
    ]
    readonly_fields = ["name", "is_open"]
    show_change_link = True
    verbose_name_plural = "collections of the index page, in this order"


@admin.register(CollectionGroup)
class CollectionGroupAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "attribute", "sortable_order"]
    list_select_related = ["attribute"]
    search_fields = ["name", "slug"]
    prepopulated_fields = {"slug": ["name"]}
    autocomplete_fields = ["attribute", "listed_collection"]
    inlines = [GroupCollectionInline]
    view_on_site = staticmethod(_get_address)

    def save_model(
        self, request: HttpRequest, obj: CollectionGroup, form: ModelForm, change: bool
    ) -> None:
        super().save_model(request, obj, form, change)
        if "attribute" not in form.changed_data:
            return
        if obj.attribute is not None:
            make_value_collections(attribute=obj.attribute)
        changed = {form.initial.get("attribute"), obj.attribute_id} - {None}
        for attribute in Attribute.objects.filter(pk__in=changed):
            update_search_vectors_of(attribute=attribute)


def _validate_words(value: str) -> None:
    """Refuse a line that is longer than a word of a search entry can be."""
    for line in value.splitlines():
        MaxLengthValidator(SearchWord.MAX_LENGTH)(line)


def _words_field(*, help_text: str = "") -> CharField:
    """Return a box for the words of a search entry in one language."""
    return CharField(
        required=False,
        widget=Textarea(attrs={"rows": 6, "cols": 40}),
        validators=[_validate_words],
        help_text=help_text,
    )


class SearchEntryForm(ModelForm):
    """A search entry with its words, a box for each language and a line for each."""

    words_en = _words_field(
        help_text="What visitors type, one word or phrase to a line. Capitals, "
        "accents, plurals and small words such as of make no difference."
    )
    words_de = _words_field()
    words_nl = _words_field()
    words_fr = _words_field()
    words_it = _words_field()
    words_es = _words_field()
    words_pl = _words_field()

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        lines = defaultdict(list)
        if self.instance.pk:
            for word in self.instance.words.all():
                lines[word.language].append(word.text)
        for name, language in WORD_FIELDS.items():
            self.fields[name].label = language.label
            self.initial[name] = "\n".join(lines[language])

    def get_words(self) -> dict[str, list[str]]:
        """Return the lines of each box by their language."""
        return {
            language: self.cleaned_data[name].splitlines()
            for name, language in WORD_FIELDS.items()
        }

    def clean(self) -> dict[str, Any]:
        super().clean()
        if not self.errors:
            check_search_words(entry=self.instance, words=self.get_words())
        return self.cleaned_data


@admin.register(SearchEntry)
class SearchEntryAdmin(admin.ModelAdmin):
    form = SearchEntryForm
    list_display = ["name", "opens", "filters", "words"]
    list_select_related = ["category", "collection", "group"]
    search_fields = ["name", "words__text"]
    autocomplete_fields = ["category", "collection", "group", "values", "nearest"]
    fieldsets = [
        (None, {"fields": ["name", "words_en"]}),
        (
            "What it opens",
            {
                "description": "Without a page, a filter or a size, the words stand "
                "for something the shop does not have, and the search shows the "
                "nearest entries.",
                "fields": [
                    "category",
                    "collection",
                    "group",
                    "values",
                    ("size_from_cm", "size_below_cm"),
                    "nearest",
                ],
            },
        ),
        (
            "Other languages",
            {
                "description": "Kept for when the shop speaks them. The search reads "
                "the English words only.",
                "classes": ["collapse"],
                "fields": [name for name in WORD_FIELDS if name != "words_en"],
            },
        ),
    ]

    def get_queryset(self, request: HttpRequest) -> QuerySet[SearchEntry]:
        rows = super().get_queryset(request)
        return rows.prefetch_related("words", "values__attribute")

    @admin.display(description="opens")
    def opens(self, obj: SearchEntry) -> str:
        """Return the names of the pages that the words open."""
        pages = (obj.category, obj.collection, obj.group)
        return ", ".join(page.name for page in pages if page is not None)

    @admin.display(description="sets")
    def filters(self, obj: SearchEntry) -> str:
        """Return the filter values that the words set."""
        return ", ".join(str(value) for value in obj.values.all())

    @admin.display(description="words")
    def words(self, obj: SearchEntry) -> str:
        """Return the English words."""
        english = SearchWord.Language.ENGLISH
        return ", ".join(
            word.text for word in obj.words.all() if word.language == english
        )

    def save_related(
        self,
        request: HttpRequest,
        form: SearchEntryForm,
        formsets: list[BaseInlineFormSet],
        change: bool,
    ) -> None:
        super().save_related(request, form, formsets, change)
        set_search_words(entry=form.instance, words=form.get_words())
