from django import forms


class AddToCartForm(forms.Form):
    request_id = forms.UUIDField()


class EmailCodeForm(forms.Form):
    email = forms.EmailField(
        label="Email", max_length=254, widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )


class ConfirmCodeForm(forms.Form):
    code = forms.RegexField(
        regex=r"\A[0-9]{6}\Z",
        label="Код из письма или Telegram",
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code", "maxlength": 6}),
        error_messages={"invalid": "Введите шесть цифр."},
    )


class CartQuantityForm(forms.Form):
    quantity = forms.IntegerField(min_value=1, max_value=2_147_483_647)
    expected_quantity = forms.IntegerField(min_value=1, max_value=2_147_483_647)


class HandoffForm(forms.Form):
    tracking_number = forms.RegexField(
        label="Трек-номер СДЭК", regex=r"\A[0-9A-Za-z-]+\Z", max_length=32, required=False,
        help_text="Укажите номер накладной, когда он появится.",
    )
