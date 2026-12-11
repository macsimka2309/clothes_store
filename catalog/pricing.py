from django.core.exceptions import ValidationError
from django.db import models, transaction

from .models import Cut, Product


class PriceScope(models.TextChoices):
    NEW_ONLY = "new", "Только новые карточки"
    COLLECTION = "collection", "Вся коллекция этого кроя"


@transaction.atomic
def update_cut(cut, *, changed_fields, price_scope):
    saved = Cut.objects.select_for_update(no_key=True).get(pk=cut.pk)
    if price_scope not in PriceScope.values:
        raise ValidationError("Выберите область изменения цены.")
    if changed_fields:
        cut.save(update_fields=changed_fields)
    if price_scope == PriceScope.COLLECTION:
        base_price = cut.base_price if "base_price" in changed_fields else saved.base_price
        if base_price is None:
            raise ValidationError("Сначала задайте базовую цену.")
        return Product.objects.filter(cut_id=cut.pk, has_individual_price=False).exclude(
            price=base_price,
        ).update(price=base_price)
    return 0


@transaction.atomic
def update_product_price(product, individual_price, *, changed_fields=()):
    cut = Cut.objects.select_for_update(no_key=True).get(pk=product.cut_id)
    if individual_price is None and cut.base_price is None:
        raise ValidationError("Для выбранного кроя сначала задайте базовую цену.")
    product.has_individual_price = individual_price is not None
    product.price = individual_price if product.has_individual_price else cut.base_price
    product.save(update_fields={*changed_fields, "price", "has_individual_price"})
