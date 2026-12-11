from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.urls import reverse

from .models import Color, Photo, Product
from .test_data import receipt_data
from .tests import MediaTestMixin, make_catalog, photo_upload


class SellerWorkflowTests(MediaTestMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.cut, cls.size_m, _ = make_catalog()
        cls.cut.base_price = 2490
        cls.cut.save(update_fields=["base_price"])
        cls.seller = get_user_model().objects.create_user(username="seller", is_staff=True)
        cls.seller.groups.add(Group.objects.get(name="Администраторы магазина"))

    def test_seller_creates_print_and_receives_first_batch(self):
        self.client.force_login(self.seller)
        buyer = Client()
        catalog_url = reverse("catalog:index")
        title = "Тестовый принт «Город»"
        color_name = "Чёрный"
        filters = {"color": "black", "size": "M"}

        add_product = reverse("admin:catalog_product_add")
        self.assertContains(self.client.get(add_product), "Код принта")
        response = self.client.post(add_product, {
            "cut": self.cut.pk,
            "slug": "city-test",
            "title": title,
            "description": "Тестовая футболка с коротким рукавом",
            "individual_price": "",
            "_save": "Сохранить",
        })
        self.assertEqual(response.status_code, 302)
        product = Product.objects.get(slug="city-test")
        self.assertEqual(product.price, self.cut.base_price)
        self.assertNotContains(buyer.get(catalog_url), title)
        self.assertEqual(buyer.get(product.get_absolute_url()).status_code, 404)

        add_color = reverse("admin:catalog_color_add")
        photo_kinds = (Photo.Kind.FRONT, Photo.Kind.BACK, Photo.Kind.PRINT)
        form = {
            "product": product.pk,
            "name": color_name,
            "slug": "black",
            "photos-TOTAL_FORMS": len(photo_kinds),
            "photos-INITIAL_FORMS": 0,
            "variants-TOTAL_FORMS": 1,
            "variants-INITIAL_FORMS": 0,
            "variants-0-size": self.size_m.pk,
            "_save": "Сохранить",
        }
        for index, kind in enumerate(photo_kinds):
            form[f"photos-{index}-kind"] = kind
            form[f"photos-{index}-image"] = photo_upload()

        self.assertContains(self.client.get(add_color), "Код цвета")
        response = self.client.post(add_color, form)
        self.assertEqual(response.status_code, 302)
        color = Color.objects.get(product=product, slug="black")
        variant = color.variants.get(size=self.size_m)
        self.assertEqual(variant.on_hand, 0)
        self.assertIsNone(color.published_at)
        self.assertNotContains(buyer.get(catalog_url), title)
        self.assertEqual(buyer.get(product.get_absolute_url(), filters).status_code, 404)

        variant_url = reverse("admin:catalog_variant_change", args=[variant.pk])
        variants_url = reverse("admin:catalog_variant_changelist")
        self.assertContains(self.client.get(variants_url, {"q": title}), variant_url)
        receipt_url = reverse("admin:catalog_variant_stock", args=[variant.pk, "receipt"])
        self.assertContains(self.client.get(variant_url), f'href="{receipt_url}">Принять товар')
        receipt = self.client.get(receipt_url)
        self.assertContains(receipt, "Принято, шт.")
        response = self.client.post(receipt_url, {
            **receipt_data(5),
            "request_id": receipt.context["form"]["request_id"].value(),
        })
        self.assertRedirects(response, variant_url)
        variant.refresh_from_db()
        color.refresh_from_db()
        self.assertEqual(variant.on_hand, 5)
        self.assertEqual(variant.available_stock, 5)
        self.assertEqual(variant.stock_movements.get().actor, self.seller)
        self.assertEqual(variant.stock_movements.get().marked_units.count(), 5)
        self.assertIsNotNone(color.published_at)

        listing = buyer.get(catalog_url, filters)
        product_url = f"{product.get_absolute_url()}?color=black&size=M"
        self.assertContains(listing, title)
        self.assertEqual(len(listing.context["tiles"]), 1)
        tile = listing.context["tiles"][0]
        self.assertEqual(tile["color"], color)
        self.assertEqual(tile["url"], product_url)
        self.assertEqual(tile["cover"].kind, Photo.Kind.FRONT)

        detail = buyer.get(product_url)
        self.assertContains(detail, color_name)
        self.assertEqual(detail.context["color"], color)
        self.assertEqual(detail.context["selected_size"], self.size_m)
        self.assertTrue(detail.context["selected_size_available"])
        self.assertEqual([photo.kind for photo in detail.context["photos"]], list(photo_kinds))
        cover = buyer.get(tile["cover"].get_absolute_url())
        self.addCleanup(cover.close)
        self.assertEqual(cover.status_code, 200)
