import json
import struct
from pathlib import Path
from uuid import uuid4

from django.core.exceptions import ValidationError


def fitting_upload_path(instance, filename):
    return f"fitting/{uuid4().hex}.glb"


def validate_fitting_glb(upload):
    if Path(upload.name).suffix.lower() != ".glb" or not 20 <= upload.size <= 20 * 1024**2:
        raise ValidationError("Загрузите GLB размером до 20 МБ.")
    try:
        upload.seek(0)
        magic, version, total_size, json_size, chunk_kind = struct.unpack("<4sIII4s", upload.read(20))
        if (
            magic != b"glTF" or version != 2 or total_size != upload.size
            or chunk_kind != b"JSON" or not 0 < json_size <= min(upload.size - 20, 2 * 1024**2)
        ):
            raise ValueError
        scene = json.loads(upload.read(json_size))
        if scene["asset"]["version"] != "2.0" or not scene["meshes"]:
            raise ValueError
        if any("uri" in resource for kind in ("buffers", "images") for resource in scene.get(kind, [])):
            raise ValidationError("Используйте GLB со встроенными текстурами и геометрией.")
        extensions = {*scene.get("extensionsUsed", []), *scene.get("extensionsRequired", [])}
        if extensions & {"KHR_draco_mesh_compression", "EXT_meshopt_compression", "KHR_texture_basisu"}:
            raise ValidationError("Экспортируйте модель без Draco, Meshopt и Basis Universal.")
    except (KeyError, TypeError, ValueError, struct.error, RecursionError) as error:
        raise ValidationError("Файл не похож на модель GLB 2.0.") from error
    finally:
        upload.seek(0)
