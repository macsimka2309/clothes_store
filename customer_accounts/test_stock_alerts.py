from datetime import timedelta
from unittest.mock import Mock, patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from catalog.inventory import set_order_reservation
from catalog.tests import MediaTestMixin
from catalog.views import color_url

from .delivery import CodeDelivery
from .flow import CartLoginConfig
from .models import AccountLink, CartAddition, CodeChannel, CodeSendCooldown, CustomerIdentity, StockAlert, VerificationCode
from .reports import demand_report
from .test_cart_login import test_customer
from .test_orders import order_fixtures
from .verification import CodePolicy


class StockAlertTests(MediaTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.size_m, self.size_l, _ = order_fixtures()
        self.reserve_m(1)
        self.start_url = reverse("customer_accounts:stock_alert_start", args=[self.size_m.pk])
        self.bot = Mock(return_value=True)
        self.config = CartLoginConfig(
            CodeDelivery(mail.get_connection(), "store@example.test", self.bot),
            CodePolicy(timedelta(minutes=5), 3),
            timedelta(seconds=30),
            telegram_bot="ShopSandboxBot", telegram_webhook_secret="test-secret",
        )
        for module in ("stock_alert_views", "views", "link_views"):
            override = patch(f"customer_accounts.{module}.login_config", return_value=self.config)
            override.start()
            self.addCleanup(override.stop)

    def reserve_m(self, quantity):
        set_order_reservation(variant_id=self.size_m.pk, order_number="TEST-HOLD", quantity=quantity)

    def product_url(self, variant):
        return color_url(variant.color.product, variant.color, variant.size.code)

    def start_email(self, email="buyer@EXAMPLE.TEST"):
        response = self.client.post(self.start_url, {"channel": "email", "email": email})
        self.assertEqual(response.status_code, 302)
        return response["Location"], self.email_code()

    def email_code(self):
        return mail.outbox[-1].body.rsplit(" ", 1)[1]

    def confirm_url(self, page_url):
        return f"{page_url}confirm/"

    def telegram_update(self, token, *, chat_id=12345678, secret="test-secret"):
        return self.client.post(
            reverse("customer_accounts:telegram_start"),
            {"message": {"text": f"/start {token}", "chat": {"type": "private", "id": chat_id}, "from": {"id": chat_id}}},
            content_type="application/json",
            headers={"X-Telegram-Bot-Api-Secret-Token": secret},
        )

    def advance_cooldown(self):
        CodeSendCooldown.objects.update(next_send_at=timezone.now())

    def test_guest_email_duplicate_and_unsubscribe(self):
        self.assertContains(self.client.get(self.product_url(self.size_m)), self.start_url)
        self.assertNotContains(self.client.get(self.product_url(self.size_l)), "Сообщить о поступлении")
        long_email = f"{'a' * 64}@{'b' * 63}.{'c' * 63}.{'d' * 61}.test"
        invalid = self.client.post(self.start_url, {"channel": "email", "email": long_email})
        self.assertIn("email", invalid.context["email_form"].errors)
        self.assertFalse(mail.outbox)
        page, code = self.start_email()
        confirm = self.confirm_url(page)
        self.assertEqual(Client().post(confirm, {"code": code}).status_code, 404)
        wrong_code = f"{(int(code) + 1) % 1_000_000:06d}"
        self.assertContains(self.client.post(confirm, {"code": wrong_code}), "Код неверный")
        self.assertFalse(StockAlert.objects.exists())
        self.assertRedirects(self.client.post(confirm, {"code": code}), page)
        alert = StockAlert.objects.get()
        self.assertEqual((alert.variant, alert.channel, alert.recipient), (self.size_m, "email", "buyer@example.test"))
        self.assertEqual(StockAlert.objects.buyer_count(), 1)
        self.assertFalse(get_user_model().objects.exists())

        self.advance_cooldown()
        duplicate, new_code = self.start_email("buyer@example.test")
        self.assertRedirects(self.client.post(self.confirm_url(duplicate), {"code": new_code}), duplicate)
        self.assertEqual(StockAlert.objects.get().pk, alert.pk)

        unsubscribe = reverse("customer_accounts:stock_alert_unsubscribe", args=[alert.pk])
        self.assertContains(self.client.get(duplicate), unsubscribe)
        another_guest = Client(enforce_csrf_checks=True)
        self.assertContains(another_guest.get(unsubscribe), "Отписаться")
        self.assertTrue(StockAlert.objects.filter(pk=alert.pk).exists())
        self.assertEqual(another_guest.post(unsubscribe).status_code, 403)
        token = another_guest.cookies["csrftoken"].value
        self.assertRedirects(another_guest.post(unsubscribe, {"csrfmiddlewaretoken": token}), unsubscribe)
        self.assertRedirects(self.client.post(confirm, {"code": code}), page)
        self.assertFalse(StockAlert.objects.exists())

        self.advance_cooldown()
        new_page, code = self.start_email()
        self.assertRedirects(self.client.post(self.confirm_url(new_page), {"code": code}), new_page)
        self.assertNotEqual(StockAlert.objects.get().pk, alert.pk)
        self.client.post(unsubscribe)
        self.assertEqual(StockAlert.objects.count(), 1)

    def test_stock_return_before_confirmation_and_cart_result_link(self):
        customer = test_customer()
        self.client.force_login(customer)
        response = self.client.post(
            reverse("customer_accounts:add", args=[self.size_m.pk]), {"request_id": uuid4()}, follow=True,
        )
        self.assertContains(response, self.start_url)
        self.assertEqual(CartAddition.objects.get().result, "sold_out")
        page, code = self.start_email()
        self.reserve_m(0)
        response = self.client.post(self.confirm_url(page), {"code": code}, follow=True)
        self.assertContains(response, "Доступность варианта изменилась")
        self.assertFalse(StockAlert.objects.exists())
        self.assertRedirects(self.client.get(self.start_url), self.product_url(self.size_m))

    def test_guest_telegram_rejects_expired_code_and_can_start_again(self):
        response = self.client.post(self.start_url, {"channel": "telegram"}, follow=True)
        intent = response.context["intent"]
        page = reverse("customer_accounts:stock_alert_request", args=[intent.pk])
        self.assertEqual(self.telegram_update(f"alert_{intent.pk.hex}").status_code, 200)
        code = self.bot.call_args.kwargs["text"].rsplit(" ", 1)[1]
        VerificationCode.objects.filter(pk=intent.pk).update(expires_at=timezone.now())
        self.assertContains(self.client.post(self.confirm_url(page), {"code": code}), "Время запроса истекло")
        self.assertFalse(StockAlert.objects.exists())
        self.advance_cooldown()

        response = self.client.post(self.start_url, {"channel": "telegram"}, follow=True)
        intent = response.context["intent"]
        page = reverse("customer_accounts:stock_alert_request", args=[intent.pk])
        self.assertEqual(self.telegram_update(f"alert_{intent.pk.hex}").status_code, 200)
        code = self.bot.call_args.kwargs["text"].rsplit(" ", 1)[1]
        self.assertRedirects(self.client.post(self.confirm_url(page), {"code": code}), page)
        self.assertEqual(StockAlert.objects.get().recipient, "12345678")
        self.assertFalse(get_user_model().objects.exists())

    def test_telegram_and_email_survive_merge_and_count_as_one_buyer(self):
        email_user = test_customer()
        telegram_user = get_user_model().objects.create_user(username="telegram-buyer")
        CustomerIdentity.objects.create(user=telegram_user, channel=CodeChannel.TELEGRAM, recipient="12345678")
        self.client.force_login(email_user)
        page, code = self.start_email()
        self.assertRedirects(self.client.post(self.confirm_url(page), {"code": code}), page)
        self.client.force_login(telegram_user)
        response = self.client.post(self.start_url, {"channel": "telegram"}, follow=True)
        intent = response.context["intent"]
        telegram_page = reverse("customer_accounts:stock_alert_request", args=[intent.pk])
        token = f"alert_{intent.pk.hex}"
        self.assertContains(response, f"https://t.me/ShopSandboxBot?start={token}")
        self.assertEqual(self.telegram_update(token, secret="incorrect").status_code, 403)
        self.bot.assert_not_called()
        self.assertEqual(self.telegram_update(token).status_code, 200)
        self.assertEqual(self.telegram_update(token).status_code, 200)
        self.bot.assert_called_once()
        self.assertEqual(StockAlert.objects.count(), 1)
        code = self.bot.call_args.kwargs["text"].rsplit(" ", 1)[1]
        self.assertRedirects(self.client.post(self.confirm_url(telegram_page), {"code": code}), telegram_page)
        alerts = self.size_m.stock_alerts.all()
        self.assertEqual(alerts.buyer_count(), 2)

        self.advance_cooldown()
        self.client.post(reverse("customer_accounts:start_link"))
        link = AccountLink.objects.get(user=telegram_user)
        self.client.post(reverse("customer_accounts:send_link_email", args=[link.pk]), {"email": "buyer@example.test"})
        self.client.post(reverse("customer_accounts:confirm_link", args=[link.pk, "email"]), {"code": self.email_code()})
        self.assertEqual(self.telegram_update(f"link_{link.pk.hex}").status_code, 200)
        self.client.post(reverse("customer_accounts:confirm_link", args=[link.pk, "telegram"]), {
            "code": self.bot.call_args.kwargs["text"].rsplit(" ", 1)[1],
        })
        response = self.client.post(reverse("customer_accounts:finish_link", args=[link.pk]), follow=True)
        self.assertContains(response, "Кабинеты объединены")
        self.assertCountEqual(alerts.values_list("channel", flat=True), ["email", "telegram"])
        self.assertEqual(alerts.buyer_count(), 1)
        row, = demand_report()
        self.assertEqual((row["variant_id"], row["buyers"]), (self.size_m.pk, 1))
