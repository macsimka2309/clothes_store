from uuid import UUID

from django.shortcuts import get_object_or_404, redirect, render
from django.http import HttpResponseBadRequest, HttpResponseNotAllowed

from .fulfillment import approve_restock, receive_return, record_fulfillment, record_refund, register_return
from .fulfillment_forms import FulfillmentForm, RefundForm, RegisterReturnForm, RestockForm
from .models import FulfillmentResult, Order, OrderReturn
from .orders import OrderConflict


def fulfillment_page(request, order_id, admin_site):
    if request.method not in {"GET", "HEAD", "POST"}:
        return HttpResponseNotAllowed(["GET", "HEAD", "POST"])
    order = get_object_or_404(Order.objects.select_related("delivery"), pk=order_id)
    lines = list(order.lines.all())
    outcome = FulfillmentResult.objects.filter(order=order).first()
    fulfillment_form = FulfillmentForm(lines=lines)
    return_form = RegisterReturnForm(lines=lines)
    error = ""
    if request.method == "POST":
        action = request.POST.get("action")
        status = 400
        try:
            if action == "record":
                fulfillment_form = FulfillmentForm(request.POST, lines=lines)
                if fulfillment_form.is_valid():
                    record_fulfillment(order.pk, fulfillment_form.cleaned_data["kind"], fulfillment_form.quantities())
                    return redirect("admin:customer_accounts_order_fulfillment", order.pk)
            elif action == "register":
                return_form = RegisterReturnForm(request.POST, lines=lines)
                if return_form.is_valid():
                    data = return_form.cleaned_data
                    register_return(order.pk, data["line"], data["request_id"], data["kind"], data["quantity"])
                    return redirect("admin:customer_accounts_order_fulfillment", order.pk)
            elif action in {"receive", "restock", "refund"}:
                try:
                    return_id = UUID(request.POST.get("return_id", ""))
                except ValueError:
                    return HttpResponseBadRequest("Некорректный номер возврата.")
                if action == "receive":
                    receive_return(order.pk, return_id)
                    return redirect("admin:customer_accounts_order_fulfillment", order.pk)
                if action == "restock":
                    restock_form = RestockForm(request.POST)
                    if restock_form.is_valid():
                        approve_restock(order.pk, return_id, request.user, **restock_form.cleaned_data)
                        return redirect("admin:customer_accounts_order_fulfillment", order.pk)
                else:
                    refund_form = RefundForm(request.POST)
                    if refund_form.is_valid():
                        record_refund(order.pk, return_id, refund_form.cleaned_data["amount"])
                        return redirect("admin:customer_accounts_order_fulfillment", order.pk)
            else:
                return HttpResponseBadRequest("Некорректное действие.")
        except OrderConflict as conflict:
            error = str(conflict)
            status = 409
        if not error:
            error = "Проверьте значения полей формы."
    else:
        status = 200

    return render(request, "customer_accounts/admin_fulfillment.html", {
        **admin_site.each_context(request), "title": f"Выдача и возвраты · {order.number}",
        "order": order, "lines": lines, "outcome": outcome, "error": error,
        "fulfillment_form": fulfillment_form, "return_form": return_form,
        "returns": OrderReturn.objects.filter(line__order=order).select_related("line"),
    }, status=status)
