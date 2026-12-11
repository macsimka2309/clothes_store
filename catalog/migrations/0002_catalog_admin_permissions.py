from django.db import migrations


PERMISSIONS = {
    "producttype": ("add", "change", "view"),
    "cut": ("add", "change", "view"),
    "cutsize": ("add", "change", "view"),
    "product": ("add", "change", "view"),
    "color": ("add", "change", "view"),
    "photo": ("add", "change", "delete", "view"),
    "variant": ("add", "change", "view"),
}
ROLE = "Администраторы магазина"


def grant_catalog_permissions(apps, schema_editor):
    using = schema_editor.connection.alias
    group, _ = apps.get_model("auth", "Group").objects.using(using).get_or_create(name=ROLE)
    content_types = apps.get_model("contenttypes", "ContentType").objects.using(using)
    permissions = apps.get_model("auth", "Permission").objects.using(using)
    for model_name, actions in PERMISSIONS.items():
        model = apps.get_model("catalog", model_name)
        content_type, _ = content_types.get_or_create(app_label="catalog", model=model_name)
        for action in actions:
            permission, _ = permissions.get_or_create(
                content_type=content_type,
                codename=f"{action}_{model_name}",
                defaults={"name": f"Can {action} {model._meta.verbose_name_raw}"},
            )
            group.permissions.add(permission)


def revoke_catalog_permissions(apps, schema_editor):
    using = schema_editor.connection.alias
    group = apps.get_model("auth", "Group").objects.using(using).filter(name=ROLE).first()
    if group:
        codenames = [f"{action}_{model}" for model, actions in PERMISSIONS.items() for action in actions]
        group.permissions.remove(*group.permissions.filter(
            content_type__app_label="catalog", codename__in=codenames,
        ))


class Migration(migrations.Migration):
    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("catalog", "0001_initial"),
    ]

    operations = [migrations.RunPython(grant_catalog_permissions, revoke_catalog_permissions)]
