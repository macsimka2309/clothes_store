from datetime import timedelta
from decimal import Decimal
from unittest.mock import Mock, patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from catalog.inventory import receive_marked_stock
from catalog.models import StockMovement, StockReservation
from catalog.test_data import receipt_data
from catalog.tests import MediaTestMixin

from .delivery import CodeDelivery
from .flow import CartLoginConfig
from .models import DeliveryStatus, FulfillmentResult, Order, OrderReturn, TrackingNotification
from .test_orders import confirm_delivery, order_fixtures
from .verification import CodePolicy


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class LaunchJourneyTests(MediaTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.m, self.l, self.point = order_fixtures()
        self.seller = get_user_model().objects.create_user(username="test-launch-seller", is_staff=True)
        self.seller.groups.add(Group.objects.get(name="Администраторы магазина"))
        self.staff = Client()
        self.staff.force_login(self.seller)
        unused_telegram = Mock(side_effect=AssertionError("Сценарий должен отправлять только тестовые письма."))
        config = CartLoginConfig(
            CodeDelivery(mail.get_connection(), "store@example.test", unused_telegram),
            CodePolicy(timedelta(minutes=5), 3), timedelta(seconds=30),
        )
        for module in ("views", "shipping"):
            override = patch(f"customer_accounts.{module}.login_config", return_value=config)
            override.start()
            self.addCleanup(override.stop)

    def add_from_product(self, variant, *, source="", register=False):
        product = variant.color.product
        query = {"color": variant.color.slug, "size": variant.size.code}
        if source:
            query["ref"] = source
        page = self.client.get(product.get_absolute_url(), query)
        self.assertContains(page, "Таблица замеров")
        self.assertContains(page, "Добавить в корзину")
        self.assertNotContains(page, "Открыть 3D-примерку")
        for photo in variant.color.photos.all():
            self.assertContains(page, photo.get_absolute_url())
        action_id = page.context["addition_id"]
        added = self.client.post(reverse("customer_accounts:add", args=[variant.pk]), {"request_id": action_id}, follow=True)
        if register:
            self.assertContains(added, "Войдите, чтобы добавить в корзину")
            self.client.post(reverse("customer_accounts:send_email", args=[action_id]), {"email": "buyer@example.test"})
            code = mail.outbox[-1].body.rsplit(" ", 1)[1]
            confirmed = self.client.post(reverse("customer_accounts:confirm", args=[action_id]), {"code": code}, follow=True)
            self.assertContains(confirmed, "Создайте кабинет")
            added = self.client.post(reverse("customer_accounts:register", args=[action_id]), follow=True)
        self.assertContains(added, "Добавлено в корзину")

    def create_order(self):
        delivery = confirm_delivery(self, self.client, self.point)
        response = self.client.post(reverse("customer_accounts:create_order", args=[delivery.pk]), follow=True)
        order = Order.objects.get(delivery=delivery)
        self.assertContains(response, order.number)
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        return order

    def ship(self, order):
        admin_url = reverse("admin:customer_accounts_order_change", args=[order.pk])
        admin_page = self.staff.get(admin_url)
        self.assertContains(admin_page, "TEST-A")
        self.assertContains(admin_page, "Тестовый адрес")
        self.assertContains(admin_page, "+79000000001")
        self.assertContains(admin_page, "Тестовый город")
        self.assertEqual(order.delivery.delivery_price, Decimal("350.00"))
        self.assertFalse(TrackingNotification.objects.filter(order=order).exists())
        self.assertRedirects(
            self.staff.post(reverse("admin:customer_accounts_order_start_assembly", args=[order.pk])), admin_url,
        )
        handoff_url = reverse("admin:customer_accounts_order_handoff", args=[order.pk])
        self.assertContains(self.staff.get(handoff_url), "накладную в личном кабинете СДЭК")
        for _ in range(2):
            with self.captureOnCommitCallbacks(execute=True):
                self.assertRedirects(self.staff.post(handoff_url, {"tracking_number": "TEST-CDEK-01"}), admin_url)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.SHIPPED)
        self.assertFalse(StockReservation.objects.filter(order_number=order.number).exists())
        self.assertEqual(TrackingNotification.objects.get(order=order).status, DeliveryStatus.ACCEPTED)
        self.assertEqual(sum("TEST-CDEK-01" in message.body for message in mail.outbox), 1)
        self.assertContains(
            self.client.get(reverse("customer_accounts:order_detail", args=[order.pk])), "TEST-CDEK-01",
        )
        return reverse("admin:customer_accounts_order_fulfillment", args=[order.pk])

    def register_return(self, url, line, kind):
        request_id = uuid4()
        self.assertRedirects(self.staff.post(url, {
            "action": "register", "line": line.pk, "kind": kind, "quantity": 1, "request_id": request_id,
        }), url)
        return request_id

    def check_return_to_stock(self, url, variant, return_id):
        verified = {"quality_ok": "on", "marking_restored": "on"}
        self.assertEqual(self.staff.post(url, {"action": "restock", "return_id": return_id, **verified}).status_code, 409)
        self.assertRedirects(self.staff.post(url, {"action": "receive", "return_id": return_id}), url)
        variant.refresh_from_db()
        self.assertEqual(variant.available_stock, 0)
        self.assertEqual(self.staff.post(url, {
            "action": "restock", "return_id": return_id, "quality_ok": "on",
        }).status_code, 400)
        for _ in range(2):
            self.assertRedirects(self.staff.post(url, {"action": "restock", "return_id": return_id, **verified}), url)
        variant.refresh_from_db()
        self.assertEqual(variant.available_stock, 1)
        self.assertEqual(variant.stock_movements.filter(kind=StockMovement.Kind.RETURN).count(), 1)

    def test_tagged_visit_through_partial_buyout_return_and_report(self):
        receive_marked_stock(variant_id=self.m.pk, actor=self.seller, **receipt_data(1, start=79901))
        self.add_from_product(self.m, source="test-launch", register=True)
        self.add_from_product(self.m)
        self.add_from_product(self.l)
        order = self.create_order()
        self.assertEqual(order.source, "test-launch")
        m_line, l_line = order.lines.get(variant=self.m), order.lines.get(variant=self.l)
        self.assertEqual((m_line.quantity, l_line.quantity, m_line.unit_price, l_line.unit_price),
                         (2, 1, Decimal("2490.00"), Decimal("2490.00")))
        self.assertEqual(order.delivery.total, Decimal("7820.00"))
        self.assertCountEqual(
            StockReservation.objects.filter(order_number=order.number).values_list("quantity", flat=True), [1, 2],
        )

        url = self.ship(order)
        self.assertRedirects(self.staff.post(url, {
            "action": "record", "kind": "purchase", f"line_{m_line.pk}": 2, f"line_{l_line.pk}": 0,
        }), url)
        outcome = FulfillmentResult.objects.get(order=order)
        self.assertEqual((outcome.products_paid, outcome.delivery_paid, outcome.total_paid),
                         (Decimal("4980.00"), Decimal("350.00"), Decimal("5330.00")))
        self.assertContains(self.staff.get(url), "Возврат невыкупленных позиций оплачивает магазин")
        self.check_return_to_stock(url, self.l, self.register_return(url, l_line, OrderReturn.Kind.UNCLAIMED))
        purchased_return = self.register_return(url, m_line, OrderReturn.Kind.AFTER_PURCHASE)
        self.assertRedirects(self.staff.post(url, {
            "action": "refund", "return_id": purchased_return, "amount": "2490.00",
        }), url)
        self.m.refresh_from_db()
        self.assertEqual(self.m.available_stock, 0)
        self.check_return_to_stock(url, self.m, purchased_return)
        report = self.staff.get(reverse("admin:customer_accounts_order_reports"))
        self.assertContains(report, "test-launch")
        row, = report.context["sources"]
        self.assertEqual((row["orders"], row["purchased_units"], row["paid"], row["refunded"], row["net"]),
                         (1, 2, Decimal("5330.00"), Decimal("2490.00"), Decimal("2840.00")))

    def check_unclaimed_order(self, kind):
        self.add_from_product(self.l, register=True)
        order = self.create_order()
        line = order.lines.get()
        url = self.ship(order)
        self.assertRedirects(self.staff.post(url, {"action": "record", "kind": kind, f"line_{line.pk}": 0}), url)
        outcome = FulfillmentResult.objects.get(order=order)
        self.assertEqual((outcome.products_paid, outcome.delivery_paid, outcome.total_paid), (Decimal(0),) * 3)
        self.assertContains(self.staff.get(url), "Отправку и возврат оплачивает магазин")
        self.check_return_to_stock(url, self.l, self.register_return(url, line, OrderReturn.Kind.UNCLAIMED))

    def test_full_refusal(self):
        self.check_unclaimed_order(FulfillmentResult.Kind.REFUSAL)

    def test_no_show(self):
        self.check_unclaimed_order(FulfillmentResult.Kind.NO_SHOW)

    def test_control_order_from_catalog_without_public_3d(self):
        self.add_from_product(self.m, register=True)
        order = self.create_order()
        self.assertEqual(order.lines.get().size_code, "M")
        self.assertEqual(order.delivery.total, Decimal("2840.00"))
