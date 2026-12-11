from django.test import Client, TestCase
from django.urls import reverse

from .test_data import stocked_variant
from .test_inventory import stock_admin
from .tests import MediaTestMixin, add_color, add_photos, catalog_product, make_catalog


class ProductOriginTests(MediaTestMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cut, cls.size, _ = make_catalog()
        cls.product = catalog_product(cut, "origin", "Футболка для проверки карточки")
        cls.color = add_color(cls.product, "Чёрный", "black")
        cls.seller = stock_admin("origin_seller")

    def setUp(self):
        super().setUp()
        add_photos(self.color)
        stocked_variant(color=self.color, size=self.size, on_hand=1)
        self.client.force_login(self.seller)
        self.edit_url = reverse("admin:catalog_product_change", args=[self.product.pk])
        self.payload = {
            "title": self.product.title,
            "description": self.product.description,
            "manufacturer": "Тестовая швейная фабрика",
            "manufacturing_place": "Россия, Иваново",
            "individual_price": "2490",
        }

    def test_seller_records_origin_and_buyer_gets_the_direct_registry_link(self):
        edit = self.client.get(self.edit_url)
        self.assertContains(edit, "Изготовитель")
        self.assertContains(edit, "Место изготовления")
        self.assertContains(edit, "Ссылка на документ о соответствии")

        buyer = Client()
        product_url = self.product.get_absolute_url()
        old_card = buyer.get(product_url)
        self.assertNotContains(old_card, "Место изготовления")
        self.assertNotContains(old_card, "Документ о соответствии в реестре Росаккредитации")
        for path in ("rds/declaration/view/21951976/common", "rss/certificate/view/3735348/baseInfo"):
            with self.subTest(path=path):
                url = f"https://pub.fsa.gov.ru/{path}"
                response = self.client.post(self.edit_url, {**self.payload, "conformity_url": url})
                self.assertEqual(response.status_code, 302)
                self.product.refresh_from_db()
                self.assertEqual(self.product.conformity_url, url)
                self.assertEqual(self.product.price, 2490)

                published = buyer.get(product_url)
                self.assertContains(published, "<dd>Тестовая швейная фабрика</dd>", html=True)
                self.assertContains(published, "<dd>Россия, Иваново</dd>", html=True)
                self.assertContains(
                    published,
                    f'<a class="conformity-link" href="{url}">'
                    "Документ о соответствии в реестре Росаккредитации</a>",
                    html=True,
                )

    def test_seller_cannot_save_a_list_page_or_a_non_registry_link(self):
        for url in (
            "https://pub.fsa.gov.ru/rds/declaration",
            "https://example.com/rds/declaration/view/21951976/common",
            "https://pub.fsa.gov.ru.example.com/rds/declaration/view/21951976/common",
            "http://pub.fsa.gov.ru/rds/declaration/view/21951976/common",
        ):
            with self.subTest(url=url):
                response = self.client.post(self.edit_url, {**self.payload, "conformity_url": url})
                self.assertFormError(
                    response.context["adminform"].form,
                    "conformity_url",
                    "Укажите прямую HTTPS-ссылку на запись о сертификате или декларации Росаккредитации.",
                )
                self.product.refresh_from_db()
                self.assertEqual(self.product.conformity_url, "")
