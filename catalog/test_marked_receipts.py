from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from .inventory import set_order_reservation
from .models import MarkedUnit, Variant
from .test_data import receipt_data
from .test_inventory import make_variant, recount_payload, stock_admin, stock_url
from .tests import MediaTestMixin, add_color, add_photos


class MarkedReceiptTests(MediaTestMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.variant = make_variant(0)
        cls.seller = stock_admin("marked_stock_admin")

    def setUp(self):
        super().setUp()
        self.client.force_login(self.seller)
        add_photos(self.variant.color)
        self.url = stock_url(self.variant, "receipt")

    def assert_blocked(self):
        self.variant.refresh_from_db()
        self.assertEqual(self.variant.available_stock, 0)
        self.assertFalse(self.variant.stock_movements.filter(kind="receipt").exists())
        self.assertFalse(MarkedUnit.objects.filter(receipt__variant=self.variant).exists())
        self.assertEqual(self.client.get(self.variant.color.product.get_absolute_url()).status_code, 404)
        with self.assertRaisesMessage(ValidationError, "Для резерва недостаточно доступного остатка."):
            set_order_reservation(variant_id=self.variant.pk, order_number="TEST-ORDER", quantity=1)

    def test_receipt_requires_complete_unique_scans_matching_upd(self):
        data = receipt_data(2)
        first_scan, _ = data["scans"].split("\n")
        first_code, _ = data["upd_codes"].split("\n")
        other_scan = receipt_data(1, start=30)["scans"]
        scenarios = (
            ({"scans": first_scan}, "Отсутствует кодов из УПД: 1"),
            ({"scans": first_scan + "\n" + first_scan}, "Код указан повторно"),
            ({"upd_codes": first_code + "\n" + first_code}, "Код указан повторно"),
            ({"scans": first_scan + "\n" + first_code}, "Код не читается или имеет неверный формат"),
            ({"scans": first_scan + "\n" + other_scan}, "Сканы расходятся с УПД"),
            ({"scans": data["scans"].replace(data["gtin"], "01234567890135")}, "GTIN не совпадает"),
            ({"quantity": 3}, "Число сверенных кодов должно совпадать"),
            ({"checks_confirmed": False}, "Обязательное поле"),
            ({"upd_reference": ""}, "Обязательное поле"),
            ({"conformity_reference": ""}, "Обязательное поле"),
        )
        for changes, error in scenarios:
            with self.subTest(changes=changes):
                self.assertContains(self.client.post(self.url, {**data, **changes}), error)
                self.assert_blocked()

    def test_two_units_are_stored_and_cannot_be_accepted_for_another_color(self):
        data = receipt_data(2)
        data["scans"] = data["scans"].replace("\x1d", "<GS>")
        self.assertEqual(self.client.post(self.url, data).status_code, 302)
        self.variant.refresh_from_db()
        self.assertEqual(self.variant.available_stock, 2)
        movement = self.variant.stock_movements.get()
        self.assertEqual(movement.conformity_reference, data["conformity_reference"])
        self.assertEqual(movement.upd_reference, data["upd_reference"])
        self.assertCountEqual(movement.marked_units.values_list("code", flat=True), data["upd_codes"].splitlines())

        other_color = add_color(self.variant.color.product, "Чёрный", "black")
        add_photos(other_color)
        other = Variant.objects.create(color=other_color, size=self.variant.size)
        response = self.client.post(stock_url(other, "receipt"), data)
        self.assertContains(response, "кодов уже приняты на склад")
        other.refresh_from_db()
        self.assertEqual(other.on_hand, 0)
        self.assertFalse(other.stock_movements.exists())
        self.assertEqual(self.client.get("/", {"color": "black", "size": "M"}).context["tiles"], [])

    def test_legacy_or_recount_quantity_alone_cannot_be_sold(self):
        self.variant.on_hand = 2
        self.variant.save(update_fields=["on_hand"])
        self.assert_blocked()
        recount = stock_url(self.variant, "recount")
        payload = recount_payload(self.client, self.variant, 5)
        self.assertEqual(self.client.post(recount, payload).status_code, 302)
        self.assert_blocked()

        color = self.variant.color
        color.published_at = timezone.now()
        color.save(update_fields=["published_at"])
        detail = self.client.get(color.product.get_absolute_url(), {"size": "M"})
        self.assertContains(detail, "Нет в наличии")
        self.assertEqual(self.client.get("/", {"size": "M"}).context["tiles"], [])
