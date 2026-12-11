from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db import close_old_connections, connection, transaction
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from .inventory import set_order_reservation
from .models import Color, StockMovement, Variant
from .test_data import receipt_data, stocked_variant
from .tests import MediaTestMixin, add_color, add_photos, catalog_product, make_catalog


def make_variant(on_hand):
    cut, size, _ = make_catalog()
    product = catalog_product(cut, "stock-print", "Принт для складской проверки")
    color = add_color(product, "Белый", "white")
    return stocked_variant(color=color, size=size, on_hand=on_hand)


def stock_admin(username):
    user = get_user_model().objects.create_user(username=username, is_staff=True)
    user.groups.add(Group.objects.get(name="Администраторы магазина"))
    return user


def stock_url(variant, kind):
    return reverse("admin:catalog_variant_stock", args=[variant.pk, kind])


def recount_payload(client, variant, quantity):
    page = client.get(stock_url(variant, "recount"))
    form = page.context["form"]
    return {
        "request_id": form["request_id"].value(),
        "expected_revision": form["expected_revision"].value(),
        "quantity": quantity,
    }


class InventoryTests(MediaTestMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.variant = make_variant(3)
        cls.admin_user = stock_admin("stock_admin")

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin_user)

    def test_receipt_adds_to_physical_stock_and_keeps_existing_reserve(self):
        set_order_reservation(variant_id=self.variant.pk, order_number="заказ-1", quantity=1)
        url = stock_url(self.variant, "receipt")
        payload = receipt_data(5)
        self.assertEqual(self.client.post(url, payload).status_code, 302)
        self.assertEqual(self.client.post(url, payload).status_code, 302)

        self.variant.refresh_from_db()
        self.assertEqual((self.variant.on_hand, self.variant.reserved, self.variant.available_stock), (8, 1, 7))
        self.assertEqual(self.variant.stock_movements.filter(actor__isnull=False).count(), 1)
        movement = self.variant.stock_movements.get(actor=self.admin_user)
        self.assertEqual((movement.before, movement.after, movement.actor), (3, 8, self.admin_user))
        invalid_retry = self.client.post(url, {**receipt_data(6), "request_id": payload["request_id"]})
        self.assertContains(invalid_retry, "Этот запрос уже использован для другой операции.")
        self.variant.refresh_from_db()
        self.assertEqual(self.variant.on_hand, 8)

    def test_recount_records_shortage_and_shows_all_active_order_numbers(self):
        payload = recount_payload(self.client, self.variant, 2)
        set_order_reservation(variant_id=self.variant.pk, order_number="заказ-1", quantity=2)
        set_order_reservation(variant_id=self.variant.pk, order_number="заказ-2", quantity=1)
        url = stock_url(self.variant, "recount")
        response = self.client.post(url, payload, follow=True)
        self.assertEqual(response.redirect_chain[-1][1], 302)
        self.assertContains(response, "Недостача: 1 шт.")
        self.assertContains(response, "заказ-1")
        self.assertContains(response, "заказ-2")

        self.assertEqual(self.client.post(url, payload).status_code, 302)
        self.variant.refresh_from_db()
        self.assertEqual(
            (self.variant.on_hand, self.variant.reserved, self.variant.available_stock, self.variant.shortage),
            (2, 3, 0, 1),
        )
        self.assertEqual(self.variant.stock_reservations.count(), 2)
        self.assertEqual(self.variant.stock_movements.filter(actor__isnull=False).count(), 1)
        with self.assertRaises(ValidationError):
            set_order_reservation(variant_id=self.variant.pk, order_number="заказ-3", quantity=1)

    def test_receipt_publishes_completed_color(self):
        color = add_color(self.variant.color.product, "Чёрный", "black")
        add_photos(color)
        variant = Variant.objects.create(color=color, size=self.variant.size)
        self.assertFalse(Color.objects.public().filter(pk=color.pk).exists())
        self.assertEqual(self.client.post(
            stock_url(variant, "receipt"), receipt_data(2),
        ).status_code, 302)
        self.assertTrue(Color.objects.public().filter(pk=color.pk).exists())

    def test_buyer_and_staff_without_stock_permission_cannot_write_stock(self):
        for username, staff, expected_status in (("buy", False, 302), ("unpriv", True, 403)):
            user = get_user_model().objects.create_user(username=username, is_staff=staff)
            self.client.force_login(user)
            response = self.client.post(
                stock_url(self.variant, "receipt"), receipt_data(4),
            )
            self.assertEqual(response.status_code, expected_status)
        self.variant.refresh_from_db()
        self.assertEqual(self.variant.on_hand, 3)
        self.assertFalse(self.variant.stock_movements.filter(actor__isnull=False).exists())


class InventoryConcurrencyTests(TransactionTestCase):
    def setUp(self):
        group, created = Group.objects.get_or_create(name="Администраторы магазина")
        if created:
            group.permissions.add(Permission.objects.get(
                content_type__app_label="catalog", codename="change_variant",
            ))
        self.variant = make_variant(3)
        self.first = stock_admin("first_admin")
        self.second = stock_admin("second_admin")
        set_order_reservation(variant_id=self.variant.pk, order_number="заказ-1", quantity=1)

    def request_as(self, user, action):
        close_old_connections()
        try:
            client = Client()
            client.force_login(user)
            return action(client)
        finally:
            connection.close()

    def test_two_concurrent_receipts_both_apply(self):
        barrier = Barrier(2, timeout=5)

        def receipt(client, quantity, start):
            barrier.wait()
            return client.post(
                stock_url(self.variant, "receipt"), receipt_data(quantity, start),
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.request_as, self.first, lambda client: receipt(client, 5, 1))
            second = pool.submit(self.request_as, self.second, lambda client: receipt(client, 2, 6))
            self.assertEqual(first.result(timeout=10), 302)
            self.assertEqual(second.result(timeout=10), 302)

        self.variant.refresh_from_db()
        self.assertEqual((self.variant.on_hand, self.variant.reserved, self.variant.available_stock), (10, 1, 9))
        self.assertCountEqual(
            self.variant.stock_movements.filter(actor__isnull=False).values_list("actor_id", flat=True),
            [self.first.pk, self.second.pk],
        )

    def test_two_variants_cannot_receive_same_code_concurrently(self):
        other = Variant.objects.create(
            color=add_color(self.variant.color.product, "Чёрный", "black"), size=self.variant.size,
        )
        barrier = Barrier(2, timeout=5)

        def receipt(client, variant):
            barrier.wait()
            return client.post(stock_url(variant, "receipt"), receipt_data(1))

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.request_as, self.first, lambda client: receipt(client, self.variant))
            second = pool.submit(self.request_as, self.second, lambda client: receipt(client, other))
            responses = [first.result(timeout=10), second.result(timeout=10)]

        self.assertCountEqual([response.status_code for response in responses], [200, 302])
        rejected = next(response for response in responses if response.status_code == 200)
        self.assertContains(rejected, "кодов уже приняты на склад")
        self.variant.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(self.variant.on_hand + other.on_hand, 4)

    def test_receipt_cannot_be_overwritten_by_a_recount_opened_earlier(self):
        self.client.force_login(self.second)
        stale = recount_payload(self.client, self.variant, 2)
        receipt_written = Event()
        recount_started = Event()

        def receipt(client):
            with transaction.atomic():
                response = client.post(
                    stock_url(self.variant, "receipt"), receipt_data(5),
                )
                self.assertEqual(response.status_code, 302)
                receipt_written.set()
                self.assertTrue(recount_started.wait(timeout=5))

        def recount(client):
            self.assertTrue(receipt_written.wait(timeout=5))

            def observe_lock(execute, sql, params, many, context):
                if "catalog_variant" in sql and "FOR NO KEY UPDATE" in sql:
                    recount_started.set()
                return execute(sql, params, many, context)

            with connection.execute_wrapper(observe_lock):
                return client.post(stock_url(self.variant, "recount"), stale)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.request_as, self.first, receipt)
            second = pool.submit(self.request_as, self.second, recount)
            first.result(timeout=10)
            response = second.result(timeout=10)

        self.assertContains(response, "Остаток изменился после открытия формы.")
        self.variant.refresh_from_db()
        self.assertEqual((self.variant.on_hand, self.variant.reserved, self.variant.available_stock), (8, 1, 7))
        self.assertEqual(self.variant.stock_movements.filter(actor__isnull=False).count(), 1)
