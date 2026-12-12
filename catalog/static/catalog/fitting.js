const panel = document.querySelector("[data-fitting]");
const toggle = panel.querySelector("[data-fitting-open]");
const preview = panel.querySelector("[data-fitting-preview]");
const viewer = panel.querySelector("[data-fitting-model]");
const status = panel.querySelector("[data-fitting-status]");
const sizes = panel.querySelector(".fitting-sizes");
const buttons = [...sizes.querySelectorAll("[data-fitting-size]")];
let viewerReady = false;
let loadedSize;
let camera;

function showModel(button) {
  if (!viewerReady || sizes.disabled || loadedSize === button) {
    return;
  }
  if (loadedSize) {
    camera = {
      orbit: viewer.getCameraOrbit().toString(),
      target: viewer.getCameraTarget().toString(),
      fieldOfView: viewer.getFieldOfView() + "deg",
    };
  }
  sizes.disabled = true;
  viewer.hidden = false;
  status.textContent = "Загружаем 3D-модель…";

  const finish = async (loaded) => {
    clearTimeout(timeout);
    viewer.removeEventListener("load", loadedModel);
    viewer.removeEventListener("error", failedModel);
    if (loaded && camera) {
      viewer.cameraOrbit = camera.orbit;
      viewer.cameraTarget = camera.target;
      viewer.fieldOfView = camera.fieldOfView;
      await viewer.updateComplete;
      viewer.jumpCameraToGoal();
    }
    sizes.disabled = false;
    loadedSize = loaded ? button : undefined;
    for (const option of buttons) {
      option.setAttribute("aria-pressed", String(option === loadedSize));
    }
    if (loaded) {
      status.textContent = "Размер " + button.dataset.fittingSize + " в примерке.";
    } else {
      viewer.hidden = true;
      viewer.removeAttribute("src");
      status.textContent = "3D-модель не загрузилась. Выберите размер по фото и таблице замеров или попробуйте снова.";
    }
  };
  const loadedModel = () => finish(true);
  const failedModel = () => finish(false);
  const timeout = setTimeout(failedModel, 20_000);
  viewer.addEventListener("load", loadedModel);
  viewer.addEventListener("error", failedModel);
  viewer.src = button.dataset.src;
}

toggle.hidden = false;
toggle.addEventListener("click", async () => {
  if (!preview.hidden) {
    preview.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
    toggle.textContent = "Открыть 3D-примерку";
    return;
  }
  preview.hidden = false;
  toggle.setAttribute("aria-expanded", "true");
  toggle.textContent = "Закрыть 3D-примерку";
  if (viewerReady) {
    return;
  }
  toggle.disabled = true;
  sizes.disabled = true;
  status.textContent = "Загружаем просмотр 3D…";
  try {
    await import("./vendor/model-viewer-4.4.0/model-viewer.min.js");
    viewerReady = true;
    sizes.disabled = false;
    showModel(buttons.find((button) => button.dataset.fittingSize === panel.dataset.initialSize));
  } catch {
    viewer.hidden = true;
    status.textContent = "3D-примерка недоступна. Выберите размер по фото и таблице замеров.";
  } finally {
    toggle.disabled = false;
  }
});

for (const button of buttons) {
  button.addEventListener("click", () => showModel(button));
}
