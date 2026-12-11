from decimal import Decimal
from urllib.parse import urlparse

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from catalog.tests import MediaTestMixin

from .models import CartLine, CodeChannel, CustomerIdentity, DeliveryCity, DeliveryConfirmation, DeliveryZone, PickupPoint
from .test_cart_login import available_tshirt, test_customer


class DeliveryTests(MediaTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.user = test_customer()
        self.client.force_login(self.user)
        self.variant = available_tshirt()
        CartLine.objects.create(user=self.user, variant=self.variant, quantity=1)
        self.first_zone = DeliveryZone.objects.create(name="Тестовая зона А", price=350)
        self.second_zone = DeliveryZone.objects.create(name="Тестовая зона Б", price=550)
        first_city = DeliveryCity.objects.create(cdek_code=10001, name="Тестовый город А", zone=self.first_zone)
        second_city = DeliveryCity.objects.create(cdek_code=10002, name="Тестовый город Б", zone=self.second_zone)
        unknown_city = DeliveryCity.objects.create(cdek_code=10003, name="Город без ставки")
        self.first = self.point("TEST-A", first_city)
        self.second = self.point("TEST-B", second_city)
        self.unknown = self.point("TEST-C", unknown_city)
        self.checkout_url = reverse("customer_accounts:checkout")
        self.delivery_url = reverse("customer_accounts:delivery")
        self.fields = {"pickup": self.first.code, "recipient_name": "Иван Тестов", "recipient_phone": "8 (900) 000-00-01"}

    @staticmethod
    def point(code, city, eligible=True):
        return PickupPoint.objects.create(code=code, city=city, address=f"Тестовый адрес {code}", is_eligible=eligible)

    def start_delivery(self):
        cart = self.client.get(reverse("customer_accounts:cart"))
        checkout = self.client.post(self.checkout_url, {"action": "review", "quote": cart.context["quote"]})
        response = self.client.post(
            self.checkout_url, {"action": "confirm", "quote": checkout.context["quote"]}, follow=True,
        )
        self.assertContains(response, "Выбрать пункт выдачи и получателя")
        return self.client.get(self.delivery_url)

    def review(self, **overrides):
        return self.client.post(self.delivery_url, {**self.fields, **overrides, "action": "review"})

    def confirm(self, page, **overrides):
        return self.client.post(self.delivery_url, {
            **self.fields, **overrides, "action": "confirm", "quote": page.context["quote"],
        }, follow=True)

    def test_self_order_and_single_channel_with_frozen_amount(self):
        self.assertRedirects(self.client.get(self.delivery_url), self.checkout_url)
        page = self.start_delivery()
        self.assertContains(page, "Телефон получателя")
        self.assertContains(page, "подтверждённый канал — Email")
        self.assertContains(self.review(recipient_phone=""), "Обязательное поле.", status_code=400)
        reviewed = self.review()
        self.assertEqual(reviewed.context["summary"]["total"], Decimal("2840.00"))
        response = self.confirm(reviewed, tracking_channel=CodeChannel.TELEGRAM)
        self.assertContains(response, "Доставка подтверждена")
        saved = DeliveryConfirmation.objects.get()
        self.assertEqual(saved.tracking_channel, CodeChannel.EMAIL)
        self.assertFalse(saved.is_gift)
        self.assertEqual(saved.recipient_phone, "+79000000001")
        self.assertEqual(saved.pickup_code, self.first.code)
        self.assertEqual(saved.delivery_price, Decimal("350.00"))

        DeliveryZone.objects.filter(pk=self.first_zone.pk).update(price=950)
        PickupPoint.objects.filter(pk=self.first.pk).update(address="Новый адрес")
        replay = self.confirm(reviewed)
        self.assertContains(replay, "Тестовый адрес TEST-A")
        self.assertEqual(replay.context["delivery"].delivery_price, Decimal("350.00"))
        self.assertEqual(replay.context["delivery"].total, Decimal("2840.00"))
        self.assertEqual(DeliveryConfirmation.objects.count(), 1)
        another = Client()
        another.force_login(test_customer("someone@example.test"))
        self.assertEqual(another.get(urlparse(response.redirect_chain[-1][0]).path).status_code, 404)

    def test_gift_uses_buyers_chosen_tracking_channel(self):
        CustomerIdentity.objects.create(user=self.user, channel=CodeChannel.TELEGRAM, recipient="12345678")
        self.start_delivery()
        values = {
            "recipient_name": "Мария Тестова", "recipient_phone": "+7 901 000 00 04",
            "is_gift": "on", "tracking_channel": CodeChannel.TELEGRAM,
        }
        self.assertContains(self.review(**{**values, "tracking_channel": ""}), "Обязательное поле.", status_code=400)
        response = self.confirm(self.review(**values), **values)
        self.assertContains(response, "Заказ в подарок")
        saved = DeliveryConfirmation.objects.get()
        self.assertEqual(saved.user, self.user)
        self.assertEqual(saved.recipient_name, "Мария Тестова")
        self.assertEqual(saved.recipient_phone, "+79010000004")
        self.assertEqual(saved.tracking_channel, CodeChannel.TELEGRAM)
        self.assertCountEqual(
            self.user.customer_identities.values_list("recipient", flat=True),
            ["buyer@example.test", "12345678"],
        )

    def test_telegram_only_buyer_still_has_to_enter_recipient_phone(self):
        self.user.customer_identities.update(channel=CodeChannel.TELEGRAM, recipient="12345678")
        page = self.start_delivery()
        self.assertContains(page, "подтверждённый канал — Telegram")
        self.assertContains(self.review(recipient_phone="12345678"), "Введите телефон", status_code=400)
        self.assertContains(self.confirm(self.review()), "Доставка подтверждена")
        self.assertEqual(DeliveryConfirmation.objects.get().tracking_channel, CodeChannel.TELEGRAM)

    def test_changing_zone_requires_review_and_unknown_rate_blocks_confirmation(self):
        self.start_delivery()
        original = self.review()
        self.assertEqual(original.context["summary"]["price"], Decimal("350.00"))
        new_price = self.confirm(original, pickup=self.second.code)
        self.assertContains(new_price, "Проверьте новый расчёт", status_code=409)
        self.assertEqual(new_price.context["previous_price"], Decimal("350.00"))
        self.assertEqual(new_price.context["summary"]["price"], Decimal("550.00"))
        self.assertFalse(DeliveryConfirmation.objects.exists())
        unknown = self.confirm(new_price, pickup=self.unknown.code)
        self.assertContains(unknown, "нужно уточнить стоимость", status_code=409)
        self.assertNotContains(unknown, "Подтвердить доставку", status_code=409)
        self.assertFalse(DeliveryConfirmation.objects.exists())
        self.assertContains(self.confirm(new_price, pickup=self.second.code), "Доставка подтверждена")
        self.assertEqual(DeliveryConfirmation.objects.get().zone_name, self.second_zone.name)

    def test_rate_change_after_preview_needs_new_confirmation(self):
        self.start_delivery()
        reviewed = self.review()
        DeliveryZone.objects.filter(pk=self.first_zone.pk).update(price=475)
        updated = self.confirm(reviewed)
        self.assertContains(updated, "Прежняя доставка", status_code=409)
        self.assertEqual(updated.context["previous_price"], Decimal("350.00"))
        self.assertEqual(updated.context["summary"]["price"], Decimal("475.00"))
        self.assertFalse(DeliveryConfirmation.objects.exists())
        self.assertContains(self.confirm(updated), "Доставка подтверждена")
        self.assertEqual(DeliveryConfirmation.objects.get().delivery_price, Decimal("475.00"))

    def test_rejects_unconfirmed_foreign_pvz_and_tampered_quote(self):
        forbidden = self.point("TEST-X", self.first.city, eligible=False)
        foreign_city = DeliveryCity.objects.create(
            cdek_code=20000, name="Зарубежный город", country_code="KZ", zone=self.first_zone,
        )
        foreign = self.point("TEST-KZ", foreign_city)
        self.start_delivery()
        for code in (forbidden.code, foreign.code, "UNKNOWN"):
            self.assertEqual(self.review(pickup=code).status_code, 400)
        quote = self.review().context["quote"]
        self.assertEqual(self.client.post(
            self.delivery_url, {**self.fields, "action": "confirm", "quote": quote + "x"},
        ).status_code, 400)
        self.assertFalse(DeliveryConfirmation.objects.exists())

    @override_settings(
        CDEK_MAP_KEY="public-test-map-key", CDEK_WIDGET_SERVICE_URL="https://widget.example.test/service",
        CDEK_SENDER_CITY_CODE=10001,
    )
    def test_optional_map_is_isolated_from_recipient_fields(self):
        self.assertContains(self.start_delivery(), 'sandbox="allow-scripts"')
        map_page = Client().get(reverse("customer_accounts:delivery_map"))
        self.assertContains(map_page, "@cdek-it/widget@4.1.0")
        self.assertContains(map_page, "widget.example.test")
        self.assertNotContains(map_page, "recipient_phone")
        self.assertEqual(map_page.headers["X-Frame-Options"], "SAMEORIGIN")

    def test_shop_admin_has_delivery_configuration_access(self):
        staff = get_user_model().objects.create_user(username="delivery-admin", is_staff=True)
        staff.groups.add(Group.objects.get(name="Администраторы магазина"))
        self.client.force_login(staff)
        for name in ("deliveryzone", "deliverycity", "pickuppoint"):
            page = self.client.get(reverse(f"admin:customer_accounts_{name}_changelist"))
            self.assertContains(page, reverse(f"admin:customer_accounts_{name}_add"))
