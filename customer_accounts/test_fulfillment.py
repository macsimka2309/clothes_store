from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from catalog.inventory import receive_marked_stock
from catalog.models import StockMovement
from catalog.test_data import receipt_data
from catalog.tests import MediaTestMixin

from .models import CartLine, FulfillmentResult, Order, OrderReturn
from .test_cart_login import test_customer
from .test_orders import confirm_delivery, order_fixtures


class FulfillmentTests(MediaTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.first, self.second, point = order_fixtures()
        admin = get_user_model().objects.create_user(username="fulfillment-staff", is_staff=True)
        admin.groups.add(Group.objects.get(name="Администраторы магазина"))
        self.staff = Client()
        self.staff.force_login(admin)
        receive_marked_stock(variant_id=self.first.pk, actor=admin, **receipt_data(1, start=99999))

        buyer = test_customer()
        self.client.force_login(buyer)
        CartLine.objects.create(user=buyer, variant=self.first, quantity=2)
        CartLine.objects.create(user=buyer, variant=self.second, quantity=1)
        delivery = confirm_delivery(self, self.client, point)
        created = self.client.post(reverse("customer_accounts:create_order", args=[delivery.pk]))
        self.order = Order.objects.get(delivery=delivery)
        self.detail = created["Location"]
        self.first_line = self.order.lines.get(variant=self.first)
        self.second_line = self.order.lines.get(variant=self.second)
        self.url = reverse("admin:customer_accounts_order_fulfillment", args=[self.order.pk])
        self.assertRedirects(
            self.staff.post(reverse("admin:customer_accounts_order_start_assembly", args=[self.order.pk])),
            reverse("admin:customer_accounts_order_change", args=[self.order.pk]),
        )
        self.assertEqual(self.staff.post(
            reverse("admin:customer_accounts_order_handoff", args=[self.order.pk]),
            {"tracking_number": ""},
        ).status_code, 302)

    def settle(self, kind, first=0, second=0, **kwargs):
        return self.staff.post(self.url, {
            "action": "record", "kind": kind, f"line_{self.first_line.pk}": first, f"line_{self.second_line.pk}": second,
        }, **kwargs)

    def register(self, line, kind, quantity, request_id=None):
        request_id = request_id or uuid4()
        return request_id, self.staff.post(self.url, {
            "action": "register", "line": line.pk, "kind": kind, "quantity": quantity, "request_id": request_id,
        })

    def phase(self, action, return_id, **extra):
        return self.staff.post(self.url, {"action": action, "return_id": return_id, **extra})

    def assert_stock(self, first, second):
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        self.assertEqual((self.first.on_hand, self.first.available_stock), (first, first))
        self.assertEqual((self.second.on_hand, self.second.available_stock), (second, second))

    def test_partial_purchase_and_only_verified_unclaimed_return_restock(self):
        self.assertRedirects(self.settle("purchase", first=2), self.url)
        self.assertRedirects(self.settle("purchase", first=2), self.url)
        self.assertEqual(self.settle("purchase", first=1).status_code, 409)
        result = FulfillmentResult.objects.get(order=self.order)
        self.assertEqual(result.products_paid, Decimal("4980.00"))
        self.assertEqual(result.delivery_paid, Decimal("350.00"))
        self.assertEqual(result.total_paid, Decimal("5330.00"))
        self.assertContains(self.staff.get(self.url), "Возврат невыкупленных позиций оплачивает магазин")
        self.assert_stock(0, 0)
        return_id, registered = self.register(self.second_line, "unclaimed", 1)
        self.assertRedirects(registered, self.url)
        self.assertRedirects(self.register(self.second_line, "unclaimed", 1, return_id)[1], self.url)
        self.assertEqual(OrderReturn.objects.count(), 1)
        self.assert_stock(0, 0)

        checks = {"quality_ok": "on", "marking_restored": "on"}
        self.assertEqual(self.phase("restock", return_id, **checks).status_code, 409)
        self.assertRedirects(self.phase("receive", return_id), self.url)
        self.assert_stock(0, 0)
        self.assertEqual(self.phase("restock", return_id, quality_ok="on").status_code, 400)
        self.assert_stock(0, 0)
        for _ in range(2):
            self.assertRedirects(self.phase("restock", return_id, **checks), self.url)
        self.assert_stock(0, 1)
        self.assertEqual(self.second.stock_movements.filter(kind=StockMovement.Kind.RETURN).count(), 1)
        self.assertEqual(self.phase("refund", return_id, amount="350.00").status_code, 409)

    def assert_no_payment(self, kind):
        self.assertEqual(self.settle(kind, first=1).status_code, 409)
        self.assertRedirects(self.settle(kind), self.url)
        result = FulfillmentResult.objects.get(order=self.order)
        self.assertEqual((result.products_paid, result.delivery_paid, result.total_paid), (Decimal(0),) * 3)
        self.assertContains(self.staff.get(self.url), "Отправку и возврат оплачивает магазин")
        self.assertContains(self.client.get(self.detail), "К оплате при выдаче 0 ₽")
        self.assert_stock(0, 0)

    def test_full_refusal_has_no_charge(self):
        self.assert_no_payment("refusal")

    def test_no_show_has_no_charge(self):
        self.assert_no_payment("no_show")

    @override_settings(STORE_SUPPORT_EMAIL="support@example.test")
    def test_return_after_purchase_preserves_sale_and_records_actual_refund_separately(self):
        self.assertRedirects(self.settle("purchase", first=2, second=1), self.url)
        self.assertContains(self.client.get(self.detail), "mailto:support@example.test")
        return_id, registered = self.register(self.first_line, "after_purchase", 1)
        self.assertRedirects(registered, self.url)
        self.assertEqual(self.register(self.first_line, "after_purchase", 2)[1].status_code, 409)
        self.assertRedirects(self.phase("refund", return_id, amount="2200.00"), self.url)
        self.assert_stock(0, 0)
        self.assertEqual(OrderReturn.objects.get(pk=return_id).refund_amount, Decimal("2200.00"))
        self.assertRedirects(self.phase("receive", return_id), self.url)
        self.assert_stock(0, 0)
        self.assertRedirects(self.phase("restock", return_id, quality_ok="on", marking_restored="on"), self.url)
        self.assert_stock(1, 0)
        self.first_line.refresh_from_db()
        self.assertEqual(self.first_line.purchased_quantity, 2)
        self.assertEqual(FulfillmentResult.objects.get(order=self.order).total_paid, Decimal("7820.00"))
        self.assertContains(self.client.get(self.detail), "Фактически возвращено")
