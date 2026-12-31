#!/usr/bin/env bash
# Renders design/social-card/social-card.html to site/social-card.jpg (1200x630, JPEG q92, 4:4:4)
# on any computer with Node and ImageMagick: macOS, Linux or a cloud session (#3334).
# The pinned headless Chromium draws the scene at device scale 2 (2400x1260) once its fonts are
# ready, and ImageMagick downsizes it with a Lanczos filter. The card's fonts are files its HTML loads.
# Then it checks the card, and `--check` runs only the checks: the file is 1200x630 and under
# 300 KB, every font and image of the scene loads, every text is drawn in one of those fonts, no
# text overflows its box, and every text is at least 4.5:1 against the ground drawn under it.
# One line per problem; any problem exits 1.
# When the pinned browser build is missing, the script stops and prints the one command that installs it.
set -euo pipefail
cd "$(dirname "$0")/.."
scene=design/social-card/social-card.html
card=site/social-card.jpg
mode=render
case "${1:-}" in
  "") ;;
  --check) mode=check ;;
  *) echo "usage: social-card.sh [--check]" >&2; exit 2 ;;
esac
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# The page checks run in the same page the screenshot captures, so they measure what is drawn.
cat >"$tmp/card.cjs" <<'NODE'
const path = require("path");
// npx -p puts the pinned package's node_modules/.bin on PATH; load the library from beside it.
function playwright() {
  for (const dir of (process.env.PATH || "").split(path.delimiter)) {
    if (!dir.endsWith(path.join("node_modules", ".bin"))) continue;
    try { return require(path.join(dir, "..", "playwright")); } catch (error) { /* next */ }
  }
  throw new Error("social-card.sh: the playwright package was not found on PATH");
}
// On a busy computer Chromium can miss the frame a screenshot waits for and say "Unable to capture
// screenshot"; a second try draws it, so the page is tried three times before that error stands (#1858).
async function screenshot(page, options) {
  for (let attempt = 1; ; attempt++) {
    try { return await page.screenshot(options); } catch (error) {
      if (attempt >= 3 || !/Unable to capture screenshot/.test(error.message || "")) throw error;
    }
  }
}
const scene = process.env.CARD_SCENE, shot = process.env.CARD_SHOT;
(async () => {
  // Through bench-browser where it is installed, so a card waits its turn with the other test browsers; in software, so
  // the image is the same on every computer (#3616).
  const chromium = playwright().chromium, launcher = require("os").homedir() + "/.local/bin/bench-browser";
  const browser = await chromium.launch(require("fs").existsSync(launcher)
    ? { executablePath: launcher, args: ["--bench-program=" + chromium.executablePath(), "--bench-draw=software"], timeout: 180000 } : {});
  try {
    const page = await (await browser.newContext({ viewport: { width: 1200, height: 630 }, deviceScaleFactor: 2 })).newPage();
    await page.goto("file://" + scene);
    const problems = await page.evaluate(async () => {
      const out = [];
      for (const face of document.fonts) {
        try { await face.load(); } catch (error) { out.push(`font ${face.family} ${face.weight} did not load`); }
      }
      await document.fonts.ready;
      for (const img of document.images) {
        try { await img.decode(); } catch (error) { out.push(`image ${img.getAttribute("src")} did not load`); }
      }
      return out;
    });
    // Every element that holds text of its own, with its text boxes and its colour.
    const texts = await page.evaluate(() => {
      const found = [];
      // Installed fonts differ by computer, so every text is drawn in a font the scene loads as a file.
      const declared = new Set([...document.fonts].map((face) => face.family.replace(/^["']|["']$/g, "")));
      const name = (el) => (el.id ? "#" + el.id : el.tagName.toLowerCase() + (el.classList.length ? "." + [...el.classList].join(".") : ""))
        + ` «${el.textContent.trim().replace(/\s+/g, " ").slice(0, 32)}»`;
      for (const el of document.body.querySelectorAll("*")) {
        const style = getComputedStyle(el);
        if (style.visibility === "hidden" || style.display === "none" || !el.textContent.trim()) continue;
        // A box that holds text must hold it: the column across, and its lines down. Glyphs reach
        // past a tight line height by a few pixels, so a box may overflow by half its font size.
        const box = el.getBoundingClientRect();
        const card = box.width >= 1200 && box.height >= 630;
        const half = parseFloat(style.fontSize) / 2;
        const over = !card && style.display !== "inline"
          && (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + half);
        const own = [...el.childNodes].filter((n) => n.nodeType === 3 && n.textContent.trim());
        if (!own.length) { if (over) found.push({ label: name(el), rects: [], color: style.color, over, out: false }); continue; }
        const rects = [];
        for (const node of own) {
          const range = document.createRange();
          range.selectNodeContents(node);
          for (const r of range.getClientRects()) if (r.width && r.height) rects.push([r.left, r.top, r.width, r.height]);
        }
        const family = style.fontFamily.split(",")[0].trim().replace(/^["']|["']$/g, "");
        const system = !declared.has(family);
        const out = rects.some(([x, y, w, h]) => x < -1 || y < -1 || x + w > 1201 || y + h > 631);
        found.push({ label: name(el), rects, color: style.color, over, out, system, family });
      }
      return found;
    });
    for (const t of texts) {
      if (t.over) problems.push(`text overflows its box: ${t.label}`);
      if (t.out) problems.push(`text runs off the card: ${t.label}`);
      if (t.system) problems.push(`text in ${t.family}, a font the scene does not load as a file: ${t.label}`);
    }
    const drawn = (await screenshot(page, shot ? { path: shot } : undefined)).toString("base64");
    // The ground: the same page drawn with every text transparent, read back pixel by pixel.
    await page.addStyleTag({ content: "*{color:transparent!important;-webkit-text-fill-color:transparent!important;text-shadow:none!important;text-decoration-color:transparent!important}" });
    const ground = (await screenshot(page)).toString("base64");
    const ratios = await page.evaluate(async ({ ground, drawn, texts }) => {
      const read = async (data) => {
        const img = new Image();
        img.src = "data:image/png;base64," + data;
        await img.decode();
        const canvas = document.createElement("canvas");
        canvas.width = img.width; canvas.height = img.height;
        const ctx = canvas.getContext("2d");
        ctx.drawImage(img, 0, 0);
        return { img, ctx };
      };
      const { img, ctx } = await read(ground);
      const glyphs = (await read(drawn)).ctx;
      const scale = img.width / 1200;
      const lum = (rgb) => { const c = rgb.map((v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]; };
      const probe = document.createElement("canvas").getContext("2d");
      return texts.map((t) => {
        probe.fillStyle = "#000"; probe.fillStyle = t.color;
        probe.clearRect(0, 0, 1, 1); probe.fillRect(0, 0, 1, 1);
        const [r, g, b, a] = probe.getImageData(0, 0, 1, 1).data;
        // Only the pixels the text changes count, so a line or shape of the text's colour that its
        // box holds beside the glyphs is not read as their ground; a text that changes no pixel is
        // measured over its whole box, where it is invisible.
        const measure = (all) => {
          let worst = Infinity;
          for (const [x, y, w, h] of t.rects) {
            const x0 = Math.max(0, Math.floor(x * scale)), y0 = Math.max(0, Math.floor(y * scale));
            const w0 = Math.min(img.width - x0, Math.ceil(w * scale)), h0 = Math.min(img.height - y0, Math.ceil(h * scale));
            if (w0 <= 0 || h0 <= 0) continue;
            const px = ctx.getImageData(x0, y0, w0, h0).data;
            const ink = glyphs.getImageData(x0, y0, w0, h0).data;
            for (let i = 0; i < px.length; i += 4) {
              if (!all && px[i] === ink[i] && px[i + 1] === ink[i + 1] && px[i + 2] === ink[i + 2]) continue;
              const bg = [px[i], px[i + 1], px[i + 2]];
              const fg = [r, g, b].map((v, k) => v * (a / 255) + bg[k] * (1 - a / 255));
              const [hi, lo] = [lum(fg), lum(bg)].sort((m, n) => n - m);
              worst = Math.min(worst, (hi + 0.05) / (lo + 0.05));
            }
          }
          return worst;
        };
        const worst = measure(false);
        return worst === Infinity ? measure(true) : worst;
      });
    }, { ground, drawn, texts });
    texts.forEach((t, i) => {
      if (ratios[i] < 4.5) problems.push(`text under 4.5:1 (${ratios[i].toFixed(2)}:1): ${t.label}`);
    });
    for (const p of problems) console.log(p);
    process.exitCode = problems.length ? 3 : 0;
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error.message || error); process.exitCode = 1; });
NODE

shot=""
[[ $mode == render ]] && shot=$tmp/card@2x.png
status=0
CARD_SCENE=$PWD/$scene CARD_SHOT=$shot CARD_JS=$tmp/card.cjs \
  npx --yes -p playwright@1.63.0 -c 'node "$CARD_JS"' >"$tmp/problems" 2>"$tmp/err" || status=$?
if (( status != 0 && status != 3 )); then
  cat "$tmp/err" >&2
  if grep -q "Executable doesn't exist" "$tmp/err"; then
    echo "social-card.sh: the pinned browser build is missing. Install it, then run this again:" >&2
    echo "  npx --yes playwright@1.63.0 install --only-shell chromium" >&2
  fi
  exit 1
fi
# A scene with a problem never replaces the card.
if [[ $mode == render && ! -s $tmp/problems ]]; then
  magick "$shot" -filter Lanczos -resize 1200x630 -strip -quality 92 -sampling-factor 4:4:4 -interlace Plane "$card"
fi
if [[ $mode == check || ! -s $tmp/problems ]]; then
  if [[ ! -f $card ]]; then
    echo "$card is missing" >>"$tmp/problems"
  else
    size=$(magick identify -format '%wx%h' "$card")
    [[ $size == 1200x630 ]] || echo "$card is $size, not 1200x630" >>"$tmp/problems"
    bytes=$(wc -c <"$card" | tr -d ' ')
    (( bytes < 300000 )) || echo "$card is $bytes bytes, not under 300 KB" >>"$tmp/problems"
  fi
fi
if [[ -s $tmp/problems ]]; then
  sed 's/^/social-card.sh: /' "$tmp/problems" >&2
  exit 1
fi
echo "social-card.sh: $card is 1200x630, $bytes bytes; fonts, text fit and contrast pass"
