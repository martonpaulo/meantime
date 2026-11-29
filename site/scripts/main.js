// The home page's scroll-in reveal (#35). The hidden starting state exists only
// under html.js with motion allowed (see styles/main.css), so without JavaScript
// or with Reduce Motion every section is simply visible. Only sections below the
// fold carry .reveal; the hero never does.
// A section reveals once this share of it is in view.
const VISIBLE_SHARE = 0.08;
const reveals = document.querySelectorAll(".reveal");
if ("IntersectionObserver" in window && reveals.length) {
  const observer = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (!entry.isIntersecting) return;
      entry.target.classList.add("is-visible");
      observer.unobserve(entry.target);
    });
  }, { rootMargin: "0px 0px -8% 0px", threshold: VISIBLE_SHARE });
  reveals.forEach((element) => observer.observe(element));
} else {
  reveals.forEach((element) => element.classList.add("is-visible"));
}
