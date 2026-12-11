from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from .models import Cut, Product, ProductType


class PricingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        product_type = ProductType.objects.create(name="Футболка", slug="shirt")
        cls.cut = Cut.objects.create(
            name="Мужской крой", slug="men", line=Cut.Line.MEN,
            product_type=product_type, base_price="2490.00",
        )
        cls.other_cut = Cut.objects.create(
            name="Женский крой", slug="women", line=Cut.Line.WOMEN,
            product_type=product_type, base_price="2350.00",
        )
        cls.seller = get_user_model().objects.create_user(username="pricing_admin", is_staff=True)
        cls.seller.groups.add(Group.objects.get(name="Администраторы магазина"))

    def setUp(self):
        self.client.force_login(self.seller)

    def create_product(self, slug, individual_price=""):
        page = self.client.post(reverse("admin:catalog_product_add"), {
            "cut": self.cut.pk,
            "slug": slug,
            "title": slug,
            "description": "Описание карточки",
            "individual_price": individual_price,
        })
        self.assertEqual(page.status_code, 302)
        return Product.objects.get(cut=self.cut, slug=slug)

    def post_cut_price(self, price, scope):
        return self.client.post(reverse("admin:catalog_cut_change", args=[self.cut.pk]), {
            "name": self.cut.name,
            "line": self.cut.line,
            "product_type": self.cut.product_type_id,
            "base_price": price,
            "price_scope": scope,
            "sizes-TOTAL_FORMS": "0",
            "sizes-INITIAL_FORMS": "0",
        })

    def assert_price(self, product, amount, *, individual=False):
        product.refresh_from_db()
        self.assertEqual(product.price, Decimal(amount))
        self.assertEqual(product.has_individual_price, individual)

    def test_new_only_preserves_price_and_the_next_card_inherits_the_new_price(self):
        existing = self.create_product("existing")

        self.assertEqual(self.post_cut_price("2700", "new").status_code, 302)
        self.assert_price(existing, "2490")
        self.assert_price(self.create_product("new"), "2700")

    def test_collection_applies_even_when_base_is_unchanged_and_preserves_exceptions(self):
        old_base = self.create_product("old-base")
        same_price_override = self.create_product("custom", "2490")
        other_cut_card = Product.objects.create(
            cut=self.other_cut, slug="other", title="Другой крой", description="Описание",
        )
        self.assertEqual(self.post_cut_price("2800.50", "new").status_code, 302)
        new_base = self.create_product("new-base")

        self.assertEqual(self.post_cut_price("2800.50", "collection").status_code, 302)
        self.assert_price(old_base, "2800.50")
        self.assert_price(new_base, "2800.50")
        self.assert_price(same_price_override, "2490", individual=True)
        self.assert_price(other_cut_card, "2350")

    def test_empty_override_returns_to_current_base_and_metadata_edits_keep_an_old_base(self):
        inherited = self.create_product("inherited")
        custom = self.create_product("custom", "3050")
        self.assertEqual(self.post_cut_price("2800", "new").status_code, 302)

        for product in (inherited, custom):
            change_url = reverse("admin:catalog_product_change", args=[product.pk])
            self.assertEqual(self.client.post(change_url, {
                "title": "Новое название",
                "description": product.description,
                "individual_price": "",
            }).status_code, 302)

        self.assert_price(inherited, "2490")
        self.assert_price(custom, "2800")
        self.assertEqual(self.post_cut_price("2950", "collection").status_code, 302)
        self.assert_price(custom, "2950")

    def test_invalid_prices_change_neither_the_base_nor_existing_cards(self):
        existing = self.create_product("existing")

        response = self.post_cut_price("0", "collection")
        self.assertEqual(response.status_code, 200)
        self.assertIn("base_price", response.context["adminform"].form.errors)
        self.cut.refresh_from_db()
        self.assertEqual(self.cut.base_price, Decimal("2490"))
        self.assert_price(existing, "2490")
