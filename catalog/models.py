from decimal import Decimal
from io import BytesIO
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models, router, transaction
from django.db.models import Count, Exists, F, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce
from django.urls import reverse
from PIL import Image, ImageOps

from .fitting import fitting_upload_path, validate_fitting_glb


class ProductType(models.Model):
    slug = models.SlugField(unique=True, verbose_name="Код")
    name = models.CharField(max_length=80, verbose_name="Название")

    class Meta:
        ordering = ["name"]
        verbose_name = "тип изделия"
        verbose_name_plural = "Типы изделий"

    def __str__(self):
        return self.name


class Cut(models.Model):
    class Line(models.TextChoices):
        MEN = "men", "Мужское"
        WOMEN = "women", "Женское"

    slug = models.SlugField(unique=True, verbose_name="Код")
    name = models.CharField(max_length=80, verbose_name="Название")
    line = models.CharField(max_length=5, choices=Line.choices, verbose_name="Линейка")
    product_type = models.ForeignKey(ProductType, on_delete=models.PROTECT, verbose_name="Тип")
    base_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
        verbose_name="Базовая цена, ₽",
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(base_price__isnull=True) | Q(base_price__gt=0),
                name="catalog_positive_cut_price",
            ),
        ]
        verbose_name = "крой"
        verbose_name_plural = "Крои"

    def __str__(self):
        return self.name


class CutSize(models.Model):
    class Size(models.TextChoices):
        XS = "XS", "XS"
        S = "S", "S"
        M = "M", "M"
        L = "L", "L"
        XL = "XL", "XL"

    cut = models.ForeignKey(Cut, on_delete=models.CASCADE, related_name="sizes")
    code = models.CharField(max_length=2, choices=Size.choices, verbose_name="Размер")
    width_cm = models.DecimalField(max_digits=5, decimal_places=1, verbose_name="Ширина, см")
    length_cm = models.DecimalField(max_digits=5, decimal_places=1, verbose_name="Длина, см")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["cut", "code"], name="catalog_one_size_per_cut"),
            models.CheckConstraint(
                condition=Q(width_cm__gt=0, length_cm__gt=0),
                name="catalog_positive_measurements",
            ),
        ]
        verbose_name = "размер"
        verbose_name_plural = "Размеры и замеры"

    def __str__(self):
        return self.code


class Product(models.Model):
    cut = models.ForeignKey(Cut, on_delete=models.PROTECT, verbose_name="Крой")
    slug = models.SlugField(verbose_name="Код принта")
    title = models.CharField(max_length=120, verbose_name="Название")
    description = models.TextField(verbose_name="Описание")
    manufacturer = models.CharField(max_length=255, blank=True, verbose_name="Изготовитель")
    manufacturing_place = models.CharField(max_length=255, blank=True, verbose_name="Место изготовления")
    conformity_url = models.URLField(
        blank=True,
        verbose_name="Ссылка на документ о соответствии",
        help_text="Скопируйте HTTPS-адрес открытой записи о сертификате или декларации Росаккредитации.",
        validators=[
            RegexValidator(
                regex=r"\Ahttps://pub\.fsa\.gov\.ru/(?:rds/declaration|rss/certificate)/view/"
                r"[1-9][0-9]*(?:/[A-Za-z][A-Za-z0-9_-]*)?/?\Z",
                message="Укажите прямую HTTPS-ссылку на запись о сертификате или декларации Росаккредитации.",
                code="invalid_registry_link",
            ),
        ],
    )
    price = models.DecimalField(
        max_digits=10, decimal_places=2, editable=False, verbose_name="Действующая цена, ₽",
    )
    has_individual_price = models.BooleanField(
        default=False, editable=False, verbose_name="Индивидуальная цена",
    )

    class Meta:
        ordering = ["title", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["cut", "slug"], name="catalog_one_print_per_cut"),
            models.CheckConstraint(condition=Q(price__gt=0), name="catalog_positive_price"),
        ]
        verbose_name = "карточка"
        verbose_name_plural = "Карточки"

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self._state.adding:
            return super().save(*args, **kwargs)
        if self.price is not None:
            self.has_individual_price = True
            return super().save(*args, **kwargs)

        using = kwargs.get("using") or router.db_for_write(Product, instance=self)
        with transaction.atomic(using=using):
            cut = Cut.objects.using(using).select_for_update(no_key=True).get(pk=self.cut_id)
            if cut.base_price is None:
                raise ValidationError("Для выбранного кроя сначала задайте базовую цену.")
            self.price = cut.base_price
            self.has_individual_price = False
            return super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("catalog:product", kwargs={"cut": self.cut.slug, "slug": self.slug})


class ColorQuerySet(models.QuerySet):
    def ready(self):
        photos = Photo.objects.filter(color_id=OuterRef("pk")).exclude(image="")
        return self.filter(
            Exists(photos.filter(kind=Photo.Kind.FRONT)),
            Exists(photos.filter(kind=Photo.Kind.BACK)),
            Exists(photos.filter(kind=Photo.Kind.PRINT)),
            Exists(CutSize.objects.filter(cut_id=OuterRef("product__cut_id"))),
            product__title__regex=r"\S",
            product__description__regex=r"\S",
        )

    def public(self):
        return self.ready().filter(published_at__isnull=False)


class Color(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="colors")
    slug = models.SlugField(verbose_name="Код цвета")
    name = models.CharField(max_length=60, verbose_name="Цвет")
    cover = models.ForeignKey(
        "Photo", blank=True, null=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="Обложка",
    )
    published_at = models.DateTimeField(blank=True, null=True, editable=False)

    objects = ColorQuerySet.as_manager()

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(fields=["product", "slug"], name="catalog_one_color_per_product"),
        ]
        verbose_name = "расцветка"
        verbose_name_plural = "Расцветки"

    def __str__(self):
        return f"{self.product.title} · {self.name}"

    def clean(self):
        if self.cover_id and self.cover.color_id != self.pk:
            raise ValidationError({"cover": "Выберите фотографию этой расцветки."})


class VariantQuerySet(models.QuerySet):
    def with_marked_count(self):
        counts = (
            MarkedUnit.objects.filter(receipt__variant_id=OuterRef("pk"))
            .order_by().values("receipt__variant_id").annotate(total=Count("pk")).values("total")
        )
        dispatched = (
            StockMovement.objects.filter(variant_id=OuterRef("pk"), kind=StockMovement.Kind.SHIPMENT)
            .order_by().values("variant_id").annotate(total=Sum("quantity")).values("total")
        )
        restored = (
            StockMovement.objects.filter(variant_id=OuterRef("pk"), kind=StockMovement.Kind.RETURN)
            .order_by().values("variant_id").annotate(total=Sum("quantity")).values("total")
        )
        return self.annotate(
            accepted_unit_count=Coalesce(Subquery(counts), 0, output_field=models.BigIntegerField())
            - Coalesce(Subquery(dispatched), 0, output_field=models.BigIntegerField())
            + Coalesce(Subquery(restored), 0, output_field=models.BigIntegerField()),
        )

    def sellable(self):
        return self.with_marked_count().filter(on_hand__gt=F("reserved"), accepted_unit_count__gt=F("reserved"))


class Variant(models.Model):
    color = models.ForeignKey(Color, on_delete=models.CASCADE, related_name="variants")
    size = models.ForeignKey(CutSize, on_delete=models.PROTECT, verbose_name="Размер")
    on_hand = models.PositiveIntegerField(default=0, verbose_name="Физический остаток")
    reserved = models.PositiveIntegerField(default=0, verbose_name="В резерве")
    stock_revision = models.PositiveBigIntegerField(default=0, editable=False)

    objects = VariantQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["color", "size"], name="catalog_one_variant_per_size"),
        ]
        verbose_name = "вариант размера"
        verbose_name_plural = "Варианты размеров"

    def clean(self):
        if self.color_id and self.size_id and self.size.cut_id != self.color.product.cut_id:
            raise ValidationError({"size": "Размер должен принадлежать крою этой карточки."})

    def __str__(self):
        return f"{self.color.product.cut} · {self.color} · {self.size}"

    @property
    def available_stock(self):
        return max(0, min(self.on_hand, self.marked_count) - self.reserved)

    @property
    def marked_count(self):
        if hasattr(self, "accepted_unit_count"):
            return self.accepted_unit_count
        return Variant.objects.with_marked_count().values_list("accepted_unit_count", flat=True).get(pk=self.pk)

    @property
    def shortage(self):
        return max(0, self.reserved - self.on_hand)


class StockReservation(models.Model):
    variant = models.ForeignKey(Variant, on_delete=models.PROTECT, related_name="stock_reservations")
    order_number = models.CharField(max_length=64, verbose_name="Номер заказа")
    quantity = models.PositiveIntegerField(verbose_name="Зарезервировано")

    class Meta:
        ordering = ["order_number"]
        constraints = [
            models.UniqueConstraint(fields=["variant", "order_number"], name="catalog_one_order_reserve"),
            models.CheckConstraint(condition=Q(quantity__gt=0), name="catalog_positive_order_reserve"),
        ]


class StockMovement(models.Model):
    class Kind(models.TextChoices):
        RECEIPT = "receipt", "Приёмка"
        RECOUNT = "recount", "Пересчёт"
        SHIPMENT = "shipment", "Передача в доставку"
        RETURN = "return", "Проверенный возврат"

    variant = models.ForeignKey(Variant, on_delete=models.PROTECT, related_name="stock_movements")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+",
    )
    request_id = models.UUIDField()
    kind = models.CharField(max_length=8, choices=Kind.choices)
    quantity = models.PositiveIntegerField()
    expected_revision = models.PositiveBigIntegerField(null=True)
    before = models.PositiveIntegerField()
    after = models.PositiveIntegerField()
    reserved = models.PositiveIntegerField()
    upd_reference = models.CharField(max_length=128, blank=True, default="")
    conformity_reference = models.CharField(max_length=128, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
        constraints = [
            models.UniqueConstraint(fields=["variant", "request_id"], name="catalog_one_stock_request"),
        ]


class MarkedUnit(models.Model):
    receipt = models.ForeignKey(StockMovement, on_delete=models.PROTECT, related_name="marked_units")
    code = models.CharField(max_length=31, unique=True)


def available_variants_for_color():
    return Variant.objects.sellable().filter(
        color_id=OuterRef("pk"),
        size__cut_id=OuterRef("product__cut_id"),
    )


def photo_upload_path(instance, filename):
    return f"catalog/{uuid4().hex}.webp"


class Photo(models.Model):
    class Kind(models.TextChoices):
        FRONT = "front", "Вид спереди"
        BACK = "back", "Вид сзади"
        PRINT = "print", "Принт крупным планом"
        ON_MODEL = "on-model", "На человеке"
        OTHER = "other", "Дополнительное фото"

    color = models.ForeignKey(Color, on_delete=models.CASCADE, related_name="photos")
    kind = models.CharField(max_length=10, choices=Kind.choices, verbose_name="Кадр")
    image = models.ImageField(upload_to=photo_upload_path, max_length=100, verbose_name="Фото")
    model_height_cm = models.PositiveSmallIntegerField(
        blank=True, null=True, verbose_name="Рост модели, см",
    )
    worn_size = models.CharField(
        max_length=2, choices=CutSize.Size.choices, blank=True, verbose_name="Размер на модели",
    )

    class Meta:
        ordering = ["pk"]
        verbose_name = "фотография"
        verbose_name_plural = "Фотографии"
        constraints = [
            models.CheckConstraint(
                condition=~Q(kind="on-model") | (
                    Q(model_height_cm__isnull=False, model_height_cm__gt=0) & ~Q(worn_size="")
                ),
                name="catalog_photo_model_measurements",
            ),
        ]

    def __str__(self):
        return self.get_kind_display()

    def clean(self):
        if self.kind == self.Kind.ON_MODEL and (not self.model_height_cm or not self.worn_size):
            raise ValidationError("Для фото на человеке укажите рост и размер футболки.")

    def save(self, *args, **kwargs):
        if self.image and not self.image._committed:
            try:
                with Image.open(self.image.file) as source:
                    image = ImageOps.exif_transpose(source)
                    image.thumbnail((1800, 2250))
                    output = BytesIO()
                    image.convert("RGB").save(output, "WEBP", quality=88)
            except (OSError, ValueError, Image.DecompressionBombError) as error:
                raise ValidationError({"image": "Загрузите корректную фотографию."}) from error
            self.image = ContentFile(output.getvalue(), name="photo.webp")
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("catalog:photo", kwargs={"pk": self.pk})


class FittingSceneQuerySet(models.QuerySet):
    def public(self):
        return self.filter(
            ready=True, color__in=Color.objects.public(), figure_photo__color_id=F("color_id"),
            figure_photo__kind=Photo.Kind.ON_MODEL,
        ).exclude(figure_photo__image="").exclude(model_m="").exclude(model_l="")


class FittingScene(models.Model):
    color = models.OneToOneField(Color, on_delete=models.CASCADE, verbose_name="Расцветка")
    figure_photo = models.ForeignKey(
        Photo, null=True, blank=True, on_delete=models.SET_NULL, verbose_name="Фото участника",
    )
    chest_cm = models.PositiveSmallIntegerField("Обхват груди, см", validators=[MinValueValidator(1)])
    model_m = models.FileField("Модель M", upload_to=fitting_upload_path, validators=[validate_fitting_glb], blank=True)
    model_l = models.FileField("Модель L", upload_to=fitting_upload_path, validators=[validate_fitting_glb], blank=True)
    ready = models.BooleanField(
        "Проверена и готова к показу", default=False,
        help_text="Подтвердите только после сверки обеих моделей с физическими образцами на одном участнике.",
    )
    objects = FittingSceneQuerySet.as_manager()

    class Meta:
        verbose_name = "сцена 3D-примерки"
        verbose_name_plural = "Сцены 3D-примерки"

    def __str__(self):
        return str(self.color)

    def clean(self):
        if not self.ready:
            return
        if not self.color_id or not self.model_m or not self.model_l or not self.figure_photo_id:
            raise ValidationError("Для публикации нужны обе модели и фото участника.")
        if (
            self.figure_photo.color_id != self.color_id or self.figure_photo.kind != Photo.Kind.ON_MODEL
            or not self.figure_photo.model_height_cm or not self.figure_photo.image
        ):
            raise ValidationError({"figure_photo": "Выберите фото участника с ростом для этой расцветки."})
        sizes = self.color.variants.filter(size__cut_id=self.color.product.cut_id).values_list(
            "size__code", flat=True,
        )
        if not {"M", "L"}.issubset(sizes):
            raise ValidationError("Для публикации добавьте варианты M и L этой расцветки.")
