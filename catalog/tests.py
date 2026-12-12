from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from io import BytesIO
from tempfile import TemporaryDirectory
from threading import Barrier

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from PIL import Image

from .inventory import receive_marked_stock
from .models import Color, Cut, CutSize, Photo, Product, ProductType, Variant
from .pricing import PriceScope, update_cut, update_product_price
from .test_data import receipt_data, stocked_variant


def photo_upload():
    buffer = BytesIO()
    Image.new("RGB", (36, 45), "#ededed").save(buffer, "PNG")
    return SimpleUploadedFile("test.png", buffer.getvalue(), content_type="image/png")


def add_photo(color, kind, **metadata):
    return Photo.objects.create(color=color, kind=kind, image=photo_upload(), **metadata)


def make_catalog():
    product_type = ProductType.objects.create(name="Футболка", slug="tshirt")
    cut = Cut.objects.create(
        name="Мужской крой", slug="men", line=Cut.Line.MEN, product_type=product_type,
    )
    size_m = CutSize.objects.create(cut=cut, code="M", width_cm="52.5", length_cm=70)
    size_l = CutSize.objects.create(cut=cut, code="L", width_cm=55, length_cm=74)
    return cut, size_m, size_l


def catalog_product(cut, slug, title):
    return Product.objects.create(
        cut=cut, slug=slug, title=title, description="Футболка с принтом", price=2490,
    )


def add_color(product, name, slug):
    return Color.objects.create(product=product, name=name, slug=slug)


def add_photos(color):
    return [add_photo(color, kind) for kind in (Photo.Kind.FRONT, Photo.Kind.BACK, Photo.Kind.PRINT)]


class MediaTestMixin:
    def setUp(self):
        super().setUp()
        media = TemporaryDirectory()
        self.addCleanup(media.cleanup)
        settings = override_settings(MEDIA_ROOT=media.name)
        settings.enable()
        self.addCleanup(settings.disable)


class CatalogTests(MediaTestMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.cut, cls.size_m, cls.size_l = make_catalog()

    def test_publication_requires_description_photos_and_available_stock(self):
        product = catalog_product(self.cut, "pilot", "Тестовый принт")
        black = add_color(product, "Чёрный", "black")
        white = add_color(product, "Белый", "white")
        black_front, _, _ = add_photos(black)
        white_front = add_photo(white, Photo.Kind.FRONT)
        add_photo(white, Photo.Kind.BACK)
        stocked_variant(color=white, size=self.size_m, on_hand=1)
        stocked_variant(color=black, size=self.size_m, on_hand=1, reserved=1)

        self.assertEqual(self.client.get(product.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.get(white_front.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.get(black_front.get_absolute_url()).status_code, 404)

        black_stock = black.variants.get()
        black_stock.reserved = 0
        black_stock.save(update_fields=["reserved"])
        black.refresh_from_db()
        self.assertIsNotNone(black.published_at)
        self.assertEqual(self.client.get(product.get_absolute_url()).context["color"], black)
        self.assertEqual(self.client.get("/", {"color": "white"}).context["tiles"], [])

        product.description = "  "
        product.save(update_fields=["description"])
        add_photo(white, Photo.Kind.PRINT)
        self.assertEqual(self.client.get(product.get_absolute_url()).status_code, 404)
        product.description = "Готовое описание"
        product.save(update_fields=["description"])
        gallery = self.client.get(product.get_absolute_url(), {"color": "white"})
        self.assertEqual(gallery.context["color"], white)
        self.assertEqual(len(gallery.context["photos"]), 3)
        image = self.client.get(white_front.get_absolute_url())
        self.assertEqual(image.status_code, 200)
        self.assertEqual(image["Content-Type"], "image/webp")
        self.assertTrue(b"".join(image.streaming_content).startswith(b"RIFF"))

    def test_color_and_size_filters_match_one_variant_and_preserve_the_link(self):
        wrong = catalog_product(self.cut, "wrong", "Чёрный M и белый L")
        match = catalog_product(self.cut, "match", "Белый M")
        black = add_color(wrong, "Чёрный", "black")
        wrong_white = add_color(wrong, "Белый", "white")
        right_white = add_color(match, "Белый", "white")
        for color in (black, wrong_white, right_white):
            add_photos(color)
        stocked_variant(color=black, size=self.size_m, on_hand=1)
        stocked_variant(color=wrong_white, size=self.size_l, on_hand=1)
        stocked_variant(color=right_white, size=self.size_m, on_hand=1)

        filters = {"line": "men", "type": "tshirt", "size": "M", "color": "white"}
        catalog = self.client.get("/", filters)
        tiles = catalog.context["tiles"]
        self.assertEqual([tile["product"] for tile in tiles], [match])
        self.assertEqual(tiles[0]["color"], right_white)
        product_page = self.client.get(tiles[0]["url"])
        self.assertEqual(product_page.context["color"], right_white)
        self.assertEqual(product_page.context["selected_size"], self.size_m)
        self.assertTrue(product_page.context["selected_size_available"])
        self.assertContains(catalog, "Снять фильтр «Цвет: Белый»")
        for removed_key, (_, _, remove_url) in zip(("type", "color", "size"), catalog.context["active_filters"], strict=True):
            remaining = self.client.get(remove_url).context["filters"]
            self.assertEqual(remaining, {**filters, removed_key: ""})
        self.assertEqual(self.client.get("/", {**filters, "line": "women"}).context["tiles"], [])
        self.assertEqual(self.client.get("/", {**filters, "type": "other"}).context["tiles"], [])

    def test_cover_and_gallery_remain_available_when_a_published_color_sells_out(self):
        product = catalog_product(self.cut, "sold-out", "Распроданный принт")
        color = add_color(product, "Чёрный", "black")
        front, back, detail = add_photos(color)
        on_model = add_photo(color, Photo.Kind.ON_MODEL, model_height_cm=173, worn_size="M")
        variant = stocked_variant(color=color, size=self.size_m, on_hand=1)
        self.assertEqual(self.client.get("/").context["tiles"][0]["cover"], front)

        color.refresh_from_db()
        published = color.published_at
        color.cover = back
        color.save(update_fields=["cover"])
        variant.reserved = 1
        variant.save(update_fields=["reserved"])
        color.refresh_from_db()
        self.assertEqual(color.published_at, published)
        self.assertEqual(self.client.get("/").context["tiles"][0]["cover"], back)
        self.assertEqual(self.client.get("/", {"size": "M"}).context["tiles"], [])
        page = self.client.get(product.get_absolute_url(), {"size": "M"})
        self.assertContains(page, "Нет в наличии")
        self.assertContains(page, "Рост 173 см · размер M")
        self.assertContains(page, "Таблица замеров")
        self.assertContains(page, "52,5")

        Photo.objects.filter(pk=on_model.pk).update(image=front.image.name)
        self.assertEqual(self.client.get(product.get_absolute_url()).context["photos"], [front, back, detail])

    def test_same_print_has_a_separate_card_for_each_cut(self):
        women = Cut.objects.create(
            name="Женский крой", slug="women", line=Cut.Line.WOMEN, product_type=self.cut.product_type,
        )
        women_m = CutSize.objects.create(cut=women, code="M", width_cm=45, length_cm=63)
        for cut, size in [(self.cut, self.size_m), (women, women_m)]:
            product = catalog_product(cut, "same-print", "Один принт")
            color = add_color(product, "Чёрный", "black")
            add_photos(color)
            stocked_variant(color=color, size=size, on_hand=1)
            page = self.client.get(product.get_absolute_url())
            self.assertEqual(page.context["product"], product)
            self.assertEqual(page.context["size_options"][0][0], size)

    def test_individual_price_is_shown_for_each_color_and_size_after_bulk_update(self):
        product = catalog_product(self.cut, "priced-print", "Принт с индивидуальной ценой")
        for label, slug, size in (("Белый", "white", self.size_m), ("Чёрный", "black", self.size_l)):
            color = add_color(product, label, slug)
            add_photos(color)
            stocked_variant(color=color, size=size, on_hand=1)
        update_product_price(product, Decimal("3100"))
        self.cut.base_price = Decimal("2800")
        update_cut(self.cut, changed_fields={"base_price"}, price_scope=PriceScope.COLLECTION)

        for color, size in (("white", "M"), ("black", "L")):
            filters = {"color": color, "size": size}
            self.assertContains(self.client.get("/", filters), "3\u00a0100 ₽")
            page = self.client.get(product.get_absolute_url(), filters)
            self.assertContains(page, "3\u00a0100 ₽")
            self.assertTrue(page.context["selected_size_available"])

    def test_catalog_role_can_edit_colors_and_preview_draft_photos(self):
        product = catalog_product(self.cut, "draft", "Черновик")
        color = add_color(product, "Белый", "white")
        front = add_photo(color, Photo.Kind.FRONT)
        change_page = reverse("admin:catalog_color_change", args=[color.pk])
        user_model = get_user_model()
        buyer = user_model.objects.create_user(username="catalog_buyer")
        self.client.force_login(buyer)
        self.assertEqual(self.client.get(change_page).status_code, 302)
        self.assertEqual(self.client.get(front.get_absolute_url()).status_code, 404)

        seller = user_model.objects.create_user(username="catalog_seller", is_staff=True)
        seller.groups.add(Group.objects.get(name="Администраторы магазина"))
        self.client.force_login(seller)
        self.assertEqual(self.client.get(change_page).status_code, 200)
        photo = self.client.get(front.get_absolute_url())
        self.assertEqual(photo.status_code, 200)
        self.assertIn("no-store", photo["Cache-Control"])
        self.assertTrue(b"".join(photo.streaming_content).startswith(b"RIFF"))


class ConcurrentPublicationTests(MediaTestMixin, TransactionTestCase):
    def test_receipt_and_final_photo_can_arrive_concurrently(self):
        cut, size_m, _ = make_catalog()
        product = catalog_product(cut, "concurrent", "Параллельная публикация")
        color = add_color(product, "Чёрный", "black")
        add_photo(color, Photo.Kind.FRONT)
        add_photo(color, Photo.Kind.BACK)
        variant = Variant.objects.create(color=color, size=size_m)
        seller = get_user_model().objects.create_user(username="receiving_seller")
        barrier = Barrier(2, timeout=5)

        def finish_photo():
            return add_photo(color, Photo.Kind.PRINT)

        def receive_stock():
            receive_marked_stock(variant_id=variant.pk, actor=seller, **receipt_data(1))

        def run(action):
            close_old_connections()
            try:
                barrier.wait()
                action()
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            photos = pool.submit(run, finish_photo)
            stock = pool.submit(run, receive_stock)
            photos.result(timeout=10)
            stock.result(timeout=10)

        self.assertTrue(Color.objects.public().filter(pk=color.pk).exists())
