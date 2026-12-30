#!/usr/bin/env python3
"""Inspect evaluation datasets or preview an upload/metrics sync without egress.

Remote mutations are disabled until a separate, approved workflow provides a
reviewed synthetic-only manifest and operation-scoped authorization. No local
dataset contents are read or transmitted during preview.
"""

import argparse
import json
import os
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path


class ServiceType(str, Enum):
    COHERENCE = "coherence"
    EXTRACTION = "extraction"
    RETRIEVAL = "retrieval"


class LangSmithDatasetManager:
    """Read-only remote access after an explicit CLI opt-in."""

    def __init__(self, api_key: str | None = None):
        from langsmith import Client

        key = api_key or os.getenv("LANGSMITH_API_KEY")
        if not key:
            raise ValueError("LANGSMITH_API_KEY is required for remote reads")
        self.client = Client(api_key=key)

    def list_datasets(self) -> list[dict]:
        """List all C2PRO evaluation datasets in LangSmith."""
        datasets = []
        for ds in self.client.list_datasets():
            if ds.name.startswith("c2pro_"):
                datasets.append({
                    "id": str(ds.id),
                    "name": ds.name,
                    "description": ds.description,
                    "created_at": ds.created_at.isoformat() if ds.created_at else None,
                    "example_count": ds.example_count,
                })
        return datasets

    def get_dataset_examples(self, dataset_name: str) -> list[dict]:
        """
        Retrieve all examples from a dataset for local evaluation.

        Returns:
            List of examples with inputs, outputs, and metadata
        """
        examples = []
        for example in self.client.list_examples(dataset_name=dataset_name):
            if example.metadata and example.metadata.get("is_version_info"):
                continue  # Skip version info

            examples.append({
                "id": str(example.id),
                "example_id": example.metadata.get("example_id") if example.metadata else None,
                "inputs": dict(example.inputs) if example.inputs else {},
                "outputs": dict(example.outputs) if example.outputs else {},
                "metadata": dict(example.metadata) if example.metadata else {},
            })

        return examples


def print_datasets(datasets: list[dict]) -> None:
    """Pretty print dataset list."""
    if not datasets:
        print("No C2PRO datasets found in LangSmith.")
        return

    print(f"\n{'='*70}")
    print("C2PRO Evaluation Datasets in LangSmith")
    print(f"{'='*70}")

    for ds in datasets:
        print(f"\n  {ds['name']}")
        print(f"    ID: {ds['id']}")
        print(f"    Description: {ds.get('description', 'N/A')}")
        print(f"    Examples: {ds.get('example_count', 'N/A')}")
        print(f"    Created: {ds.get('created_at', 'N/A')}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read or preview LangSmith dataset operations")
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_parser = subparsers.add_parser("list", help="List remote datasets")
    list_parser.add_argument("--remote-read", action="store_true", help="Allow a remote read")

    upload_parser = subparsers.add_parser("upload", help="Preview a dataset upload (offline)")
    upload_parser.add_argument("--service", choices=[service.value for service in ServiceType], required=True)
    upload_parser.add_argument("--version", default="1.0.0")
    upload_parser.add_argument("--path", type=Path, help="Proposed source path; not read in preview")

    sync_parser = subparsers.add_parser("sync-metrics", help="Preview a metrics sync (offline)")
    sync_parser.add_argument("--dataset", required=True)

    run_parser = subparsers.add_parser("create-run", help="Suggest a local run name (offline)")
    run_parser.add_argument("--dataset", required=True)
    run_parser.add_argument("--model", required=True)
    run_parser.add_argument("--name")

    download_parser = subparsers.add_parser("download", help="Download remote examples")
    download_parser.add_argument("--dataset", required=True)
    download_parser.add_argument("--output", type=Path, required=True)
    download_parser.add_argument("--remote-read", action="store_true", help="Allow a remote read")

    args = parser.parse_args(argv)
    if args.command in {"upload", "sync-metrics"}:
        print(f"Dry run: {args.command}. No files read or remote changes made.")
        print("Remote mutations are disabled pending a governed synthetic-only workflow.")
        return 0

    if args.command == "create-run":
        timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        run_name = args.name or f"eval_{args.dataset}_{args.model}_{timestamp}"
        print(f"Suggested local run name: {run_name}. No remote run created.")
        return 0

    if not args.remote_read:
        parser.error("remote reads require explicit --remote-read")

    try:
        manager = LangSmithDatasetManager()
        if args.command == "list":
            print_datasets(manager.list_datasets())
        else:
            examples = manager.get_dataset_examples(args.dataset)
            with args.output.open("w", encoding="utf-8") as output:
                json.dump(examples, output, indent=2, ensure_ascii=False)
        return 0
    except Exception:  # noqa: BLE001 - keep provider diagnostics out of the CLI
        # SDK diagnostics can contain addresses, request details or credential metadata.
        parser.exit(1, "Remote dataset read failed.\n")


if __name__ == "__main__":
    raise SystemExit(main())
