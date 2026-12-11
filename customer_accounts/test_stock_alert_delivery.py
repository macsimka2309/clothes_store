from datetime import timedelta
from unittest.mock import Mock, patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.db import transaction
from django.test import TestCase
from django.urls import reverse

from catalog.inventory import apply_stock_movement, receive_marked_stock
from catalog.models import StockMovement
from catalog.test_data import receipt_data
from catalog.tests import MediaTestMixin

from .delivery import CodeDelivery
from .flow import CartLoginConfig
from .fulfillment import approve_restock, receive_return, record_fulfillment, register_return
from .models import CartLine, DeliveryStatus, Order, OrderReturn, StockAlert
from .orders import OrderConflict, cancel_order, start_assembly
from .shipping import record_handoff
from .test_cart_login import test_customer
from .test_orders import confirm_delivery, order_fixtures
from .verification import CodePolicy


class StockAlertDeliveryTests(MediaTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.m, self.l, self.point = order_fixtures()
        self.seller = get_user_model().objects.create_user(username="seller")
        self.buyer = test_customer()
        self.client.force_login(self.buyer)
        self.bot = Mock(return_value=True)
        config = CartLoginConfig(
            CodeDelivery(mail.get_connection(), "store@example.test", self.bot),
            CodePolicy(timedelta(minutes=5), 3), timedelta(seconds=30),
        )
        override = patch("customer_accounts.management.commands.send_stock_alerts.login_config", return_value=config)
        override.start()
        self.addCleanup(override.stop)

    def place_order(self):
        CartLine.objects.create(user=self.buyer, variant=self.m, quantity=1)
        delivery = confirm_delivery(self, self.client, self.point)
        response = self.client.post(reverse("customer_accounts:create_order", args=[delivery.pk]))
        self.assertEqual(response.status_code, 302)
        return Order.objects.get(delivery=delivery)

    def alert(self, variant, recipient="buyer@example.test", channel="email"):
        return StockAlert.objects.create(variant=variant, recipient=recipient, channel=channel)

    def recount(self, variant, quantity):
        variant.refresh_from_db()
        return apply_stock_movement(
            variant_id=variant.pk, actor=self.seller, quantity=quantity, kind=StockMovement.Kind.RECOUNT,
            request_id=uuid4(), expected_revision=variant.stock_revision,
        )

    def test_one_released_item_notifies_ten_and_reprocessing_does_not_send_twice(self):
        order = self.place_order()
        for index in range(9):
            self.alert(self.m, f"guest{index}@example.test")
        self.alert(self.m, "12345678", "telegram")
        cancel_order(self.buyer, order.pk)
        cancel_order(self.buyer, order.pk)
        self.assertEqual(self.m.stock_alerts.filter(delivery_status=DeliveryStatus.PENDING).count(), 10)
        with self.settings(STORE_PUBLIC_URL="https://store.example.test"):
            call_command("send_stock_alerts")
            call_command("send_stock_alerts")
        self.assertEqual(len(mail.outbox), 9)
        self.assertCountEqual(
            [message.to[0] for message in mail.outbox], [f"guest{index}@example.test" for index in range(9)],
        )
        self.assertIn("https://store.example.test/stock-alerts/unsubscribe/", mail.outbox[0].body)
        self.assertIn("color=white&size=M", mail.outbox[0].body)
        self.bot.assert_called_once()
        self.assertEqual(self.bot.call_args.kwargs["chat_id"], 12345678)
        self.assertFalse(self.m.stock_alerts.active().exists())
        self.assertEqual(self.m.stock_alerts.filter(delivery_status=DeliveryStatus.ACCEPTED, recipient="").count(), 10)
        self.m.refresh_from_db()
        self.assertEqual((self.m.available_stock, self.m.reserved), (1, 0))
        order = self.place_order()
        cancel_order(self.buyer, order.pk)
        call_command("send_stock_alerts")
        self.assertEqual(len(mail.outbox), 9)
        self.bot.assert_called_once()

    def test_receipt_recount_and_rollback(self):
        self.recount(self.l, 0)
        alert = self.alert(self.l)
        with transaction.atomic():
            self.recount(self.l, 1)
            alert.refresh_from_db()
            self.assertEqual(alert.delivery_status, DeliveryStatus.PENDING)
            transaction.set_rollback(True)
        alert.refresh_from_db()
        self.assertEqual(alert.delivery_status, "")
        receipt = receipt_data(1, start=88888)
        receive_marked_stock(variant_id=self.l.pk, actor=self.seller, **receipt)
        receive_marked_stock(variant_id=self.l.pk, actor=self.seller, **receipt)
        call_command("send_stock_alerts")
        self.assertEqual(len(mail.outbox), 1)
        self.recount(self.l, 0)
        new_alert = self.alert(self.l)
        self.recount(self.l, 1)
        self.recount(self.l, 2)
        call_command("send_stock_alerts")
        new_alert.refresh_from_db()
        self.assertEqual(new_alert.delivery_status, DeliveryStatus.ACCEPTED)
        self.assertEqual(len(mail.outbox), 2)

    def test_verified_return_queues_once_and_unknown_does_not_retry_other_channels(self):
        order = self.place_order()
        start_assembly(order.pk)
        record_handoff(order.pk, self.seller, "")
        line = order.lines.get()
        record_fulfillment(order.pk, "refusal", {line.pk: 0})
        returned = register_return(order.pk, line.pk, uuid4(), OrderReturn.Kind.UNCLAIMED, 1)
        email = self.alert(self.m)
        telegram = self.alert(self.m, "12345678", "telegram")
        receive_return(order.pk, returned.pk)
        with self.assertRaises(OrderConflict):
            approve_restock(order.pk, returned.pk, self.seller, quality_ok=False, marking_restored=True)
        email.refresh_from_db()
        self.assertEqual(email.delivery_status, "")
        approve_restock(order.pk, returned.pk, self.seller, quality_ok=True, marking_restored=True)
        approve_restock(order.pk, returned.pk, self.seller, quality_ok=True, marking_restored=True)
        self.bot.side_effect = TimeoutError
        call_command("send_stock_alerts")
        call_command("send_stock_alerts")
        call_command("send_stock_alerts", retry_rejected=True)
        email.refresh_from_db()
        telegram.refresh_from_db()
        self.assertEqual(email.delivery_status, DeliveryStatus.ACCEPTED)
        self.assertEqual(telegram.delivery_status, DeliveryStatus.UNKNOWN)
        self.assertEqual(len(mail.outbox), 1)
        self.bot.assert_called_once()

    def test_unsubscribe_before_sending_and_retry_explicit_rejection(self):
        order = self.place_order()
        removed = self.alert(self.m)
        retry = self.alert(self.m, "12345678", "telegram")
        cancel_order(self.buyer, order.pk)
        self.client.post(reverse("customer_accounts:stock_alert_unsubscribe", args=[removed.pk]))
        self.bot.return_value = False
        call_command("send_stock_alerts")
        retry.refresh_from_db()
        self.assertEqual(retry.delivery_status, DeliveryStatus.REJECTED)
        self.assertFalse(mail.outbox)
        self.bot.return_value = True
        call_command("send_stock_alerts", retry_rejected=True)
        call_command("send_stock_alerts", retry_rejected=True)
        retry.refresh_from_db()
        self.assertEqual(retry.delivery_status, DeliveryStatus.ACCEPTED)
        self.assertEqual(self.bot.call_count, 2)
