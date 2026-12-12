from django.contrib import admin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import ImageField
from django.forms import FileInput, ModelForm
from django.http import Http404
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html

from .forms import CutPricingForm, ProductPricingForm, ReceiveStockForm, RecountStockForm
from .inventory import apply_stock_movement, receive_marked_stock
from .models import Color, Cut, CutSize, FittingScene, Photo, Product, ProductType, StockMovement, Variant
from .pricing import PriceScope, update_cut, update_product_price


@admin.register(ProductType)
class ProductTypeAdmin(admin.ModelAdmin):
    prepopulated_fields = {"slug": ("name",)}


class SizeInline(admin.TabularInline):
    model = CutSize
    extra = 0


@admin.register(Cut)
class CutAdmin(admin.ModelAdmin):
    form = CutPricingForm
    list_display = ("name", "line", "product_type", "base_price")
    inlines = [SizeInline]

    def get_readonly_fields(self, request, obj=None):
        return ("slug",) if obj else ()

    def get_prepopulated_fields(self, request, obj=None):
        return {} if obj else {"slug": ("name",)}

    def save_model(self, request, obj, form, change):
        if not change:
            super().save_model(request, obj, form, change)
            return
        count = update_cut(
            obj,
            changed_fields=set(form.changed_data) - {"price_scope"},
            price_scope=form.cleaned_data["price_scope"] or PriceScope.NEW_ONLY,
        )
        if count:
            self.message_user(request, f"Карточек с обновлённой ценой: {count}.")


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    form = ProductPricingForm
    list_display = ("title", "cut", "price", "has_individual_price")
    list_filter = ("cut",)
    search_fields = ("title", "slug")

    def get_readonly_fields(self, request, obj=None):
        return ("cut", "slug", "price") if obj else ()

    def get_prepopulated_fields(self, request, obj=None):
        return {} if obj else {"slug": ("title",)}

    def save_model(self, request, obj, form, change):
        individual_price = form.cleaned_data["individual_price"]
        if not change:
            obj.price = individual_price
            super().save_model(request, obj, form, change)
            return
        fields = set(form.changed_data) - {"individual_price"}
        if "individual_price" in form.changed_data:
            update_product_price(obj, individual_price, changed_fields=fields)
        elif fields:
            obj.save(update_fields=fields)


class PhotoInline(admin.TabularInline):
    model = Photo
    extra = 0
    formfield_overrides = {ImageField: {"widget": FileInput}}
    readonly_fields = ("preview",)

    @admin.display(description="Текущая фотография")
    def preview(self, photo):
        if photo.pk:
            return format_html('<a href="{}">Открыть фотографию</a>', photo.get_absolute_url())
        return "—"


class VariantInline(admin.TabularInline):
    model = Variant
    readonly_fields = ("on_hand", "reserved")
    extra = 0
    can_delete = False
    show_change_link = True

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Variant)
class VariantAdmin(admin.ModelAdmin):
    fields = ("color", "size")
    list_display = ("__str__", "on_hand", "reserved", "available", "shortage")
    list_select_related = ("color__product__cut", "size")
    list_filter = ("color__product__cut", "size__code")
    search_fields = ("color__product__title", "color__name", "size__code")
    change_form_template = "admin/catalog/variant/change_form.html"

    def get_queryset(self, request):
        return super().get_queryset(request).with_marked_count()

    def get_readonly_fields(self, request, obj=None):
        return ("color", "size") if obj else ()

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        if not change:
            super().save_model(request, obj, form, change)

    @admin.display(description="Доступно к продаже")
    def available(self, variant):
        return variant.available_stock

    @admin.display(description="Недостача")
    def shortage(self, variant):
        return variant.shortage

    def get_urls(self):
        return [
            path(
                "<int:object_id>/stock/<str:kind>/",
                self.admin_site.admin_view(self.stock_form),
                name="catalog_variant_stock",
            ),
            *super().get_urls(),
        ]

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        if obj:
            context.update(self.stock_context(obj))
            context["recent_movements"] = obj.stock_movements.select_related("actor")[:10]
            context.update(show_save=False, show_save_and_continue=False, show_save_and_add_another=False)
        return super().render_change_form(request, context, add, change, form_url, obj)

    def stock_context(self, variant):
        reservations = list(variant.stock_reservations.all()) if variant.shortage else []
        return {
            "variant": variant,
            "stock_reservations": reservations,
            "unlinked_reserve": variant.shortage and (
                sum(item.quantity for item in reservations) < variant.reserved
            ),
        }

    def stock_form(self, request, object_id, kind):
        if kind not in {StockMovement.Kind.RECEIPT, StockMovement.Kind.RECOUNT} or request.method not in {"GET", "HEAD", "POST"}:
            raise Http404
        variant = self.get_object(request, object_id)
        if variant is None:
            raise Http404
        if not self.has_change_permission(request, variant):
            raise PermissionDenied

        is_recount = kind == StockMovement.Kind.RECOUNT
        form_class = RecountStockForm if is_recount else ReceiveStockForm
        data = request.POST if request.method == "POST" else None
        form = form_class(data, initial={"expected_revision": variant.stock_revision})
        if form.is_valid():
            try:
                if is_recount:
                    movement = apply_stock_movement(
                        variant_id=variant.pk, kind=kind, actor=request.user, **form.cleaned_data,
                    )
                else:
                    movement = receive_marked_stock(
                        variant_id=variant.pk, actor=request.user, **form.cleaned_data,
                    )
            except ValidationError as error:
                form.add_error(None, error)
                variant = self.get_object(request, object_id)
            else:
                self.message_user(
                    request, f"{movement.get_kind_display()}. Физический остаток: {movement.after} шт.",
                )
                return redirect("admin:catalog_variant_change", variant.pk)

        return TemplateResponse(request, "admin/catalog/variant/stock_form.html", {
            **self.admin_site.each_context(request),
            **self.stock_context(variant),
            "opts": self.model._meta,
            "title": StockMovement.Kind(kind).label,
            "form": form,
            "is_recount": is_recount,
            "change_url": reverse("admin:catalog_variant_change", args=[variant.pk]),
        })


@admin.register(Color)
class ColorAdmin(admin.ModelAdmin):
    list_display = ("product", "name", "published_at")
    list_filter = ("product__cut",)
    readonly_fields = ("published_at",)
    inlines = [PhotoInline, VariantInline]

    def get_readonly_fields(self, request, obj=None):
        return (*self.readonly_fields, "product", "slug") if obj else self.readonly_fields

    def get_prepopulated_fields(self, request, obj=None):
        return {} if obj else {"slug": ("name",)}

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        if "cover" in form.base_fields:
            form.base_fields["cover"].queryset = obj.photos.all() if obj else Photo.objects.none()
        return form

    def save_model(self, request, obj, form, change):
        if change:
            obj.save(update_fields=form.changed_data)
        else:
            super().save_model(request, obj, form, change)


class FittingSceneForm(ModelForm):
    class Meta:
        model = FittingScene
        fields = "__all__"
        widgets = {"model_m": FileInput, "model_l": FileInput}

    def clean(self):
        data = super().clean()
        if self.instance.pk and self.instance.ready and data.get("ready") and set(self.changed_data) & {
            "figure_photo", "chest_cm", "model_m", "model_l",
        }:
            self.add_error("ready", "Снимите отметку готовности при изменении проверенных материалов.")
        return data


@admin.register(FittingScene)
class FittingSceneAdmin(admin.ModelAdmin):
    form = FittingSceneForm
    list_display = ("color", "ready")
    list_filter = ("ready",)
    list_select_related = ("color__product",)

    def get_readonly_fields(self, request, obj=None):
        return ("color",) if obj else ()
