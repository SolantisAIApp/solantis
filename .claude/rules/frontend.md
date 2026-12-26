---
paths:
  - "frontend/**"
---

# Solantis frontend

- `frontend/design/design-system-reference.html` and `motion-reference.html` are the source of
  truth. Check every screen against them.
- Use tokens from `globals.css` only. Periwinkle is the brand fill and `--brand-accent` is for
  brand text. Status colors are cool red, mint and amber. Accept and reject are never green and
  red.
- Motion values come from `lib/animations/motion-variants.ts`, mirrored in `globals.css`. Motion
  only for meaning. Hovers change color only, over 150 ms.
- No spinners. The Download button says "Downloading" with counting dots right on click. It shows
  the percent only when the file takes longer than 2 seconds to arrive, so a fast one doesn't
  flash. Download formats: Parquet first, then CSV.
- One 896 px column. Titles centered, card content left-aligned, the primary action bottom
  right. `PageFrame` sets the position: `center` for a page that fits the window, `top` for a
  long one, whose title starts at the upload title's height.
- Reuse `components/ui/*` and shared modules. Search before building. shadcn and Radix over
  custom components.
- Copy: short full sentences. No em dashes, colons or parentheses in UI text. Say "fill".
  Confidence is shown as a percent.
- Check desktop and phone width (iPhone 16 Pro), dark and light, in Chrome.
