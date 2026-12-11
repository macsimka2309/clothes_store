from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .test_order_transitions import OrderTransitionFixtures


class PublicDocumentsTests(TestCase):
    def test_guest_can_open_all_document_pages_from_storefront(self):
        homepage = self.client.get(reverse("catalog:index"))
        for name, label in (
            ("offer", "Условия покупки"),
            ("privacy", "Политика обработки персональных данных"),
            ("returns", "Возврат и претензии"),
            ("seller", "Реквизиты продавца"),
        ):
            with self.subTest(page=name):
                url = reverse(f"legal:{name}")
                self.assertContains(homepage, f'href="{url}"')
                self.assertContains(self.client.get(url), label)

        offer = self.client.get(reverse("legal:offer"))
        self.assertContains(offer, "Проект оферты")
        self.assertContains(offer, "Примерка, выкуп и отказ")
        self.assertContains(offer, "не забрали заказ в срок хранения")
        returns = self.client.get(reverse("legal:returns"))
        self.assertContains(returns, "7 дней")
        self.assertContains(returns, "3 месяца")
        self.assertContains(returns, "10 дней")
        self.assertContains(returns, "расходы продавца на доставку возвращаемого товара")

    @override_settings(STORE_SELLER_NAME="", STORE_SELLER_OGRNIP="", STORE_SELLER_ADDRESS="", STORE_SUPPORT_EMAIL="")
    def test_missing_requisites_are_shown_as_pending(self):
        seller = self.client.get(reverse("legal:seller"))
        self.assertContains(seller, "Полные реквизиты продавца будут опубликованы")
        self.assertNotContains(seller, "mailto:")

    @override_settings(
        STORE_SELLER_NAME="Тестовый продавец", STORE_SELLER_OGRNIP="000000000000000",
        STORE_SELLER_ADDRESS="Тестовый почтовый адрес", STORE_SUPPORT_EMAIL="support@example.test",
        STORE_RETURN_ADDRESS="Тестовый адрес возврата",
    )
    def test_configured_seller_fields_appear_on_public_pages(self):
        seller = self.client.get(reverse("legal:seller"))
        for expected in ("Тестовый продавец", "000000000000000", "Тестовый почтовый адрес", "mailto:support@example.test"):
            self.assertContains(seller, expected)
        returns = self.client.get(reverse("legal:returns"))
        self.assertContains(returns, "Тестовый адрес возврата")
        self.assertContains(returns, "mailto:support@example.test")


class OrderDocumentsTests(OrderTransitionFixtures, TestCase):
    @override_settings(
        STORE_SELLER_NAME="Тестовый продавец", STORE_SUPPORT_EMAIL="support@example.test",
        STORE_RETURN_ADDRESS="Тестовый адрес возврата",
    )
    def test_order_number_and_printable_return_instructions(self):
        confirmation = self.client.get(self.detail)
        self.assertContains(confirmation, f"<h1>Заказ {self.order.number}</h1>", html=True)
        self.assertContains(confirmation, "Подтверждён")
        self.assertContains(confirmation, "Тестовый адрес")

        url = reverse("admin:customer_accounts_order_return_instructions", args=[self.order.pk])
        self.assertContains(self.staff.get(self.admin_detail), f'href="{url}"')
        receipt = self.staff.get(url)
        for expected in ("@media print", self.order.number, "7 дней", "3 месяца", "Тестовый адрес возврата",
                         "mailto:support@example.test", "Распечатать инструкцию"):
            self.assertContains(receipt, expected)
        self.assertNotContains(receipt, self.order.delivery.recipient_phone)

        guest = Client()
        self.assertEqual(guest.get(url).status_code, 302)
        unrelated_staff = Client()
        unrelated_staff.force_login(get_user_model().objects.create_user(username="other-staff", is_staff=True))
        self.assertEqual(unrelated_staff.get(url).status_code, 403)

    def test_buyer_sees_return_instructions_when_order_is_with_cdek(self):
        self.assertRedirects(self.staff.post(self.start), self.admin_detail)
        handoff = reverse("admin:customer_accounts_order_handoff", args=[self.order.pk])
        self.assertContains(self.staff.get(handoff), "Распечатать инструкцию по возврату")
        self.assertRedirects(self.staff.post(handoff, {"tracking_number": ""}), self.admin_detail)
        self.assertContains(
            self.client.get(self.detail),
            f'<a class="account-link" href="{reverse("legal:returns")}">Инструкция по возврату</a>',
            html=True,
        )
        self.assertContains(Client().get(reverse("legal:returns")), "Возврат после получения")
