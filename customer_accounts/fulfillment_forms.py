from uuid import uuid4

from django import forms

from .models import FulfillmentResult, OrderReturn


class FulfillmentForm(forms.Form):
    kind = forms.ChoiceField(label="Результат выдачи", choices=FulfillmentResult.Kind.choices)

    def __init__(self, *args, lines, **kwargs):
        super().__init__(*args, **kwargs)
        self.lines = lines
        for line in lines:
            self.fields[f"line_{line.pk}"] = forms.IntegerField(
                label=f"{line.title} · {line.color_name} · {line.size_code} (заказано {line.quantity})",
                min_value=0, max_value=line.quantity, initial=0,
            )

    def quantities(self):
        return {line.pk: self.cleaned_data[f"line_{line.pk}"] for line in self.lines}


class RegisterReturnForm(forms.Form):
    request_id = forms.UUIDField(widget=forms.HiddenInput, initial=uuid4)
    line = forms.TypedChoiceField(label="Позиция", coerce=int)
    kind = forms.ChoiceField(label="Тип возврата", choices=OrderReturn.Kind.choices)
    quantity = forms.IntegerField(label="Количество", min_value=1, max_value=2_147_483_647)

    def __init__(self, *args, lines, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["line"].choices = [
            (line.pk, f"{line.title} · {line.color_name} · {line.size_code}") for line in lines
        ]


class RefundForm(forms.Form):
    amount = forms.DecimalField(label="Фактически возвращено, ₽", min_value=0, max_digits=20, decimal_places=2)


class RestockForm(forms.Form):
    quality_ok = forms.BooleanField(label="Товар проверен и пригоден к продаже")
    marking_restored = forms.BooleanField(label="Маркировка возвращена в оборот или заменена действующей")
