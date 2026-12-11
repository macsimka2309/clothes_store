from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from catalog.inventory import set_order_reservation
from catalog.models import StockMovement, Variant

from .delivery import CodeDelivery
from .models import CodeChannel, CustomerIdentity, DeliveryStatus, Order, TrackingNotification
from .shipping import TRACKING_URL
from .test_order_transitions import OrderTransitionFixtures


class ShippingTests(OrderTransitionFixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.handoff = reverse("admin:customer_accounts_order_handoff", args=[self.order.pk])
        self.telegram = Mock(return_value=True)
        self.config = SimpleNamespace(
            delivery=CodeDelivery(mail.get_connection(), "store@example.test", self.telegram),
        )
        self.assertRedirects(self.staff.post(self.start), self.admin_detail)

    def save_handoff(self, tracking="1234567890", *, config=True):
        with patch("customer_accounts.shipping.login_config", return_value=self.config if config else None):
            with self.captureOnCommitCallbacks(execute=True):
                return self.staff.post(self.handoff, {"tracking_number": tracking})

    def test_invoice_data_handoff_stock_and_only_one_email(self):
        admin_page = self.staff.get(self.admin_detail)
        for label in ("Тестовый адрес", "+79000000001", "Доставка с покупателя", "частичный выкуп", "Передать в СДЭК"):
            self.assertContains(admin_page, label)

        self.assertRedirects(self.save_handoff(), self.admin_detail)
        self.assertRedirects(self.save_handoff(), self.admin_detail)
        order = self.order
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.SHIPPED)
        self.assertIsNotNone(order.shipped_at)
        self.assertEqual(order.tracking_notification.status, DeliveryStatus.ACCEPTED)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["buyer@example.test"])
        self.assertIn("1234567890", mail.outbox[0].body)
        self.assertIn(TRACKING_URL, mail.outbox[0].body)
        self.telegram.assert_not_called()
        for variant in (self.first, self.second):
            variant.refresh_from_db()
            self.assertEqual((variant.on_hand, variant.reserved), (0, 0))
            self.assertFalse(variant.stock_reservations.exists())
            self.assertEqual(variant.stock_movements.filter(kind=StockMovement.Kind.SHIPMENT).count(), 1)
        customer = self.client.get(self.detail)
        self.assertContains(customer, "1234567890")
        self.assertContains(customer, TRACKING_URL)
        self.assertNotContains(customer, "Товары зарезервированы")

    def test_gift_with_two_channels_sends_only_track_and_link_to_buyers_telegram(self):
        CustomerIdentity.objects.create(user=self.buyer, channel=CodeChannel.TELEGRAM, recipient="12345678")
        delivery = self.order.delivery
        delivery.is_gift = True
        delivery.recipient_name = "Тестовый получатель подарка"
        delivery.recipient_phone = "+79000000002"
        delivery.tracking_channel = CodeChannel.TELEGRAM
        delivery.save(update_fields=["is_gift", "recipient_name", "recipient_phone", "tracking_channel"])

        self.assertRedirects(self.save_handoff(""), self.admin_detail)
        self.assertFalse(TrackingNotification.objects.exists())
        self.telegram.assert_not_called()
        self.assertRedirects(self.save_handoff(), self.admin_detail)
        self.assertRedirects(self.save_handoff(), self.admin_detail)
        self.telegram.assert_called_once_with(
            chat_id=12345678, text=f"Трек-номер СДЭК: 1234567890\nОтслеживание: {TRACKING_URL}",
        )
        self.assertEqual(len(mail.outbox), 0)

    def test_timeout_remains_unknown_and_does_not_repeat_send(self):
        self.buyer.customer_identities.update(channel=CodeChannel.TELEGRAM, recipient="12345678")
        delivery = self.order.delivery
        delivery.tracking_channel = CodeChannel.TELEGRAM
        delivery.save(update_fields=["tracking_channel"])
        self.telegram.side_effect = TimeoutError
        self.assertRedirects(self.save_handoff(), self.admin_detail)
        self.assertRedirects(self.save_handoff(), self.admin_detail)
        self.telegram.assert_called_once()
        self.assertEqual(TrackingNotification.objects.get(order=self.order).status, DeliveryStatus.UNKNOWN)

    def test_pending_notice_can_be_sent_later_without_duplicates(self):
        self.assertRedirects(self.save_handoff(config=False), self.admin_detail)
        self.assertEqual(TrackingNotification.objects.get(order=self.order).status, DeliveryStatus.PENDING)
        self.assertEqual(len(mail.outbox), 0)
        with patch("customer_accounts.management.commands.send_tracking_notifications.login_config", return_value=self.config):
            call_command("send_tracking_notifications")
            call_command("send_tracking_notifications")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(TrackingNotification.objects.get(order=self.order).status, DeliveryStatus.ACCEPTED)

    def test_shipment_does_not_make_legacy_unmarked_stock_sellable(self):
        self.first.on_hand = 2
        self.first.save(update_fields=["on_hand"])
        self.assertRedirects(self.save_handoff(), self.admin_detail)
        self.first.refresh_from_db()
        self.assertEqual((self.first.on_hand, self.first.available_stock), (1, 0))
        self.assertFalse(Variant.objects.sellable().filter(pk=self.first.pk).exists())

    def test_incomplete_stock_rolls_back_the_handoff_and_notice(self):
        set_order_reservation(variant_id=self.second.pk, order_number=self.order.number, quantity=0)
        response = self.save_handoff()
        self.assertContains(response, "Резерв заказа расходится с количеством позиции.")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.ASSEMBLING)
        self.assert_stock(1, 0)
        self.assertFalse(TrackingNotification.objects.exists())
        self.assertFalse(self.first.stock_movements.filter(kind=StockMovement.Kind.SHIPMENT).exists())
        self.assertEqual(len(mail.outbox), 0)
