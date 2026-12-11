from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db import close_old_connections, connection, transaction
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from catalog.inventory import set_order_reservation
from catalog.tests import MediaTestMixin

from .models import CartLine, Order, OrderCancellationRequest
from .orders import cancel_order, start_assembly
from .test_cart_login import test_customer
from .test_orders import confirm_delivery, order_fixtures


class OrderTransitionFixtures(MediaTestMixin):
    def setUp(self):
        super().setUp()
        self.first, self.second, point = order_fixtures()
        self.buyer = test_customer()
        self.client.force_login(self.buyer)
        CartLine.objects.create(user=self.buyer, variant=self.first, quantity=1)
        CartLine.objects.create(user=self.buyer, variant=self.second, quantity=1)
        delivery = confirm_delivery(self, self.client, point)
        created = self.client.post(reverse("customer_accounts:create_order", args=[delivery.pk]))
        self.order = Order.objects.get(delivery=delivery)
        self.detail = reverse("customer_accounts:order_detail", args=[self.order.pk])
        self.assertRedirects(created, self.detail)
        self.cancel = reverse("customer_accounts:cancel_order", args=[self.order.pk])
        self.support = reverse("customer_accounts:ask_order_support", args=[self.order.pk])
        self.start = reverse("admin:customer_accounts_order_start_assembly", args=[self.order.pk])
        self.admin_detail = reverse("admin:customer_accounts_order_change", args=[self.order.pk])
        staff = get_user_model().objects.create_user(username="assembly-staff", is_staff=True)
        group, created_group = Group.objects.get_or_create(name="Администраторы магазина")
        if created_group:
            group.permissions.add(*Permission.objects.filter(
                content_type__app_label="customer_accounts",
                codename__in=["view_order", "view_orderline", "start_order_assembly"],
            ))
        staff.groups.add(group)
        self.staff = Client()
        self.staff.force_login(staff)

    def assert_stock(self, first, second):
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        self.assertEqual((self.first.on_hand, self.second.on_hand), (1, 1))
        self.assertEqual((self.first.reserved, self.second.reserved), (first, second))


class OrderTransitionTests(OrderTransitionFixtures, TestCase):
    def test_self_cancellation_releases_all_lines_once_and_preserves_another_order(self):
        self.assertContains(self.client.get(self.detail), "Отменить заказ")
        with patch("customer_accounts.orders.set_order_reservation", wraps=set_order_reservation) as release:
            self.assertRedirects(self.client.post(self.cancel), self.detail)
            self.assert_stock(0, 0)
            set_order_reservation(variant_id=self.first.pk, order_number="OTHER", quantity=1)
            self.assertRedirects(self.client.post(self.cancel), self.detail)
            self.assertEqual(release.call_count, 2)
        self.assert_stock(1, 0)
        self.assertEqual(self.first.stock_reservations.get().order_number, "OTHER")
        self.assertFalse(self.second.stock_reservations.exists())
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.CANCELLED)
        cancelled = self.client.get(self.detail)
        self.assertContains(cancelled, "Отменён")
        self.assertNotContains(cancelled, "Товары зарезервированы")
        response = self.staff.post(self.start, follow=True)
        self.assertContains(response, "Заказ уже отменён. Начать сборку нельзя.")
        self.assert_stock(1, 0)

    def test_assembly_exposes_support_and_support_request_stays_unique(self):
        self.assertContains(self.staff.get(self.admin_detail), "Начать сборку")
        self.assertEqual(self.staff.get(self.start).status_code, 405)
        self.assertEqual(self.client.post(self.support).status_code, 409)
        self.assertFalse(OrderCancellationRequest.objects.exists())

        self.assertRedirects(self.staff.post(self.start), self.admin_detail)
        self.assertRedirects(self.staff.post(self.start), self.admin_detail)
        page = self.client.get(self.detail)
        self.assertContains(page, "Обратиться в поддержку")
        self.assertNotContains(page, "Отменить заказ")
        self.assertContains(self.client.post(self.cancel), "Сборка уже началась", status_code=409)
        for _ in range(2):
            self.assertContains(self.client.post(self.support, follow=True), "Обращение об отмене передано продавцу")
        self.assertEqual(OrderCancellationRequest.objects.filter(order=self.order).count(), 1)
        self.assertContains(self.staff.get(self.admin_detail), "Обращение об отмене")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.ASSEMBLING)
        self.assert_stock(1, 1)

    def test_customer_and_unprivileged_staff_cannot_trigger_other_transitions(self):
        other = Client()
        other.force_login(test_customer("other-buyer@example.test"))
        self.assertEqual(other.post(self.cancel).status_code, 404)
        self.assertEqual(other.post(self.support).status_code, 404)
        self.assertEqual(self.client.get(self.cancel).status_code, 405)
        staff = Client()
        staff.force_login(get_user_model().objects.create_user(username="limited-staff", is_staff=True))
        self.assertEqual(staff.post(self.start).status_code, 403)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.CONFIRMED)
        self.assert_stock(1, 1)


class ConcurrentOrderTransitionTests(OrderTransitionFixtures, TransactionTestCase):
    def race(self, *, winning_action, winner, loser):
        winner_wrote = Event()
        loser_attempted_lock = Event()

        def hold_transaction(*args):
            with transaction.atomic():
                result = winning_action(*args)
                winner_wrote.set()
                if not loser_attempted_lock.wait(timeout=8):
                    raise AssertionError("Второй запрос не дошёл до блокировки заказа.")
                return result

        def send(client, url, *, observe_lock=False):
            close_old_connections()
            try:
                def inspect(execute, sql, params, many, context):
                    if '"customer_accounts_order"' in sql and "FOR NO KEY UPDATE" in sql:
                        loser_attempted_lock.set()
                    return execute(sql, params, many, context)

                if observe_lock:
                    with connection.execute_wrapper(inspect):
                        return client.post(url)
                return client.post(url)
            finally:
                connection.close()

        target = (
            "customer_accounts.order_views.cancel_order" if winning_action is cancel_order
            else "customer_accounts.admin.start_assembly"
        )
        with patch(target, side_effect=hold_transaction):
            with ThreadPoolExecutor(max_workers=2) as pool:
                winning = pool.submit(send, *winner)
                self.assertTrue(winner_wrote.wait(timeout=8))
                losing = pool.submit(send, *loser, observe_lock=True)
                return winning.result(timeout=10), losing.result(timeout=10)

    def test_cancel_wins_and_assembly_cannot_restore_reservation(self):
        won, lost = self.race(
            winning_action=cancel_order, winner=(self.client, self.cancel), loser=(self.staff, self.start),
        )
        self.assertEqual((won.status_code, lost.status_code), (302, 302))
        self.assertContains(self.staff.get(lost["Location"]), "Заказ уже отменён")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.CANCELLED)
        self.assert_stock(0, 0)
        self.assertFalse(self.first.stock_reservations.exists())
        self.assertFalse(self.second.stock_reservations.exists())

    def test_assembly_wins_and_cancellation_does_not_release_reservation(self):
        won, lost = self.race(
            winning_action=start_assembly, winner=(self.staff, self.start), loser=(self.client, self.cancel),
        )
        self.assertEqual(won.status_code, 302)
        self.assertContains(lost, "Сборка уже началась", status_code=409)
        self.assertContains(lost, "Обратиться в поддержку", status_code=409)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.ASSEMBLING)
        self.assert_stock(1, 1)
