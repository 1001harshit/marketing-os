import os
import sys
import csv
import argparse
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import paths as studio_paths  # noqa: E402

CSV_PATH = str(studio_paths.OUTPUTS_REGISTRY_CSV)
HEADERS = [
    "created_at", "sku_id", "product_name", "campaign_folder",
    "asset_type", "option_or_variation", "aspect_ratio", "resolution",
    "engine", "local_file_path", "canva_design_id", "canva_view_url",
    "canva_edit_url", "notes"
]

def main():
    parser = argparse.ArgumentParser(description="Append a generated image, video, or campaign file to outputs/outputs_registry.csv")
    parser.add_argument("--sku-id", required=True, help="SKU identifier (e.g., hero-product-a)")
    parser.add_argument("--product-name", required=True, help="Human-readable product name")
    parser.add_argument("--campaign-folder", required=True, help="Relative folder path in outputs/")
    parser.add_argument("--asset-type", required=True, choices=["image", "video", "video-prompt", "copy", "prototype", "ad-matrix"], help="Asset category")
    parser.add_argument("--variation", required=True, help="Description of the design or video option")
    parser.add_argument("--aspect", default="4:5", help="Aspect ratio (e.g., 4:5, 9:16, 1:1, 16:9)")
    parser.add_argument("--resolution", default="1080x1350", help="Pixel resolution (e.g., 1080x1350, 1080x1920)")
    parser.add_argument("--engine", default="code-pillow", help="Engine used (code-pillow, code-ffmpeg, image-generator, gemini-prompt)")
    parser.add_argument("--file-path", required=True, help="Full or workspace path to the local file")
    parser.add_argument("--canva-id", default="", help="Canva Design ID if synced")
    parser.add_argument("--canva-view", default="", help="Canva View URL if synced")
    parser.add_argument("--canva-edit", default="", help="Canva Edit URL if synced")
    parser.add_argument("--notes", default="", help="Additional notes")
    args = parser.parse_args()

    os.makedirs(os.path.dirname(CSV_PATH), exist_ok=True)
    file_exists = os.path.exists(CSV_PATH)

    with open(CSV_PATH, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow(HEADERS)
        writer.writerow([
            datetime.now().strftime("%Y-%m-%d"),
            args.sku_id,
            args.product_name,
            args.campaign_folder,
            args.asset_type,
            args.variation,
            args.aspect,
            args.resolution,
            args.engine,
            args.file_path,
            args.canva_id,
            args.canva_view,
            args.canva_edit,
            args.notes
        ])
    print(f"[OK] Logged {args.asset_type} ({args.variation}) -> {CSV_PATH}")

if __name__ == "__main__":
    main()
