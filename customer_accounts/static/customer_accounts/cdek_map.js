const map = document.getElementById("cdek-map");
const config = JSON.parse(document.getElementById("cdek-config").textContent);
if (typeof window.CDEKWidget !== "function") {
  map.textContent = "Карта недоступна. Выберите пункт из списка магазина.";
} else {
  new window.CDEKWidget({
    ...config,
    root: "cdek-map",
    canChoose: true,
    hideDeliveryOptions: {door: true},
    forceFilters: {type: "PVZ", is_dressing_room: true, allowed_cod: true},
    onChoose(mode, _tariff, point) {
      if (mode === "office" && point?.country_code === "RU" && typeof point.code === "string") {
        window.parent.postMessage({type: "cdek-pickup", code: point.code}, "*");
      }
    },
  });
}
