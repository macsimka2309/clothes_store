from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.db import close_old_connections, connection
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from catalog.inventory import set_order_reservation
from catalog.pricing import update_product_price
from catalog.test_data import stocked_variant
from catalog.tests import MediaTestMixin, add_color, add_photos, catalog_product, make_catalog

from .models import AccountLink, CartLine, CodeChannel, DeliveryCity, DeliveryZone, Order, OrderLine, PickupPoint
from .orders import place_order
from .test_cart_login import test_customer


def order_fixtures():
    cut, size_m, size_l = make_catalog()
    product = catalog_product(cut, "orders-city", "Тестовый город")
    color = add_color(product, "Белый", "white")
    add_photos(color)
    first = stocked_variant(color=color, size=size_m, on_hand=1)
    second = stocked_variant(color=color, size=size_l, on_hand=1)
    zone = DeliveryZone.objects.create(name="Тестовая зона", price=350)
    city = DeliveryCity.objects.create(cdek_code=10001, name="Тестовый город", zone=zone)
    point = PickupPoint.objects.create(code="TEST-A", city=city, address="Тестовый адрес", is_eligible=True)
    return first, second, point


def confirm_delivery(test, client, point):
    checkout_url = reverse("customer_accounts:checkout")
    delivery_url = reverse("customer_accounts:delivery")
    cart = client.get(reverse("customer_accounts:cart"))
    checkout = client.post(checkout_url, {"action": "review", "quote": cart.context["quote"]})
    test.assertRedirects(
        client.post(checkout_url, {"action": "confirm", "quote": checkout.context["quote"]}), checkout_url,
    )
    fields = {
        "pickup": point.code, "recipient_name": "Иван Тестов", "recipient_phone": "+79000000001",
    }
    preview = client.post(delivery_url, {**fields, "action": "review"})
    confirmed = client.post(delivery_url, {**fields, "action": "confirm", "quote": preview.context["quote"]}, follow=True)
    test.assertContains(confirmed, "Подтвердить заказ")
    return confirmed.context["delivery"]


class OrdersTests(MediaTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.first, self.second, self.point = order_fixtures()
        self.user = test_customer()
        self.client.force_login(self.user)
        CartLine.objects.create(user=self.user, variant=self.first, quantity=1)

    def test_confirmed_order_and_reserve_persist_once_with_frozen_prices_and_details(self):
        delivery = confirm_delivery(self, self.client, self.point)
        DeliveryZone.objects.filter(pk=self.point.city.zone_id).update(price=550)
        post_url = reverse("customer_accounts:create_order", args=[delivery.pk])
        first = self.client.post(post_url)
        repeat = self.client.post(post_url)
        self.assertEqual(first["Location"], repeat["Location"])
        order = Order.objects.get()
        line = order.lines.get()
        self.assertEqual((line.quantity, line.unit_price), (1, Decimal("2490.00")))
        self.assertEqual(order.delivery.delivery_price, Decimal("350.00"))
        self.first.refresh_from_db()
        self.assertEqual((self.first.on_hand, self.first.reserved), (1, 1))
        self.assertEqual(self.first.stock_reservations.get().order_number, order.number)
        self.assertFalse(CartLine.objects.filter(user=self.user).exists())

        product = self.first.color.product
        update_product_price(product, Decimal("3000.00"))
        detail = self.client.get(first["Location"])
        self.assertContains(detail, order.number)
        self.assertContains(detail, "Тестовый адрес")
        self.assertEqual(detail.context["order"].delivery.total, Decimal("2840.00"))
        self.assertEqual(detail.context["order"].lines.get().unit_price, Decimal("2490.00"))
        self.assertContains(self.client.get(reverse("customer_accounts:order_history")), order.number)
        self.assertRedirects(
            self.client.get(reverse("customer_accounts:delivery_confirmed", args=[delivery.pk])), first["Location"],
        )

        other = Client()
        other.force_login(test_customer("other@example.test"))
        self.assertEqual(other.post(post_url).status_code, 404)
        self.assertEqual(other.get(first["Location"]).status_code, 404)

    def test_merged_cabinet_reads_order_of_original_owner(self):
        delivery = confirm_delivery(self, self.client, self.point)
        response = self.client.post(reverse("customer_accounts:create_order", args=[delivery.pk]))
        destination = test_customer("merged@example.test")
        AccountLink.objects.create(
            pk=uuid4(), browser_id=uuid4(), user=destination, source=self.user,
            primary_channel=CodeChannel.EMAIL, expires_at=timezone.now(), completed_at=timezone.now(),
        )
        self.client.force_login(destination)
        self.assertContains(self.client.get(response["Location"]), Order.objects.get().number)
        self.assertContains(self.client.get(reverse("customer_accounts:order_history")), Order.objects.get().number)

    def test_price_change_requires_fresh_checkout_before_creating_order(self):
        delivery = confirm_delivery(self, self.client, self.point)
        update_product_price(self.first.color.product, Decimal("3000.00"))
        page = self.client.post(reverse("customer_accounts:create_order", args=[delivery.pk]))
        self.assertContains(page, "подтвердите новую сумму", status_code=409)
        self.assertFalse(Order.objects.exists())
        self.assertFalse(self.first.stock_reservations.exists())
        self.assertTrue(CartLine.objects.filter(user=self.user, variant=self.first).exists())

    def test_shortage_in_second_line_rolls_back_order_and_first_reservation(self):
        CartLine.objects.create(user=self.user, variant=self.second, quantity=1)
        delivery = confirm_delivery(self, self.client, self.point)
        set_order_reservation(variant_id=self.second.pk, order_number="EXISTING", quantity=1)
        written = []

        def observe_reservation(**kwargs):
            set_order_reservation(**kwargs)
            written.append(kwargs["variant_id"])
            self.assertTrue(Order.objects.filter(delivery=delivery).exists())
            self.assertTrue(self.first.stock_reservations.filter(order_number=kwargs["order_number"]).exists())

        with patch("customer_accounts.orders.set_order_reservation", side_effect=observe_reservation):
            response = self.client.post(reverse("customer_accounts:create_order", args=[delivery.pk]))
        self.assertContains(response, "размер L", status_code=409)
        self.assertEqual(written, [self.first.pk])
        self.assertFalse(Order.objects.exists())
        self.assertFalse(OrderLine.objects.exists())
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        self.assertEqual((self.first.reserved, self.second.reserved), (0, 1))
        self.assertFalse(self.first.stock_reservations.exists())
        self.assertEqual(self.second.stock_reservations.get().order_number, "EXISTING")
        self.assertEqual(CartLine.objects.filter(user=self.user).count(), 2)


class ConcurrentOrderTests(MediaTestMixin, TransactionTestCase):
    def test_two_buyers_compete_for_the_last_item(self):
        variant, _, point = order_fixtures()
        requests = []
        for address in ("one@example.test", "two@example.test"):
            user = test_customer(address)
            client = Client()
            client.force_login(user)
            CartLine.objects.create(user=user, variant=variant, quantity=1)
            delivery = confirm_delivery(self, client, point)
            requests.append((client, reverse("customer_accounts:create_order", args=[delivery.pk])))

        start = Barrier(2, timeout=10)

        def synchronized_place(*args, **kwargs):
            start.wait()
            return place_order(*args, **kwargs)

        def send(client, url):
            close_old_connections()
            try:
                return client.post(url)
            finally:
                connection.close()

        with patch("customer_accounts.order_views.place_order", side_effect=synchronized_place):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = [pool.submit(send, client, url) for client, url in requests]
                responses = [result.result(timeout=12) for result in results]

        self.assertCountEqual([item.status_code for item in responses], [302, 409])
        rejected = next(item for item in responses if item.status_code == 409)
        self.assertContains(rejected, "Доступно 0 шт.", status_code=409)
        variant.refresh_from_db()
        self.assertEqual((variant.on_hand, variant.reserved), (1, 1))
        order = Order.objects.get()
        self.assertEqual(variant.stock_reservations.get().order_number, order.number)
        self.assertEqual(OrderLine.objects.get(order=order).variant, variant)
        self.assertEqual(CartLine.objects.filter(variant=variant).count(), 1)
