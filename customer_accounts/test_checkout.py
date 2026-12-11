from decimal import Decimal

from django.test import Client, TestCase
from django.urls import reverse

from catalog.inventory import set_order_reservation
from catalog.pricing import update_product_price
from catalog.tests import MediaTestMixin

from .checkout import CONFIRMED_QUOTE
from .models import CartLine
from .test_cart_login import available_tshirt, test_customer


class CheckoutTests(MediaTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.user = test_customer()
        self.client.force_login(self.user)
        self.variant = available_tshirt()
        self.line = CartLine.objects.create(user=self.user, variant=self.variant, quantity=1)
        self.cart_url = reverse("customer_accounts:cart")
        self.checkout_url = reverse("customer_accounts:checkout")
        self.line_url = reverse("customer_accounts:resolve_cart_line", args=[self.line.pk])

    def open_checkout(self):
        cart = self.client.get(self.cart_url)
        return self.client.post(self.checkout_url, {"action": "review", "quote": cart.context["quote"]})

    def change_quantity(self, quantity, expected=1):
        return self.client.post(self.line_url, {
            "choice": "update", "quantity": quantity, "expected_quantity": expected,
        })

    def confirm(self, page, **kwargs):
        return self.client.post(
            self.checkout_url, {"action": "confirm", "quote": page.context["quote"]}, **kwargs,
        )

    def test_price_change_requires_explicit_confirmation_of_recomputed_amount(self):
        self.assertRedirects(self.change_quantity(2), self.cart_url)
        page = self.open_checkout()
        self.assertEqual(page.context["total"], Decimal("4980.00"))

        product = self.variant.color.product
        update_product_price(product, Decimal("2890.50"))
        revised = self.confirm(page)
        self.assertContains(revised, "Цена изменилась.", status_code=409)
        self.assertContains(revised, "Прежняя цена за шт.", status_code=409)
        self.assertContains(revised, "Подтвердить новую сумму", status_code=409)
        self.assertEqual(revised.context["items"][0]["previous_price"], Decimal("2490.00"))
        self.assertEqual(revised.context["items"][0]["price"], Decimal("2890.50"))
        self.assertEqual(revised.context["changes"]["previous_total"], Decimal("4980.00"))
        self.assertEqual(revised.context["total"], Decimal("5781.00"))
        self.assertNotIn(CONFIRMED_QUOTE, self.client.session)

        # A second price change also invalidates the previously displayed confirmation form.
        update_product_price(product, Decimal("3000.00"))
        revised_again = self.confirm(revised)
        self.assertEqual(revised_again.status_code, 409)
        self.assertEqual(revised_again.context["changes"]["previous_total"], Decimal("5781.00"))
        self.assertEqual(revised_again.context["total"], Decimal("6000.00"))
        self.assertNotIn(CONFIRMED_QUOTE, self.client.session)
        confirmed = self.confirm(revised_again, follow=True)
        self.assertContains(confirmed, "Сумма за товары подтверждена.")
        self.assertEqual(self.client.session[CONFIRMED_QUOTE]["lines"], [[self.variant.pk, 2, 300000]])
        self.variant.refresh_from_db()
        self.assertEqual(self.variant.reserved, 0)
        self.assertFalse(self.variant.stock_reservations.exists())

    def test_validates_quantity_and_rejects_stale_quantity_update(self):
        for quantity in (0, -1, "1.5"):
            with self.subTest(quantity=quantity):
                self.assertContains(self.change_quantity(quantity), "целое положительное", status_code=400)
        self.assertContains(self.change_quantity(3), "доступно 2 шт.", status_code=409)

        self.assertRedirects(self.change_quantity(2), self.cart_url)
        self.assertContains(self.change_quantity(1), "Количество уже изменилось.", status_code=409)
        self.line.refresh_from_db()
        self.assertEqual(self.line.quantity, 2)
        self.assertEqual(self.client.get(self.cart_url).context["cart_count"], 2)

    def test_current_cart_composition_must_be_confirmed_again(self):
        page = self.open_checkout()
        self.assertRedirects(self.change_quantity(2), self.cart_url)
        revised = self.confirm(page)
        self.assertContains(revised, "Состав или количество в корзине изменились.", status_code=409)
        self.assertEqual(revised.context["total"], Decimal("4980.00"))
        self.assertNotIn(CONFIRMED_QUOTE, self.client.session)
        self.assertContains(self.confirm(revised, follow=True), "Сумма за товары подтверждена.")

    def test_stock_shortage_blocks_checkout_and_can_be_corrected_in_cart(self):
        self.assertRedirects(self.change_quantity(2), self.cart_url)
        page = self.open_checkout()
        set_order_reservation(variant_id=self.variant.pk, order_number="TEST-ORDER", quantity=1)
        revised = self.confirm(page)
        self.assertContains(revised, "В наличии 1 шт.", status_code=409)
        self.assertNotContains(revised, 'value="confirm"', status_code=409)
        self.assertNotIn(CONFIRMED_QUOTE, self.client.session)
        cart = self.client.get(self.cart_url)
        self.assertContains(cart, "Оставить 1")
        self.assertNotContains(cart, "Перейти к оформлению")
        self.assertRedirects(self.client.post(self.line_url, {"choice": "keep_available"}), self.cart_url)
        self.assertContains(self.confirm(self.open_checkout(), follow=True), "Сумма за товары подтверждена.")

    def test_rejects_modified_and_other_buyers_quotes(self):
        page = self.open_checkout()
        token = page.context["quote"]
        self.assertEqual(
            self.client.post(self.checkout_url, {"action": "confirm", "quote": token + "123"}).status_code, 400,
        )
        other = Client()
        other.force_login(test_customer("another@example.test"))
        self.assertEqual(other.post(self.checkout_url, {"action": "confirm", "quote": token}).status_code, 400)
        self.assertNotIn(CONFIRMED_QUOTE, self.client.session)
        self.assertNotIn(CONFIRMED_QUOTE, other.session)
