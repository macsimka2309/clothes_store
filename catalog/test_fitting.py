import json
import struct

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from customer_accounts.test_cart_login import test_customer

from .inventory import set_order_reservation
from .models import FittingScene, Photo
from .test_data import stocked_variant
from .tests import MediaTestMixin, add_color, add_photo, add_photos, catalog_product, make_catalog
from .views import color_url


def glb_file(size, **extra):
    half_width = 0.28 if size == "M" else 0.34
    points = [
        (-half_width, 0.55, -0.12), (half_width, 0.55, -0.12),
        (half_width, 1.40, -0.12), (-half_width, 1.40, -0.12),
        (-half_width, 0.55, 0.12), (half_width, 0.55, 0.12),
        (half_width, 1.40, 0.12), (-half_width, 1.40, 0.12),
        (-0.10, 0.95, 0.121), (0.10, 0.95, 0.121), (0.0, 1.18, 0.121),
    ]
    indices = [4, 5, 6, 4, 6, 7, 1, 0, 3, 1, 3, 2, 0, 4, 7, 0, 7, 3,
               5, 1, 2, 5, 2, 6, 7, 6, 2, 7, 2, 3, 0, 1, 5, 0, 5, 4, 8, 9, 10]
    coordinates = b"".join(struct.pack("<3f", *point) for point in points)
    geometry = coordinates + struct.pack(f"<{len(indices)}H", *indices)
    document = {
        "asset": {"version": "2.0", "generator": "Fixture for viewer tests"},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0},
                                   {"attributes": {"POSITION": 0}, "indices": 2, "material": 1}]}],
        "materials": [
            {"pbrMetallicRoughness": {"baseColorFactor": [0.2, 0.32, 0.75, 1], "metallicFactor": 0}},
            {"pbrMetallicRoughness": {"baseColorFactor": [1, 0.46, 0.10, 1], "metallicFactor": 0}},
        ],
        "buffers": [{"byteLength": len(geometry)}],
        "bufferViews": [
            {"buffer": 0, "byteLength": len(coordinates), "target": 34962},
            {"buffer": 0, "byteOffset": len(coordinates), "byteLength": len(indices) * 2, "target": 34963},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(points), "type": "VEC3",
             "min": [-half_width, 0.55, -0.12], "max": [half_width, 1.4, 0.121]},
            {"bufferView": 1, "componentType": 5123, "count": 36, "type": "SCALAR"},
            {"bufferView": 1, "byteOffset": 72, "componentType": 5123, "count": 3, "type": "SCALAR"},
        ],
        **extra,
    }
    metadata = json.dumps(document, separators=(",", ":")).encode()
    metadata += (-len(metadata) % 4) * b" "
    geometry += (-len(geometry) % 4) * b"\0"
    file = struct.pack("<4sIII4s", b"glTF", 2, 28 + len(metadata) + len(geometry), len(metadata), b"JSON")
    file += metadata + struct.pack("<I4s", len(geometry), b"BIN\0") + geometry
    return SimpleUploadedFile(f"{size}.glb", file, content_type="model/gltf-binary")


def fitting_catalog():
    cut, size_m, size_l = make_catalog()
    product = catalog_product(cut, "test-fitting", "Тестовая 3D-сцена")
    color = add_color(product, "Белый", "white")
    add_photos(color)
    available = stocked_variant(color=color, size=size_m, on_hand=1)
    sold_out = stocked_variant(color=color, size=size_l, on_hand=1)
    set_order_reservation(variant_id=sold_out.pk, order_number="TEST-HOLD", quantity=1)
    figure = add_photo(color, Photo.Kind.ON_MODEL, model_height_cm=177, worn_size="M")
    scene = FittingScene(
        color=color, figure_photo=figure, chest_cm=94, model_m=glb_file("M"), model_l=glb_file("L"),
    )
    scene.full_clean()
    scene.save()
    return scene, available


class FittingTests(MediaTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.scene, self.available = fitting_catalog()
        self.color = self.scene.color
        self.product = self.color.product

    def asset_url(self, size):
        return reverse("catalog:fitting_model", args=[self.scene.pk, size])

    def publish(self):
        self.scene.ready = True
        self.scene.full_clean()
        self.scene.save()

    def test_only_ready_scene_loads_and_sold_out_size_remains_visible(self):
        size_l = color_url(self.product, self.color, "L")
        self.assertNotContains(self.client.get(size_l), "Открыть 3D-примерку")
        self.assertEqual(self.client.get(self.asset_url("L")).status_code, 404)
        self.publish()
        details = self.client.get(size_l)
        self.assertContains(details, 'data-initial-size="L"')
        self.assertContains(details, "Сообщить о поступлении")
        self.assertNotContains(details, "Добавить в корзину")
        for size in ("M", "L"):
            response = self.client.get(self.asset_url(size))
            self.assertEqual(response["Content-Type"], "model/gltf-binary")
            self.assertTrue(b"".join(response.streaming_content).startswith(b"glTF"))
            self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(self.client.get(self.asset_url("S")).status_code, 404)
        self.scene.figure_photo.delete()
        self.assertEqual(self.client.get(self.asset_url("L")).status_code, 404)

    def test_missing_glb_does_not_block_cart(self):
        self.publish()
        self.scene.model_m.storage.delete(self.scene.model_m.name)
        self.assertEqual(self.client.get(self.asset_url("M")).status_code, 404)
        self.client.force_login(test_customer())
        url = color_url(self.product, self.color, "M")
        response = self.client.get(url)
        self.assertContains(response, "Таблица замеров")
        self.assertContains(response, "Добавить в корзину")
        added = self.client.post(
            reverse("customer_accounts:add", args=[self.available.pk]),
            {"request_id": response.context["addition_id"]}, follow=True,
        )
        self.assertContains(added, "Добавлено в корзину")

    def test_staff_can_publish_only_complete_local_scene(self):
        staff = get_user_model().objects.create_user(username="seller", is_staff=True)
        staff.groups.add(Group.objects.get(name="Администраторы магазина"))
        self.client.force_login(staff)
        url = reverse("admin:catalog_fittingscene_change", args=[self.scene.pk])
        data = {"figure_photo": self.scene.figure_photo_id, "chest_cm": 94, "ready": "on", "_save": "1"}
        bad = glb_file("M", images=[{"uri": "https://example.test/texture.png"}])
        response = self.client.post(url, {**data, "model_m": bad})
        self.assertContains(response, "встроенными текстурами")
        self.assertFalse(FittingScene.objects.public().exists())
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertTrue(FittingScene.objects.public().exists())
        response = self.client.post(url, {**data, "model_m": glb_file("M")})
        self.assertContains(response, "Снимите отметку готовности")
        self.assertTrue(FittingScene.objects.public().exists())
