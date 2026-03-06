#!/usr/bin/env python3
"""
Export all chunks (including embeddings) from an OpenSearch index to JSONL.

Usage:
    uv run python scripts/rag_export_opensearch.py \
        --host localhost --port 9200 --output artifacts/rag-chunks.jsonl
"""

import argparse
import json
import logging
import sys
from pathlib import Path

from opensearchpy import OpenSearch

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def export_index(
    host: str, port: int, index: str, output: Path, batch_size: int = 1000
) -> int:
    client = OpenSearch(
        hosts=[{"host": host, "port": port}],
        http_compress=True,
        use_ssl=False,
        verify_certs=False,
        timeout=120,
    )

    if not client.indices.exists(index=index):
        logger.error(f"Index '{index}' does not exist")
        sys.exit(1)

    stats = client.indices.stats(index=index)
    doc_count = stats["indices"][index]["total"]["docs"]["count"]
    logger.info(f"Index '{index}' has {doc_count:,} documents — starting scroll export")

    output.parent.mkdir(parents=True, exist_ok=True)

    # Initial scroll request
    resp = client.search(
        index=index,
        body={"size": batch_size, "query": {"match_all": {}}},
        scroll="5m",
    )

    scroll_id = resp["_scroll_id"]
    hits = resp["hits"]["hits"]
    total_exported = 0

    with open(output, "w") as f:
        while hits:
            for hit in hits:
                doc = {"_id": hit["_id"], **hit["_source"]}
                f.write(json.dumps(doc, default=str) + "\n")
            total_exported += len(hits)
            logger.info(f"Exported {total_exported:,} / {doc_count:,}")

            resp = client.scroll(scroll_id=scroll_id, scroll="5m")
            scroll_id = resp["_scroll_id"]
            hits = resp["hits"]["hits"]

    # Clean up scroll
    try:
        client.clear_scroll(scroll_id=scroll_id)
    except Exception:
        pass

    logger.info(f"Export complete: {total_exported:,} documents -> {output}")
    return total_exported


def main() -> None:
    parser = argparse.ArgumentParser(description="Export OpenSearch index to JSONL")
    parser.add_argument("--host", default="localhost", help="OpenSearch host")
    parser.add_argument("--port", type=int, default=9200, help="OpenSearch port")
    parser.add_argument("--index", default="ibmi-docs", help="Index name")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("artifacts/rag-chunks.jsonl"),
        help="Output JSONL path",
    )
    parser.add_argument(
        "--batch-size", type=int, default=1000, help="Scroll batch size"
    )
    args = parser.parse_args()

    export_index(args.host, args.port, args.index, args.output, args.batch_size)


if __name__ == "__main__":
    main()
