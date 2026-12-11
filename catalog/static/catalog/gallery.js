for (const gallery of document.querySelectorAll("[data-gallery]")) {
  const track = gallery.querySelector("[data-track]");
  const slides = [...track.querySelectorAll("[data-slide]")];
  if (slides.length < 2) continue;

  const thumbnails = [...gallery.querySelectorAll("[data-thumb]")];
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  let selected = 0;
  let animationFrame = 0;

  function choose(index) {
    selected = index;
    thumbnails.forEach((button, position) => {
      if (position === index) button.setAttribute("aria-current", "true");
      else button.removeAttribute("aria-current");
    });
  }

  function show(index) {
    const position = (index + slides.length) % slides.length;
    const left = slides[position].getBoundingClientRect().left -
      track.getBoundingClientRect().left + track.scrollLeft;
    choose(position);
    track.scrollTo({ left, behavior: reducedMotion.matches ? "auto" : "smooth" });
  }

  gallery.querySelector("[data-previous]").addEventListener("click", () => show(selected - 1));
  gallery.querySelector("[data-next]").addEventListener("click", () => show(selected + 1));
  thumbnails.forEach((button, index) => button.addEventListener("click", () => show(index)));
  track.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    show(selected + (event.key === "ArrowRight" ? 1 : -1));
  });
  track.addEventListener("scroll", () => {
    if (animationFrame) return;
    animationFrame = window.requestAnimationFrame(() => {
      animationFrame = 0;
      const left = track.getBoundingClientRect().left;
      const nearest = slides.reduce((best, slide, index) => (
        Math.abs(slide.getBoundingClientRect().left - left) <
        Math.abs(slides[best].getBoundingClientRect().left - left) ? index : best
      ), 0);
      if (nearest !== selected) choose(nearest);
    });
  }, { passive: true });

  choose(0);
  gallery.dataset.enhanced = "";
}
