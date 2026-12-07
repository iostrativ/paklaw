"""Acquire, extract, and index official federal and Punjab legal documents.

Usage:
  python -m services.ingestion.cli discover [--limit N]
  python -m services.ingestion.cli download [--limit N]
  python -m services.ingestion.cli extract
  python -m services.ingestion.cli index [--all-eligible] [--dry-run] [--refresh-changed]
  python -m services.ingestion.cli download-punjab [--limit N]
  python -m services.ingestion.cli extract-punjab [--limit N]
  python -m services.ingestion.cli index-punjab [--dry-run] [--limit N]
  python -m services.ingestion.cli index-balochistan [--dry-run] [--limit N]
  python -m services.ingestion.cli index-amendments [--dry-run]
  python -m services.ingestion.cli index-publications [--dry-run]
"""

import argparse
import sys
from pathlib import Path

from services.ingestion.pakistancode import download as download_pakistancode
from services.ingestion.pakistancode import discover as discover_pakistancode
from services.ingestion.pakistancode_extraction import extract_pakistancode_pdfs
from services.ingestion.punjabcode import download as download_punjabcode
from services.ingestion.index_national_assembly import (
    index_national_assembly_amendments,
    index_national_assembly_publications,
)
from services.ingestion.index_pakistancode import index_pakistancode
from services.ingestion.index_punjabcode import index_punjabcode
from services.ingestion.index_balochistan import index_balochistan
from services.ingestion.balochistan_title_resolution import resolve_titles


def main():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(errors="replace")

    parser = argparse.ArgumentParser(description="PakRights federal and provincial legal-source ingestion CLI")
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
    punjab_parser = subparsers.add_parser(
        "download-punjab",
        help="Download Punjab Code laws and all official PDFs linked from their detail pages",
    )
    punjab_parser.add_argument("--limit", type=int, help="Process only the first N listed laws")
    punjab_parser.add_argument(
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
    extract_punjab_parser = subparsers.add_parser(
        "extract-punjab",
        help="Extract and quality-check Punjab Code PDFs into their own staging directory",
    )
    extract_punjab_parser.add_argument("--limit", type=int, help="Process only the first N PDFs")
    index_parser = subparsers.add_parser(
        "index",
        help="Index the planned Tier 1 and oil-and-gas legal texts",
    )
    index_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List eligible statutes and parsed section/chunk counts without embedding or database writes",
    )
    index_punjab_parser = subparsers.add_parser(
        "index-punjab",
        help="Index eligible Punjab Code laws with Punjab territorial scope",
    )
    index_punjab_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List eligible statutes and parsed provision/chunk counts without embedding or database writes",
    )
    index_punjab_parser.add_argument("--limit", type=int, help="Process only the first N eligible PDFs")
    index_balochistan_parser = subparsers.add_parser(
        "index-balochistan",
        help="Index eligible Balochistan Code laws with Balochistan territorial scope",
    )
    index_balochistan_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List eligible statutes and parsed provision/chunk counts without embedding or database writes",
    )
    index_balochistan_parser.add_argument("--limit", type=int, help="Process only the first N eligible PDFs")
    title_resolve_parser = subparsers.add_parser(
        "resolve-balochistan-titles",
        help="Fuzzy-resolve REVIEW_REQUIRED Balochistan titles to MATCHED so the indexer can pick them up",
    )
    title_resolve_parser.add_argument(
        "--apply",
        action="store_true",
        help="Write promoted MATCHED rows to the extraction manifest (default is a dry run)",
    )
    title_resolve_parser.add_argument(
        "--limit", type=int, help="Review only the first N REVIEW_REQUIRED records"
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
    publication_parser = subparsers.add_parser(
        "index-publications",
        help="Index reviewed National Assembly rules and consolidated publications",
    )
    publication_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List verified publication provisions and chunk counts without embedding or database writes",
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
    elif args.command == "download-punjab":
        counts = download_punjabcode(limit=args.limit, delay=args.delay)
        print(
            "Punjab Code acquisition: "
            f"{counts['discovered']} listed, {counts['downloaded']} newly downloaded, "
            f"{counts['already_present']} already present, "
            f"{counts['subordinate_discovered']} subordinate links found "
            f"({counts['subordinate_downloaded']} new, "
            f"{counts['subordinate_already_present']} already present), "
            f"{counts['failed']} failed, {counts['blocked']} blocked, "
            f"{counts['rejected']} rejected."
        )
        print("Files: data/raw/punjabcode/; manifests: data/manifests/")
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
    elif args.command == "extract-punjab":
        counts = extract_pakistancode_pdfs(
            raw_dir=Path("data/raw/punjabcode"),
            output_dir=Path("data/extracted/punjabcode"),
            limit=args.limit,
        )
        print(
            "Punjab Code extraction: "
            f"{counts['processed']} processed, "
            f"{counts['text_ready']} TEXT_READY, "
            f"{counts['ocr_required']} OCR_REQUIRED / NOT_INDEXED, "
            f"{counts['repealed_notice']} REPEALED_NOTICE / NOT_INDEXED, "
            f"{counts['title_review']} title matches requiring review, "
            f"{counts['failed']} failed, "
            f"{counts['missing_metadata']} missing manifest metadata."
        )
        print("Staged text: data/extracted/punjabcode/")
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
    elif args.command == "index-punjab":
        counts = index_punjabcode(dry_run=args.dry_run, limit=args.limit)
        if not args.dry_run:
            print(
                "Punjab Code indexing: "
                f"{counts['indexed']} indexed, {counts['already_indexed']} already indexed; "
                f"{counts['provisions']} provisions and {counts['chunks']} chunks selected; "
                f"{counts['parse_review_required']} require parser review."
            )
    elif args.command == "index-balochistan":
        counts = index_balochistan(dry_run=args.dry_run, limit=args.limit)
        if not args.dry_run:
            print(
                "Balochistan Code indexing: "
                f"{counts['indexed']} indexed, {counts['already_indexed']} already indexed; "
                f"{counts['provisions']} provisions and {counts['chunks']} chunks selected; "
                f"{counts['parse_review_required']} require parser review."
            )
    elif args.command == "resolve-balochistan-titles":
        resolve_titles(apply=args.apply, limit=args.limit)
    elif args.command == "index-amendments":
        counts = index_national_assembly_amendments(dry_run=args.dry_run)
        if not args.dry_run:
            print(
                "National Assembly amendment indexing: "
                f"{counts['indexed']} indexed, "
                f"{counts['already_indexed']} already indexed; "
                f"{counts['provisions']} clauses and {counts['chunks']} chunks selected."
            )
    elif args.command == "index-publications":
        counts = index_national_assembly_publications(dry_run=args.dry_run)
        if not args.dry_run:
            print(
                "National Assembly publication indexing: "
                f"{counts['indexed']} indexed, "
                f"{counts['already_indexed']} already indexed; "
                f"{counts['provisions']} provisions and {counts['chunks']} chunks selected."
            )


if __name__ == "__main__":
    main()
