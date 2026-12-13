---
name: image-creator
description: Create brand-aligned social media images (4:5, 1:1, 9:16, 1.91:1) for any product SKU using the Docker Pillow engine and/or AI scene hybrid compositing, with optional Canva full-bleed sync.
---

# Image Creator (`image-creator`)

Use this skill when the user wants static social media images, carousels, or ad visuals for a product.

---

## 1. Load Context
Read:
- `brand/brand_tokens.json` (`palettes`, `website`, `assets.logo_main`)
- `brand/DESIGN.md` (packaging morphology, centering & safe-zone standards)
- `brand/COMPLIANCE.md` (approved vs. forbidden claims)
- `brand/products.json` & `brand/sku_assets.json`
- `brand/questionnaire/QUESTION_BANK.md`

---

## 2. Intake (From `QUESTION_BANK.md`)
- **Screen 1 (one `ask_question` call — skip any already answered):**
  `Q-SKU`, `IMG-ENGINE`, `IMG-ASPECT`, `IMG-CONCEPT`, `Q-MODE`
- **If `Q-MODE == Customize`:**
  Run one follow-up `ask_question` with `IMG-PALETTE` (populated from `brand_tokens.json -> palettes`), `IMG-AI-METHOD` (only if AI/Hybrid was chosen), and `brand/questionnaire/CREATIVE_BRIEF_TEMPLATE.md`.
  Save the completed brief to `outputs/<YYYY-MM-DD>_<sku>/brief.md`.

---

## 3. Execute
1. **Asset Gate:** Verify `sku_assets.json` has a cutout for the SKU. If missing and a studio photo exists, run `engines/assets/make_cutout.py` in Docker first.
2. **Optional Trend Hooks:** If `IMG-CONCEPT` is Standard 3-Design or trend-driven, optionally invoke `trend-hook-extractor` for Design 2 & 3 hooks.
3. **Write Copy JSON:** Draft `outputs/<YYYY-MM-DD>_<sku>/creative_copy.json` following `engines/examples/creative_copy.example.json` (<= 5 words per callout, compliant with `brand/COMPLIANCE.md` and any brief `avoid` words).
4. **Render in Docker:**
   - **Code Layout (`render_designs.py`):**
     - Supports **6 modular layout families** in `engines/image/templates/layouts.json`: `hero_editorial`, `split_comparison`, `ritual_steps`, `stat_callout`, `minimal_product_poster`, `dark_spotlight`.
     - **User & AI decide freely** whether to keep one consistent layout (`--layout-family stat_callout`) or mix multiple compositions (`--layout-family hero_editorial,stat_callout,dark_spotlight`). An advisory variety hint suggests avoiding layouts used in the last `N` logged posts (`content_log.md`), with **zero forced lockout**.
     - Pass `--reference-style <image_or_reel_path>` to extract mood, light/dark surface cue, and accent harmony from a user reference image or trending Reel video.
     ```bash
     docker run --rm -v "$PWD:/workspace" -w /workspace brand-studio-devcontainer:latest \
       python engines/image/render_designs.py --sku <handle> --aspect <aspect> --palette <palette_key> \
       --layout-family <family_or_comma_list> --reference-style <optional_ref_image_or_reel> \
       --copy outputs/<date>_<sku>/creative_copy.json --out outputs/<date>_<sku>
     ```
   - **AI Hybrid (`Way 1` default):** Call `image-generator` for a clean studio background scene (no fake bottles, no text), then composite the real bottle, seal, and typography using `engines/image/hybrid_composite.py`.
   - For Ways 2–4, see [references/ai_methods.md](references/ai_methods.md) and [references/prompt_templates.md](references/prompt_templates.md).

---

## 4. Review Gate
Present the generated image paths to the user and ask if they approve or want adjustments (copy, palette, sizing, or layout). If they approve a persistent visual/style improvement, update `brand/DESIGN.md`, `brand/brand_tokens.json`, and `brand/memory/benchmarks.md`.

---

## 5. Hand-Off
1. Optionally sync `4:5` (`1080x1350`) PNGs full-bleed (`top: 0, left: 0, width: 1080, height: 1350`, removing legacy template elements) to Canva.
2. Log every generated image to `outputs/outputs_registry.csv` via `python scripts/log_output.py` in Docker.
3. Suggest next steps: `video-creator`, `caption-writer`, or `social-publisher`.
