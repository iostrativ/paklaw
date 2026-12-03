"""Discover and download official Pakistan Code law documents.

Usage:
  python -m services.ingestion.cli discover [--limit N]
  python -m services.ingestion.cli download [--limit N]
  python -m services.ingestion.cli extract
  python -m services.ingestion.cli index [--all-eligible] [--dry-run] [--refresh-changed]
"""

import argparse
import sys

from services.ingestion.pakistancode import download as download_pakistancode
from services.ingestion.pakistancode import discover as discover_pakistancode
from services.ingestion.pakistancode_extraction import extract_pakistancode_pdfs
from services.ingestion.index_national_assembly import index_national_assembly_amendments
from services.ingestion.index_pakistancode import index_pakistancode


def main():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(errors="replace")

    parser = argparse.ArgumentParser(description="Pakistan Code document acquisition CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    for command, help_text in (
        ("discover", "Discover law detail pages from the official Pakistan Code listing"),
        ("download", "Download official Pakistan Code law pages and linked PDFs"),
    ):
        command_parser = subparsers.add_parser(command, help=help_text)
        command_parser.add_argument("--limit", type=int, help="Process only the first N listed laws")
        command_parser.add_argument(
            "--delay",
            type=float,
            default=1.0,
            help="Minimum seconds between requests (cannot be less than 1.0)",
        )
    extract_parser = subparsers.add_parser(
        "extract",
        help="Extract and quality-check Pakistan Code PDFs into a staging directory",
    )
    extract_parser.add_argument("--limit", type=int, help="Process only the first N PDFs")
    index_parser = subparsers.add_parser(
        "index",
        help="Index the planned Tier 1 and oil-and-gas legal texts",
    )
    index_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List eligible statutes and parsed section/chunk counts without embedding or database writes",
    )
    index_parser.add_argument(
        "--all-eligible",
        action="store_true",
        help="Index every checksum-verified TEXT_READY Pakistan Code PDF, not only the curated targets",
    )
    index_parser.add_argument(
        "--refresh-changed",
        action="store_true",
        help="Re-embed and transactionally replace indexed provisions that differ from current parser output",
    )
    amendment_parser = subparsers.add_parser(
        "index-amendments",
        help="Index separately acquired National Assembly Gazette amendment instruments",
    )
    amendment_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List verified amendment clauses and chunk counts without embedding or database writes",
    )

    args = parser.parse_args()
    if args.command == "discover":
        entries = discover_pakistancode(limit=args.limit, delay=args.delay)
        print(f"Discovered {len(entries)} law detail pages.")
        print("Source records appended to data/manifests/sources.jsonl")
    elif args.command == "download":
        counts = download_pakistancode(limit=args.limit, delay=args.delay)
        print(
            "Pakistan Code acquisition: "
            f"{counts['discovered']} listed, {counts['downloaded']} newly downloaded, "
            f"{counts['already_present']} already present, "
            f"{counts['failed']} failed, {counts['blocked']} blocked, "
            f"{counts['rejected']} rejected."
        )
        print("Files: data/raw/pakistancode/; manifests: data/manifests/")
        if counts["failed"] or counts["blocked"] or counts["rejected"]:
            raise SystemExit(1)
    elif args.command == "extract":
        counts = extract_pakistancode_pdfs(limit=args.limit)
        print(
            "Pakistan Code extraction: "
            f"{counts['processed']} processed, "
            f"{counts['text_ready']} TEXT_READY, "
            f"{counts['ocr_required']} OCR_REQUIRED / NOT_INDEXED, "
            f"{counts['repealed_notice']} REPEALED_NOTICE / NOT_INDEXED, "
            f"{counts['title_review']} title matches requiring review, "
            f"{counts['failed']} failed, "
            f"{counts['missing_metadata']} missing manifest metadata."
        )
        print("Staged text: data/extracted/pakistancode/")
        print("Quality report: data/manifests/extracted.csv")
        if counts["failed"]:
            raise SystemExit(1)
    elif args.command == "index":
        counts = index_pakistancode(
            dry_run=args.dry_run,
            all_eligible=args.all_eligible,
            refresh_changed=args.refresh_changed,
        )
        if not args.dry_run:
            print(
                "Pakistan Code indexing: "
                f"{counts['indexed']} indexed, "
                f"{counts['refreshed']} refreshed, "
                f"{counts['already_indexed']} already indexed; "
                f"{counts['provisions']} sections and {counts['chunks']} chunks selected; "
                f"{counts['repealed']} explicitly repealed titles retained as historical; "
                f"{counts['parse_review_required']} documents need parser review; "
                f"{counts['refresh_review_required']} changed sources held for manual review."
            )
    else:
        counts = index_national_assembly_amendments(dry_run=args.dry_run)
        if not args.dry_run:
            print(
                "National Assembly amendment indexing: "
                f"{counts['indexed']} indexed, "
                f"{counts['already_indexed']} already indexed; "
                f"{counts['provisions']} clauses and {counts['chunks']} chunks selected."
            )


if __name__ == "__main__":
    main()
