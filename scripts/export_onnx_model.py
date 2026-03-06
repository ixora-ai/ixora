#!/usr/bin/env python3
"""
Export the sentence-transformers embedding model to ONNX format.

Converts the PyTorch model used by the RAG API into an ONNX model
that can run with onnxruntime (no PyTorch dependency, ~88MB vs ~2GB).

Usage:
    uv run python scripts/export_onnx_model.py

    # Custom model or output directory
    uv run python scripts/export_onnx_model.py \
        --model sentence-transformers/all-MiniLM-L6-v2 \
        --output services/rag-api/model-onnx

Requirements (install once):
    uv pip install optimum[exporters] sentence-transformers
"""

import argparse
import logging
import shutil
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
DEFAULT_OUTPUT = Path("services/rag-api/model-onnx")


def export_model(model_name: str, output_dir: Path) -> None:
    try:
        from optimum.exporters.onnx import main_export
    except ImportError:
        logger.error(
            "Missing dependency: optimum[exporters]\n"
            "Install with: uv pip install optimum[exporters] sentence-transformers"
        )
        raise SystemExit(1)

    if output_dir.exists():
        logger.info(f"Removing existing output directory: {output_dir}")
        shutil.rmtree(output_dir)

    logger.info(f"Exporting '{model_name}' to ONNX format → {output_dir}")
    main_export(
        model_name_or_path=model_name,
        output=output_dir,
        task="feature-extraction",
    )

    # Copy tokenizer files that optimum may not export
    # sentence-transformers models need tokenizer.json for the fast tokenizer
    try:
        from transformers import AutoTokenizer

        tokenizer = AutoTokenizer.from_pretrained(model_name)
        tokenizer.save_pretrained(output_dir)
        logger.info("Tokenizer files saved")
    except Exception as e:
        logger.warning(f"Could not save tokenizer files: {e}")

    # Remove unnecessary files that bloat the directory
    for pattern in ["*.bin", "*.safetensors", "*.pt"]:
        for f in output_dir.glob(pattern):
            f.unlink()
            logger.info(f"Removed unnecessary file: {f.name}")

    # Summary
    total_size = sum(f.stat().st_size for f in output_dir.rglob("*") if f.is_file())
    logger.info(f"Export complete: {total_size / 1024 / 1024:.1f} MB in {output_dir}")
    for f in sorted(output_dir.iterdir()):
        if f.is_file():
            logger.info(f"  {f.name}: {f.stat().st_size / 1024:.0f} KB")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Export embedding model to ONNX format"
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"HuggingFace model name (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Output directory (default: {DEFAULT_OUTPUT})",
    )
    args = parser.parse_args()

    export_model(args.model, args.output)


if __name__ == "__main__":
    main()
