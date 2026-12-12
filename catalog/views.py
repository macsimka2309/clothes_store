from urllib.parse import urlencode
from uuid import uuid4

from django.db.models import Exists, Min, OuterRef, Prefetch
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.cache import add_never_cache_headers
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from customer_accounts.flow import browser_id

from .models import (
    Color, Cut, CutSize, FittingScene, Photo, Product, ProductType, Variant, available_variants_for_color,
)


def color_url(product, color, size=""):
    params = {"color": color.slug}
    if size:
        params["size"] = size
    return f"{product.get_absolute_url()}?{urlencode(params)}"


@never_cache
@require_safe
def catalog(request):
    filters = {name: request.GET.get(name, "") for name in ("line", "type", "color", "size")}
    if filters["line"] not in Cut.Line.values:
        filters["line"] = ""
    public = Color.objects.public()
    available = available_variants_for_color()
    colors = public.annotate(in_stock=Exists(available))
    for name, field in (
        ("line", "product__cut__line"),
        ("type", "product__cut__product_type__slug"),
        ("color", "slug"),
    ):
        if filters[name]:
            colors = colors.filter(**{field: filters[name]})
    if filters["size"]:
        colors = colors.filter(Exists(available.filter(size__code=filters["size"])))
    colors = colors.select_related("cover").prefetch_related(
        Prefetch(
            "photos",
            queryset=Photo.objects.filter(kind=Photo.Kind.FRONT).exclude(image=""),
            to_attr="fronts",
        )
    ).order_by("-in_stock", "pk")
    products = Product.objects.select_related("cut").filter(
        Exists(colors.filter(product_id=OuterRef("pk")))
    ).prefetch_related(Prefetch("colors", queryset=colors, to_attr="matching_colors"))
    tiles = []
    for product in products:
        if not product.matching_colors:
            continue
        color = product.matching_colors[0]
        cover = color.cover if (
            color.cover and color.cover.image and color.cover.color_id == color.pk
        ) else next(iter(color.fronts), None)
        if cover is None:
            continue
        tiles.append({
            "product": product, "color": color, "cover": cover,
            "url": color_url(product, color, filters["size"]),
        })

    catalog_path = reverse("catalog:index")

    def filter_url(**changes):
        params = {**filters, **changes}
        query = urlencode({name: chosen for name, chosen in params.items() if chosen})
        return f"{catalog_path}?{query}" if query else catalog_path

    tabs = [
        (label, filter_url(line=value), value == filters["line"])
        for value, label in [("", "Все"), *Cut.Line.choices]
    ]
    type_options = list(ProductType.objects.filter(pk__in=public.values("product__cut__product_type_id")))
    color_options = list(public.order_by().values("slug").annotate(label=Min("name")).order_by("label"))
    size_codes = set(Variant.objects.filter(color__in=public).values_list("size__code", flat=True))
    filter_labels = (
        ("type", "Тип", {item.slug: item.name for item in type_options}, "Недоступный тип"),
        ("color", "Цвет", {item["slug"]: item["label"] for item in color_options}, "Недоступный цвет"),
        ("size", "Размер", dict(CutSize.Size.choices), "Недоступный размер"),
    )
    active_filters = [
        (label, labels.get(filters[key], unavailable), filter_url(**{key: ""}))
        for key, label, labels, unavailable in filter_labels if filters[key]
    ]
    return render(request, "catalog/index.html", {
        "tiles": tiles,
        "tabs": tabs,
        "filters": filters,
        "active_filters": active_filters,
        "types": type_options,
        "colors": color_options,
        "sizes": [size for size in CutSize.Size.values if size in size_codes],
    })


@never_cache
@require_safe
def product(request, cut, slug):
    colors = Color.objects.public().annotate(in_stock=Exists(available_variants_for_color()))
    product = get_object_or_404(
        Product.objects.select_related("cut", "cut__product_type")
        .filter(Exists(colors.filter(product_id=OuterRef("pk")))),
        cut__slug=cut,
        slug=slug,
    )
    colors = list(colors.filter(product=product).order_by("-in_stock", "pk"))
    if not colors:
        raise Http404
    color = next((item for item in colors if item.slug == request.GET.get("color")), colors[0])
    size_order = {code: index for index, code in enumerate(CutSize.Size.values)}
    sizes = sorted(product.cut.sizes.all(), key=lambda size: size_order.get(size.code, len(size_order)))
    available = dict(color.variants.sellable().filter(size__cut=product.cut).values_list("size_id", "pk"))
    selected_size = next((size for size in sizes if size.code == request.GET.get("size")), None)
    selected_variant_id = available.get(selected_size.pk) if selected_size else None
    sold_out_variant_id = None
    if selected_size and not selected_variant_id:
        sold_out_variant_id = color.variants.filter(size=selected_size).values_list("pk", flat=True).first()
    addition_id = None
    if selected_variant_id:
        browser_id(request, create=True)
        addition_id = uuid4()
    photo_order = {code: index for index, code in enumerate(Photo.Kind.values)}
    photos = sorted(
        color.photos.exclude(image=""), key=lambda photo: photo_order.get(photo.kind, len(photo_order)),
    )
    required_kinds = {Photo.Kind.FRONT, Photo.Kind.BACK, Photo.Kind.PRINT}
    product_images = {photo.image.name for photo in photos if photo.kind in required_kinds}
    photos = [photo for photo in photos if photo.kind in required_kinds or photo.image.name not in product_images]
    fitting_scene = FittingScene.objects.public().select_related("figure_photo").filter(color=color).first()
    return render(request, "catalog/product.html", {
        "product": product,
        "color": color,
        "color_options": [
            (item, color_url(product, item, selected_size.code if selected_size else ""))
            for item in colors
        ],
        "size_options": [
            (size, color_url(product, color, size.code), size.pk in available)
            for size in sizes
        ],
        "selected_size": selected_size,
        "selected_size_available": bool(selected_variant_id),
        "selected_variant_id": selected_variant_id,
        "sold_out_variant_id": sold_out_variant_id,
        "addition_id": addition_id,
        "photos": photos,
        "fitting_scene": fitting_scene,
    })


@never_cache
@require_safe
def fitting_model(request, pk, size):
    if size not in {"M", "L"}:
        raise Http404
    scene = get_object_or_404(FittingScene.objects.public(), pk=pk)
    model = scene.model_m if size == "M" else scene.model_l
    try:
        stream = model.open("rb")
    except FileNotFoundError as error:
        raise Http404 from error
    return FileResponse(stream, content_type="model/gltf-binary")


@require_safe
def photo(request, pk):
    photos = Photo.objects.exclude(image="")
    can_view_drafts = request.user.is_staff and request.user.has_perm("catalog.view_photo")
    if not can_view_drafts:
        photos = photos.filter(color__in=Color.objects.public())
    photo = get_object_or_404(photos, pk=pk)
    try:
        stream = photo.image.open("rb")
    except FileNotFoundError as error:
        raise Http404 from error
    response = FileResponse(stream, content_type="image/webp")
    if can_view_drafts:
        add_never_cache_headers(response)
    return response
