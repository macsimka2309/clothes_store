from datetime import timedelta
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import Client, TestCase
from django.urls import reverse

from catalog.tests import MediaTestMixin

from .delivery import CodeDelivery
from .flow import CartLoginConfig
from .linking import history_account_ids
from .models import AccountLink, CartLine, CodeChannel, CodeSendCooldown, CustomerIdentity
from .test_cart_login import available_tshirt, test_customer
from .verification import CodePolicy


class AccountLinkTests(MediaTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.variant = available_tshirt()
        self.email_user = test_customer()
        self.telegram_user = get_user_model().objects.create_user(username="telegram-buyer")
        self.telegram_identity = CustomerIdentity.objects.create(
            user=self.telegram_user, channel=CodeChannel.TELEGRAM, recipient="12345678",
        )
        self.bot = Mock(return_value=True)
        self.config = CartLoginConfig(
            CodeDelivery(mail.get_connection(), "store@example.test", self.bot),
            CodePolicy(timedelta(minutes=5), 3),
            timedelta(seconds=30),
            telegram_bot="ShopSandboxBot", telegram_webhook_secret="test-webhook-secret",
        )
        for path in ("customer_accounts.link_views.login_config", "customer_accounts.views.login_config"):
            override = patch(path, return_value=self.config)
            override.start()
            self.addCleanup(override.stop)

    def start(self, user):
        self.client.force_login(user)
        response = self.client.post(reverse("customer_accounts:start_link"))
        self.link = AccountLink.objects.get(user=user)
        self.assertRedirects(response, self.url("link"))

    def url(self, name, *args):
        return reverse(f"customer_accounts:{name}", args=[self.link.pk, *args])

    def confirm_email(self):
        response = self.client.post(self.url("send_link_email"), {"email": "buyer@example.test"})
        self.assertRedirects(response, self.url("link"))
        code = mail.outbox[-1].body.rsplit(" ", 1)[1]
        self.assertRedirects(self.client.post(self.url("confirm_link", "email"), {"code": code}), self.url("link"))

    def confirm_telegram(self, chat_id=12345678):
        callback = reverse("customer_accounts:telegram_start")
        payload = {"message": {
            "text": f"/start link_{self.link.pk.hex}",
            "chat": {"type": "private", "id": chat_id}, "from": {"id": chat_id},
        }}
        for _ in range(2):
            response = self.client.post(
                callback, payload, content_type="application/json",
                headers={"X-Telegram-Bot-Api-Secret-Token": self.config.telegram_webhook_secret},
            )
            self.assertEqual(response.status_code, 200)
        self.bot.assert_called_once()
        code = self.bot.call_args.kwargs["text"].rsplit(" ", 1)[1]
        self.assertRedirects(
            self.client.post(self.url("confirm_link", "telegram"), {"code": code}), self.url("link"),
        )

    def test_merge_requires_both_codes_and_preserves_ownership_and_cart(self):
        destination = self.telegram_user
        source = self.email_user
        original_history = {
            destination.pk: {"number": "T-1", "status": "Доставлен", "pickup": "СДЭК 1", "recipient": "Тест Т."},
            source.pk: {"number": "E-1", "status": "Собирается", "pickup": "СДЭК 2", "recipient": "Тест Е."},
        }
        target_line = CartLine.objects.create(user=destination, variant=self.variant, quantity=1)
        source_line = CartLine.objects.create(user=source, variant=self.variant, quantity=2)
        old_session = Client()
        old_session.force_login(source)
        self.start(destination)
        self.confirm_email()
        denied = self.client.post(self.url("finish_link"))
        self.assertContains(denied, "Подтвердите все необходимые каналы")
        self.assertEqual(history_account_ids(destination), [destination.pk])
        self.assertTrue(CartLine.objects.filter(pk=source_line.pk, quantity=2).exists())
        self.confirm_telegram()
        for _ in range(2):
            response = self.client.post(self.url("finish_link"), follow=True)
            self.assertContains(response, "Кабинеты объединены")
        self.assertCountEqual(
            [original_history[owner] for owner in history_account_ids(destination)],
            original_history.values(),
        )
        self.assertEqual(CustomerIdentity.objects.get(channel=CodeChannel.EMAIL).user, destination)
        self.assertEqual(CustomerIdentity.objects.get(channel=CodeChannel.TELEGRAM).user, destination)
        self.assertFalse(CartLine.objects.filter(user=source).exists())
        self.assertEqual(old_session.get(reverse("customer_accounts:cart")).context["cart_count"], 0)

        cart = self.client.get(reverse("customer_accounts:cart"))
        self.assertEqual(cart.context["cart_count"], 3)
        self.assertTrue(cart.context["has_shortage"])
        self.assertContains(cart, "Оставить 2")
        resolve = reverse("customer_accounts:resolve_cart_line", args=[target_line.pk])
        self.assertEqual(old_session.post(resolve, {"choice": "remove"}).status_code, 403)
        self.assertRedirects(self.client.post(resolve, {"choice": "keep_available"}), reverse("customer_accounts:cart"))
        cart = self.client.get(reverse("customer_accounts:cart"))
        self.assertEqual(cart.context["cart_count"], 2)
        self.assertFalse(cart.context["has_shortage"])
        for channel in CodeChannel.values:
            with self.subTest(channel=channel):
                CodeSendCooldown.objects.all().delete()
                visitor = Client()
                product = self.variant.color.product
                page = visitor.get(product.get_absolute_url(), {"color": "white", "size": "M"})
                request_id = page.context["addition_id"]
                visitor.post(reverse("customer_accounts:add", args=[self.variant.pk]), {"request_id": request_id})
                if channel == CodeChannel.EMAIL:
                    visitor.post(
                        reverse("customer_accounts:send_email", args=[request_id]), {"email": "buyer@example.test"},
                    )
                    code = mail.outbox[-1].body.rsplit(" ", 1)[1]
                else:
                    visitor.post(
                        reverse("customer_accounts:telegram_start"),
                        {"message": {
                            "text": f"/start {request_id.hex}",
                            "chat": {"type": "private", "id": 12345678}, "from": {"id": 12345678},
                        }},
                        content_type="application/json",
                        headers={"X-Telegram-Bot-Api-Secret-Token": self.config.telegram_webhook_secret},
                    )
                    code = self.bot.call_args.kwargs["text"].rsplit(" ", 1)[1]
                visitor.post(reverse("customer_accounts:confirm", args=[request_id]), {"code": code})
                shared_cart = visitor.get(reverse("customer_accounts:cart"))
                self.assertEqual(shared_cart.wsgi_request.user, destination)
                self.assertEqual(shared_cart.context["cart_count"], 2)

    def test_unowned_channel_can_be_linked_without_creating_another_account(self):
        self.start(self.email_user)
        self.confirm_telegram(chat_id=87654321)
        response = self.client.post(self.url("finish_link"), follow=True)
        self.assertContains(response, "Второй способ входа привязан.")
        self.assertEqual(self.email_user.customer_identities.count(), 2)
        self.assertEqual(history_account_ids(self.email_user), [self.email_user.pk])

    def test_second_account_change_invalidates_confirmation(self):
        self.start(self.email_user)
        self.confirm_telegram()
        self.confirm_email()
        self.telegram_identity.recipient = "87654321"
        self.telegram_identity.save(update_fields=["recipient"])
        blocked = self.client.post(self.url("finish_link"))
        self.assertContains(blocked, "Владелец канала изменился")
        self.link.refresh_from_db()
        self.assertIsNone(self.link.completed_at)
        self.assertEqual(self.email_user.customer_identities.count(), 1)
