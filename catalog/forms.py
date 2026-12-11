from decimal import Decimal
from uuid import uuid4

from django import forms

from .inventory import MAX_STOCK
from .models import Cut, Product
from .pricing import PriceScope


class CutPricingForm(forms.ModelForm):
    price_scope = forms.ChoiceField(
        choices=PriceScope.choices,
        initial=PriceScope.NEW_ONLY,
        required=False,
        widget=forms.RadioSelect,
        label="Применить базовую цену",
        help_text="Обновление всей коллекции сохраняет индивидуальные цены карточек.",
    )

    class Meta:
        model = Cut
        fields = ("name", "slug", "line", "product_type", "base_price", "price_scope")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "base_price" in self.fields:
            self.fields["base_price"].required = True


class ProductPricingForm(forms.ModelForm):
    individual_price = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
        required=False,
        label="Индивидуальная цена, ₽",
        help_text=(
            "Одна цена для всех цветов и размеров карточки. "
            "Оставьте поле пустым для базовой цены кроя."
        ),
    )

    class Meta:
        model = Product
        fields = (
            "title", "cut", "slug", "description", "manufacturer", "manufacturing_place",
            "conformity_url", "individual_price",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.has_individual_price:
            self.initial.setdefault("individual_price", self.instance.price)

    def clean(self):
        cleaned_data = super().clean()
        if "individual_price" not in cleaned_data or cleaned_data["individual_price"] is not None:
            return cleaned_data
        if self.instance.pk and "individual_price" not in self.changed_data:
            return cleaned_data
        cut = self.instance.cut if self.instance.pk else cleaned_data.get("cut")
        if cut is not None and cut.base_price is None:
            self.add_error("individual_price", "Задайте базовую цену кроя или укажите индивидуальную.")
        return cleaned_data


class ReceiveStockForm(forms.Form):
    request_id = forms.UUIDField(widget=forms.HiddenInput, initial=uuid4)
    quantity = forms.IntegerField(min_value=1, max_value=MAX_STOCK, label="Принято, шт.")
    upd_reference = forms.CharField(
        max_length=128, label="Электронный УПД",
        help_text="Укажите идентификатор документа в ЭДО и номер строки.",
    )
    conformity_reference = forms.CharField(max_length=128, label="Номер документа о соответствии")
    gtin = forms.CharField(min_length=14, max_length=14, label="GTIN из строки УПД")
    upd_codes = forms.CharField(
        max_length=60_000, widget=forms.Textarea(attrs={"rows": 4}), label="Коды из УПД",
        help_text="По одному коду идентификации (01 + GTIN + 21 + серийный номер) на строку.",
    )
    scans = forms.CharField(
        max_length=60_000, strip=False, widget=forms.Textarea(attrs={"rows": 4}), label="Коды со сканера",
        help_text="По одному полному коду на строку. Разделитель ASCII 29 можно записать как <GS>.",
    )
    checks_confirmed = forms.BooleanField(
        label=(
            "Подтверждаю, что документ о соответствии охватывает готовую футболку, "
            "УПД принят через ЭДО, коды проверены в «Честном знаке», находятся в обороте "
            "у продавца и относятся к этому принту, цвету и размеру."
        ),
    )


class RecountStockForm(forms.Form):
    request_id = forms.UUIDField(widget=forms.HiddenInput, initial=uuid4)
    expected_revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    quantity = forms.IntegerField(
        min_value=0,
        max_value=MAX_STOCK,
        label="Фактически насчитано, шт.",
        help_text="Включите вещи, отложенные для заказов.",
    )
