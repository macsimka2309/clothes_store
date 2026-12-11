from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import Mock, patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core import mail
from django.db import close_old_connections, connection
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from catalog.inventory import set_order_reservation
from catalog.test_data import stocked_variant
from catalog.tests import MediaTestMixin, add_color, add_photos, catalog_product, make_catalog

from .cart import complete_addition
from .delivery import CodeDelivery
from .flow import CartLoginConfig
from .models import AdditionResult, CartAddition, CartLine, CodeChannel, CustomerIdentity
from .verification import CodePolicy


def available_tshirt():
    cut, size, _ = make_catalog()
    product = catalog_product(cut, "city", "Тестовый город")
    color = add_color(product, "Белый", "white")
    add_photos(color)
    return stocked_variant(color=color, size=size, on_hand=2)


def test_customer(recipient="buyer@example.test"):
    user = get_user_model().objects.create_user(username=f"test-customer-{uuid4().hex}")
    CustomerIdentity.objects.create(user=user, channel=CodeChannel.EMAIL, recipient=recipient)
    return user


class CartLoginTests(MediaTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.variant = available_tshirt()
        self.telegram = Mock(return_value=True)
        self.config = CartLoginConfig(
            CodeDelivery(mail.get_connection(), "store@example.test", self.telegram),
            CodePolicy(timedelta(minutes=5), 3),
            timedelta(seconds=30),
            telegram_bot="ShopSandboxBot",
            telegram_webhook_secret="test-webhook-secret",
        )
        mock_config = patch("customer_accounts.views.login_config", return_value=self.config)
        mock_config.start()
        self.addCleanup(mock_config.stop)

    def begin(self, client=None):
        client = client or self.client
        url = self.variant.color.product.get_absolute_url()
        page = client.get(url, {"color": "white", "size": "M"})
        self.assertContains(page, "Добавить в корзину")
        request_id = page.context["addition_id"]
        add_url = reverse("customer_accounts:add", args=[self.variant.pk])
        response = client.post(add_url, {"request_id": request_id})
        addition = self.url("addition", request_id)
        self.assertRedirects(response, addition)
        return request_id

    @staticmethod
    def url(action, request_id):
        return reverse(f"customer_accounts:{action}", args=[request_id])

    def send_email(self, request_id, email="buyer@example.test"):
        response = self.client.post(self.url("send_email", request_id), {"email": email})
        self.assertRedirects(response, self.url("addition", request_id))
        return mail.outbox[-1].body.rsplit(" ", 1)[1]

    def assert_single_cart_item(self, request_id):
        addition = CartAddition.objects.get(pk=request_id)
        self.assertEqual(addition.result, AdditionResult.ADDED)
        self.assertEqual(CartLine.objects.get(user=addition.user, variant=self.variant).quantity, 1)
        page = self.client.get(reverse("customer_accounts:cart"))
        self.assertContains(page, self.variant.color.product.title)
        self.assertContains(page, "1 шт.")
        self.assertEqual(page.context["cart_count"], 1)
        return addition

    def test_returning_buyer_continues_once_even_when_replaying_both_posts(self):
        user = test_customer()
        request_id = self.begin()
        code = self.send_email(request_id)
        self.assertFalse(CartLine.objects.exists())
        confirm_url = self.url("confirm", request_id)
        addition_url = self.url("addition", request_id)
        self.assertRedirects(self.client.post(confirm_url, {"code": code}), addition_url)
        self.assertRedirects(self.client.post(confirm_url, {"code": code}), addition_url)
        add_url = reverse("customer_accounts:add", args=[self.variant.pk])
        self.assertRedirects(self.client.post(add_url, {"request_id": request_id}), addition_url)
        for _ in range(2):
            page = self.client.get(addition_url)
            self.assertContains(page, "Добавлено в корзину")
            self.assertEqual(page.context["cart_count"], 1)
        self.assertEqual(self.assert_single_cart_item(request_id).user, user)

    def test_new_email_waits_for_explicit_registration(self):
        request_id = self.begin()
        register_url = self.url("register", request_id)
        self.assertContains(self.client.post(register_url), "Сначала подтвердите")
        code = self.send_email(request_id)
        confirm = self.client.post(self.url("confirm", request_id), {"code": code}, follow=True)
        self.assertContains(confirm, "Создайте кабинет")
        self.assertFalse(CustomerIdentity.objects.exists())
        self.assertFalse(CartLine.objects.exists())

        self.assertRedirects(self.client.post(register_url), self.url("addition", request_id))
        self.assertRedirects(self.client.post(register_url), self.url("addition", request_id))
        addition = self.assert_single_cart_item(request_id)
        identity = CustomerIdentity.objects.get(user=addition.user)
        self.assertEqual(identity.recipient, "buyer@example.test")
        self.assertFalse(addition.user.has_usable_password())
        self.assertFalse(addition.user.is_staff)
        self.assertEqual(addition.recipient, "")

    def test_registration_offers_alert_when_variant_sells_out(self):
        request_id = self.begin()
        code = self.send_email(request_id)
        self.client.post(self.url("confirm", request_id), {"code": code})
        set_order_reservation(variant_id=self.variant.pk, order_number="TEST-ORDER", quantity=2)

        result = self.client.post(self.url("register", request_id), follow=True)
        self.assertContains(result, "Этот вариант закончился")
        self.assertContains(result, "Хотите узнать о поступлении?")
        self.assertContains(result, "Белый · M")
        self.assertEqual(result.context["cart_count"], 0)
        self.assertFalse(CartLine.objects.exists())
        self.assertEqual(CartAddition.objects.get(pk=request_id).result, AdditionResult.SOLD_OUT)

    def test_telegram_starts_from_private_bot_chat_and_completes_registration(self):
        request_id = self.begin()
        page = self.client.get(self.url("addition", request_id))
        self.assertContains(page, f"https://t.me/ShopSandboxBot?start={request_id.hex}")
        callback = reverse("customer_accounts:telegram_start")
        payload = {"message": {
            "text": f"/start {request_id.hex}",
            "chat": {"type": "private", "id": 12345678},
            "from": {"id": 12345678},
        }}
        self.assertEqual(self.client.post(callback, payload, content_type="application/json").status_code, 403)
        self.telegram.assert_not_called()
        for _ in range(2):
            response = self.client.post(
                callback, payload, content_type="application/json",
                headers={"X-Telegram-Bot-Api-Secret-Token": self.config.telegram_webhook_secret},
            )
            self.assertEqual(response.status_code, 200)
        self.telegram.assert_called_once()
        self.assertEqual(self.telegram.call_args.kwargs["chat_id"], 12345678)
        code = self.telegram.call_args.kwargs["text"].rsplit(" ", 1)[1]
        self.assertContains(self.client.get(self.url("addition", request_id)), "в Telegram")
        confirm = self.client.post(self.url("confirm", request_id), {"code": code}, follow=True)
        self.assertContains(confirm, "Создайте кабинет")
        self.client.post(self.url("register", request_id))
        addition = self.assert_single_cart_item(request_id)
        self.assertEqual(addition.user.customer_identities.get().channel, CodeChannel.TELEGRAM)

    def test_another_browser_cannot_continue_or_verify_the_original_addition(self):
        request_id = self.begin()
        code = self.send_email(request_id)
        other = Client()
        self.assertEqual(other.get(self.url("addition", request_id)).status_code, 404)
        self.assertEqual(other.post(self.url("confirm", request_id), {"code": code}).status_code, 404)
        self.assertFalse(CustomerIdentity.objects.exists())
        self.assertFalse(CartLine.objects.exists())

    def test_repeated_delivery_request_and_new_action_are_rate_limited(self):
        request_id = self.begin()
        self.send_email(request_id)
        self.send_email(request_id)
        new_browser_action = self.begin()
        response = self.client.post(self.url("send_email", new_browser_action), {"email": "other@example.test"})
        self.assertContains(response, "Подождите немного")
        # A separate browser cannot bypass the recipient cooldown.
        other = Client()
        other_browser_action = self.begin(other)
        response = other.post(self.url("send_email", other_browser_action), {"email": "buyer@example.test"})
        self.assertContains(response, "Подождите немного")
        self.assertEqual(len(mail.outbox), 1)

    def test_logged_in_buyer_can_add_a_second_unit_with_a_new_request(self):
        self.client.force_login(test_customer())
        first = self.begin()
        self.assert_single_cart_item(first)
        second = self.begin()
        self.assertNotEqual(first, second)
        third = self.begin()
        self.assertContains(self.client.get(self.url("addition", third)), "Весь доступный остаток уже в корзине")
        self.assertEqual(CartLine.objects.get(variant=self.variant).quantity, 2)
        self.assertEqual(self.client.get(reverse("customer_accounts:cart")).context["cart_count"], 2)
        self.assertEqual(len(mail.outbox), 0)

    def test_add_requires_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        add_url = reverse("customer_accounts:add", args=[self.variant.pk])
        self.assertEqual(client.post(add_url, {"request_id": uuid4()}).status_code, 403)
        self.assertFalse(CartAddition.objects.exists())

    def test_existing_actions_can_be_resumed_after_login_in_another_tab(self):
        first = self.begin()
        second = self.begin()
        code = self.send_email(second)
        self.client.post(self.url("confirm", second), {"code": code})
        self.client.post(self.url("register", second))

        page = self.client.get(self.url("addition", first))
        self.assertContains(page, "Добавить в мою корзину")
        self.assertEqual(page.context["cart_count"], 1)
        self.client.post(reverse("customer_accounts:add", args=[self.variant.pk]), {"request_id": first})
        self.assertEqual(self.client.get(self.url("addition", first)).context["cart_count"], 2)

    def test_real_transport_is_disabled_without_configuration(self):
        with patch("customer_accounts.views.login_config", return_value=None):
            request_id = self.begin()
            page = self.client.get(self.url("addition", request_id))
            self.assertContains(page, "Отправка кодов временно недоступна")
            self.assertNotContains(page, "Получить код в Telegram")
            self.assertContains(
                self.client.post(self.url("send_email", request_id), {"email": "buyer@example.test"}),
                "Вход временно недоступен",
            )
        self.assertEqual(len(mail.outbox), 0)
        self.telegram.assert_not_called()


class ConcurrentCartTests(MediaTestMixin, TransactionTestCase):
    def test_double_addition_of_the_same_action_is_serialized(self):
        variant = available_tshirt()
        user = test_customer()
        action = CartAddition.objects.create(
            id=uuid4(), browser_id=uuid4(), variant=variant,
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        barrier = Barrier(2, timeout=5)

        def finish():
            close_old_connections()
            try:
                barrier.wait()
                return complete_addition(action, user).result
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            requests = [pool.submit(finish) for _ in range(2)]
            self.assertEqual([request.result(timeout=6) for request in requests], [AdditionResult.ADDED] * 2)
        self.assertEqual(CartLine.objects.get(user=user, variant=variant).quantity, 1)
