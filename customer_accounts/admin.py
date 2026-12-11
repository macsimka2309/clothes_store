from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path

from catalog.legal import seller_details

from .forms import HandoffForm
from .fulfillment_admin import fulfillment_page
from .models import DeliveryCity, DeliveryZone, Order, OrderLine, PickupPoint
from .shipping import record_handoff
from .orders import OrderConflict, start_assembly
from .reports import demand_report, source_report


@admin.register(DeliveryZone)
class DeliveryZoneAdmin(admin.ModelAdmin):
    list_display = ("name", "price")


@admin.register(DeliveryCity)
class DeliveryCityAdmin(admin.ModelAdmin):
    list_display = ("name", "cdek_code", "zone")
    search_fields = ("name", "cdek_code")
    list_select_related = ("zone",)


@admin.register(PickupPoint)
class PickupPointAdmin(admin.ModelAdmin):
    list_display = ("code", "city", "address", "is_eligible")
    search_fields = ("code", "city__name", "address")
    list_filter = ("is_eligible",)
    list_select_related = ("city",)


class OrderLineInline(admin.TabularInline):
    model = OrderLine
    fields = readonly_fields = ("title", "cut_name", "color_name", "size_code", "quantity", "unit_price")
    extra = 0

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("number", "status", "created_at", "support_requested_at")
    list_filter = ("status",)
    list_select_related = ("delivery", "cancellation_request")
    fields = readonly_fields = (
        "number", "status", "created_at", "pickup", "recipient", "delivery_price", "delivery_terms",
        "shipped_at", "tracking_number", "tracking_status", "support_requested_at",
    )
    inlines = [OrderLineInline]
    change_form_template = "customer_accounts/admin_order.html"
    change_list_template = "customer_accounts/admin_order_list.html"

    @admin.display(description="ПВЗ СДЭК")
    def pickup(self, order):
        delivery = order.delivery
        return f"{delivery.city_name}, {delivery.pickup_address} · {delivery.pickup_code}"

    @admin.display(description="Получатель")
    def recipient(self, order):
        return f"{order.delivery.recipient_name} · {order.delivery.recipient_phone}"

    @admin.display(description="Обращение об отмене", ordering="cancellation_request__requested_at")
    def support_requested_at(self, order):
        related = getattr(order, "cancellation_request", None)
        return related.requested_at if related else None

    @admin.display(description="Доставка с покупателя, ₽")
    def delivery_price(self, order):
        return order.delivery.delivery_price

    @admin.display(description="Условия для накладной")
    def delivery_terms(self, order):
        return "Выдача в ПВЗ · оплата при получении · примерка · частичный выкуп"

    @admin.display(description="Уведомление о трек-номере")
    def tracking_status(self, order):
        notice = getattr(order, "tracking_notification", None)
        return notice.get_status_display() if notice else None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def change_view(self, request, object_id, form_url="", extra_context=None):
        context = {
            **(extra_context or {}),
            "can_start_assembly": self.can_start_assembly(request),
            "can_handoff": self.can_handoff(request),
            "can_settle_order": self.can_settle_order(request),
        }
        return super().change_view(request, object_id, form_url, context)

    def can_start_assembly(self, request):
        return self.has_view_permission(request) and request.user.has_perm("customer_accounts.start_order_assembly")

    def can_handoff(self, request):
        return self.has_view_permission(request) and request.user.has_perm("customer_accounts.handoff_order")

    def can_settle_order(self, request):
        return self.has_view_permission(request) and request.user.has_perm("customer_accounts.settle_order")

    def get_urls(self):
        return [
            path("reports/", self.admin_site.admin_view(self.reports_view), name="customer_accounts_order_reports"),
            path(
                "<int:order_id>/return-instructions/", self.admin_site.admin_view(self.return_instructions_view),
                name="customer_accounts_order_return_instructions",
            ),
            path(
                "<int:order_id>/fulfillment/", self.admin_site.admin_view(self.fulfillment_view),
                name="customer_accounts_order_fulfillment",
            ),
            path(
                "<int:order_id>/handoff/", self.admin_site.admin_view(self.handoff_view),
                name="customer_accounts_order_handoff",
            ),
            path(
                "<int:order_id>/start-assembly/", self.admin_site.admin_view(self.start_assembly_view),
                name="customer_accounts_order_start_assembly",
            ),
            *super().get_urls(),
        ]

    def reports_view(self, request):
        if not self.has_view_permission(request):
            raise PermissionDenied
        if request.method not in {"GET", "HEAD"}:
            return HttpResponseNotAllowed(["GET", "HEAD"])
        return render(request, "customer_accounts/admin_reports.html", {
            **self.admin_site.each_context(request),
            "title": "Спрос и источники",
            "sources": source_report(),
            "demand": demand_report(),
        })

    def start_assembly_view(self, request, order_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not self.can_start_assembly(request):
            raise PermissionDenied
        try:
            start_assembly(order_id)
        except OrderConflict as error:
            self.message_user(request, str(error), level=messages.ERROR)
        else:
            self.message_user(request, "Заказ на сборке.", level=messages.SUCCESS)
        return redirect("admin:customer_accounts_order_change", order_id)


    def handoff_view(self, request, order_id):
        if request.method not in {"GET", "HEAD", "POST"}:
            return HttpResponseNotAllowed(["GET", "HEAD", "POST"])
        if not self.can_handoff(request):
            raise PermissionDenied
        order = get_object_or_404(Order, pk=order_id)
        form = HandoffForm(
            request.POST if request.method == "POST" else None,
            initial={"tracking_number": order.tracking_number},
        )
        if request.method == "POST" and form.is_valid():
            try:
                record_handoff(order.pk, request.user, form.cleaned_data["tracking_number"])
            except OrderConflict as error:
                form.add_error(None, str(error))
            else:
                return redirect("admin:customer_accounts_order_change", order.pk)
        return render(request, "customer_accounts/admin_handoff.html", {
            **self.admin_site.each_context(request), "form": form, "order": order,
        })


    def fulfillment_view(self, request, order_id):
        if not self.can_settle_order(request):
            raise PermissionDenied
        return fulfillment_page(request, order_id, self.admin_site)


    def return_instructions_view(self, request, order_id):
        if request.method not in {"GET", "HEAD"}:
            return HttpResponseNotAllowed(["GET", "HEAD"])
        order = get_object_or_404(Order, pk=order_id)
        if not self.has_view_permission(request, order):
            raise PermissionDenied
        return render(request, "legal/return_insert.html", {**seller_details(), "order_number": order.number})
