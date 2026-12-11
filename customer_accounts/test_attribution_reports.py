from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from catalog.inventory import receive_marked_stock
from catalog.test_data import receipt_data
from catalog.tests import MediaTestMixin
from catalog.views import color_url

from .attribution import SOURCE_COOKIE, SOURCE_WINDOW
from .fulfillment import record_fulfillment, record_refund, register_return
from .models import CartLine, DeliveryStatus, Order, OrderReturn, StockAlert
from .orders import cancel_order, start_assembly
from .shipping import record_handoff
from .test_cart_login import test_customer
from .test_orders import confirm_delivery, order_fixtures


class AttributionReportTests(MediaTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.m, self.l, self.point = order_fixtures()
        self.buyer = test_customer()
        self.seller = get_user_model().objects.create_user(username="seller", is_staff=True)
        self.seller.groups.add(Group.objects.get(name="Администраторы магазина"))
        self.client.force_login(self.buyer)
        self.home = reverse("catalog:index")
        self.reports = reverse("admin:customer_accounts_order_reports")

    def place_order(self, *lines):
        for variant, quantity in lines:
            CartLine.objects.create(user=self.buyer, variant=variant, quantity=quantity)
        delivery = confirm_delivery(self, self.client, self.point)
        self.assertEqual(self.client.post(reverse("customer_accounts:create_order", args=[delivery.pk])).status_code, 302)
        return Order.objects.get(delivery=delivery)

    def test_latest_tag_direct_visit_expiration_and_late_pickup(self):
        with patch("django.core.signing.time") as clock:
            clock.time.return_value = 1_800_000_000
            first = self.client.get(self.home, {"ref": "post-A"})
            self.assertEqual(int(first.cookies[SOURCE_COOKIE]["max-age"]), SOURCE_WINDOW.total_seconds())
            self.assertTrue(first.cookies[SOURCE_COOKIE]["secure"])
            self.assertTrue(first.cookies[SOURCE_COOKIE]["httponly"])
            self.assertEqual(first.cookies[SOURCE_COOKIE]["samesite"], "Lax")
            clock.time.return_value += 600
            product_url = color_url(self.m.color.product, self.m.color, self.m.size.code)
            self.assertIn(SOURCE_COOKIE, self.client.get(f"{product_url}&ref=post-B").cookies)
            last_tag = clock.time.return_value
            clock.time.return_value = last_tag + SOURCE_WINDOW.total_seconds() - 1
            self.assertNotIn(SOURCE_COOKIE, self.client.get(self.home).cookies)
            self.assertNotIn(SOURCE_COOKIE, self.client.get(self.home, {"ref": "bad tag"}).cookies)
            signed = self.client.cookies[SOURCE_COOKIE].value
            order = self.place_order((self.m, 1))
            self.assertEqual(order.source, "post-B")
            self.assertEqual(self.client.cookies[SOURCE_COOKIE].value, signed)

            clock.time.return_value = last_tag + SOURCE_WINDOW.total_seconds() + 1
            untagged = self.place_order((self.l, 1))
            self.assertEqual(untagged.source, "")
            self.client.get(self.home, {"ref": "post-C"})
            self.client.post(reverse("customer_accounts:create_order", args=[order.delivery_id]))
            start_assembly(order.pk)
            record_handoff(order.pk, self.seller, "")
            record_fulfillment(order.pk, "purchase", {order.lines.get().pk: 1})
            order.refresh_from_db()
            self.assertEqual(order.source, "post-B")

    def test_source_report_partial_purchase_and_actual_refund(self):
        receive_marked_stock(variant_id=self.m.pk, actor=self.seller, **receipt_data(1, start=88888))
        self.client.get(self.home, {"ref": "partner-42"})
        cancelled = self.place_order((self.m, 1))
        cancel_order(self.buyer, cancelled.pk)
        order = self.place_order((self.m, 2), (self.l, 1))
        start_assembly(order.pk)
        record_handoff(order.pk, self.seller, "")
        m_line = order.lines.get(variant=self.m)
        l_line = order.lines.get(variant=self.l)
        record_fulfillment(order.pk, "purchase", {m_line.pk: 2, l_line.pk: 0})
        returned = register_return(order.pk, m_line.pk, uuid4(), OrderReturn.Kind.AFTER_PURCHASE, 1)
        record_refund(order.pk, returned.pk, Decimal("2490.00"))
        register_return(order.pk, m_line.pk, uuid4(), OrderReturn.Kind.AFTER_PURCHASE, 1)
        register_return(order.pk, l_line.pk, uuid4(), OrderReturn.Kind.UNCLAIMED, 1)

        self.assertEqual(self.client.get(self.reports).status_code, 302)
        staff_without_permission = get_user_model().objects.create_user(username="other", is_staff=True)
        self.client.force_login(staff_without_permission)
        self.assertEqual(self.client.get(self.reports).status_code, 403)
        self.client.force_login(self.seller)
        response = self.client.get(self.reports)
        self.assertContains(response, "partner-42")
        row, = response.context["sources"]
        self.assertEqual(row, {
            "source": "partner-42", "orders": 2, "purchased_units": 2,
            "goods_paid": Decimal("4980.00"), "delivery_paid": Decimal("350.00"), "paid": Decimal("5330.00"),
            "refunded": Decimal("2490.00"), "net": Decimal("2840.00"),
        })
        self.assertContains(self.client.get(reverse("admin:customer_accounts_order_changelist")), self.reports)

    def test_demand_by_variant_includes_guests_and_excludes_completed_alerts(self):
        StockAlert.objects.create(variant=self.m, channel="email", recipient="guest@example.test")
        StockAlert.objects.create(variant=self.m, channel="email", recipient="buyer@example.test")
        StockAlert.objects.create(variant=self.l, channel="email", recipient="guest@example.test")
        StockAlert.objects.create(variant=self.l, channel="email", recipient="", delivery_status=DeliveryStatus.ACCEPTED)
        self.client.force_login(self.seller)
        response = self.client.get(self.reports)
        self.assertNotContains(response, "guest@example.test")
        self.assertEqual([(row["size"], row["buyers"]) for row in response.context["demand"]], [("M", 2), ("L", 1)])
