const frame = document.getElementById("cdek-picker");
const select = document.getElementById("id_pickup");
const status = document.getElementById("pickup-picker-status");
window.addEventListener("message", (event) => {
  if (event.source !== frame.contentWindow || event.origin !== "null" || event.data?.type !== "cdek-pickup") {
    return;
  }
  const option = Array.from(select.options).find((item) => item.value === event.data.code);
  status.hidden = false;
  if (!option) {
    status.textContent = "Этот пункт пока не подтверждён магазином. Выберите другой ПВЗ.";
    return;
  }
  select.value = option.value;
  status.textContent = "Пункт выбран. Проверьте стоимость доставки в форме.";
});
