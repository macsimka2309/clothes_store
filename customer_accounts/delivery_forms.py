import re

from django import forms

from .models import PickupPoint


class DeliveryForm(forms.Form):
    pickup = forms.ModelChoiceField(
        queryset=PickupPoint.objects.none(), to_field_name="code", label="Пункт выдачи СДЭК",
    )
    recipient_name = forms.CharField(label="Имя и фамилия получателя", max_length=150)
    recipient_phone = forms.CharField(
        label="Телефон получателя", max_length=30,
        widget=forms.TextInput(attrs={"type": "tel", "autocomplete": "tel"}),
    )
    is_gift = forms.BooleanField(label="Заказ в подарок", required=False)
    tracking_channel = forms.ChoiceField(label="Куда прислать трек-номер")

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["pickup"].queryset = PickupPoint.objects.filter(is_eligible=True, city__country_code="RU").select_related(
            "city__zone",
        ).order_by("city__name", "address", "code")
        channels = [(identity.channel, identity.get_channel_display()) for identity in user.customer_identities.all()]
        self.fields["tracking_channel"].choices = channels
        if len(channels) == 1:
            self.fields["tracking_channel"].initial = channels[0][0]
            self.fields["tracking_channel"].disabled = True
            self.fields["tracking_channel"].widget = forms.HiddenInput()

    def clean_recipient_phone(self):
        phone = re.sub(r"[()\s-]", "", self.cleaned_data["recipient_phone"])
        if re.fullmatch(r"8[0-9]{10}", phone):
            phone = "+7" + phone[1:]
        elif re.fullmatch(r"[0-9]{10}", phone):
            phone = "+7" + phone
        if not re.fullmatch(r"\+[1-9][0-9]{7,14}", phone):
            raise forms.ValidationError("Введите телефон с кодом страны, например +7 900 000-00-00.")
        return phone
