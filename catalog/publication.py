from django.db import transaction
from django.db.models import Exists
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

from .models import Color, CutSize, Photo, Product, Variant, available_variants_for_color


def publish_ready_colors(colors):
    candidates = colors.filter(published_at__isnull=True)
    with transaction.atomic():
        color_ids = list(
            candidates.order_by("pk").select_for_update(no_key=True).values_list("pk", flat=True)
        )
        return Color.objects.ready().filter(
            Exists(available_variants_for_color()), pk__in=color_ids, published_at__isnull=True,
        ).update(published_at=timezone.now())


@receiver(post_save, sender=Product)
def publish_for_product(sender, instance, raw, **kwargs):
    if not raw:
        publish_ready_colors(Color.objects.filter(product_id=instance.pk))


@receiver(post_save, sender=CutSize)
def publish_for_cut(sender, instance, raw, **kwargs):
    if not raw:
        publish_ready_colors(Color.objects.filter(product__cut_id=instance.cut_id))


@receiver(post_save, sender=Variant)
@receiver(post_save, sender=Photo)
def publish_for_color(sender, instance, raw, **kwargs):
    if not raw:
        publish_ready_colors(Color.objects.filter(pk=instance.color_id))
