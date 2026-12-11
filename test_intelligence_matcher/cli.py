"""Command-line interface of the Test Intelligence Matcher."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import PRODUCT_NAME, __version__
from .common import JsonReadError, read_json, sha256_file
from .config import ProfileError, load_profile
from .discovery import discover, read_external_skip_list
from .durability import atomic_write_json
from .evaluation import evaluate_run
from .inventory import check_requirements, check_tests
from .run import EXIT_FAILURE, EXIT_OK, dry_run_retrieval, execute_run, regenerate_report, run_status


def _ids(value: str | None) -> list[str] | None:
    return [v.strip() for v in value.split(",") if v.strip()] if value else None


def _validate(path: str, checker, label: str) -> int:
    try:
        data = read_json(Path(path))
    except JsonReadError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return EXIT_FAILURE
    errors, items, _ = checker(data)
    if errors:
        print(f"FAIL {label}: {len(errors)} error(s)", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return EXIT_FAILURE
    print(f"OK {label}: {len(items)} matcher-eligible records")
    return EXIT_OK


BATCH_COMMANDS = ("read-scope", "plan-test-batches", "test-batches", "check-test-batch",
                  "check-dependency-notes", "assemble-tests")


def _batch_command(args, profile) -> int:
    from . import batches
    from .scope import ReadScope

    try:
        if args.command == "read-scope":
            scope = ReadScope(profile)
            if not args.paths:
                print(f"corpus: {scope.corpus}")
                for name, root in sorted(scope.roots.items()):
                    print(f"dependency @{name}: {root}{'' if root.exists() else ' (missing)'}")
                print("denied patterns: " + ", ".join(scope.patterns))
                return EXIT_OK
            worst = EXIT_OK
            for path in args.paths:
                decision = scope.classify(path)
                facts = ""
                checked = decision.path
                if checked is not None and checked.is_file():
                    # What a dependency note needs: the file's SHA-256 and its line count.
                    lines = len(checked.read_text(encoding="utf-8", errors="replace").splitlines())
                    facts = f"\tsha256={sha256_file(checked)}\tlines={lines}"
                print(f"{decision.kind}\t{decision.reference or '-'}\t{decision.reason}\t{path}{facts}")
                if not decision.allowed:
                    worst = EXIT_FAILURE
            return worst
        if args.command == "plan-test-batches":
            manifest, resumed = batches.create_or_resume(
                profile, Path(args.run_dir), Path(args.discovery), Path(args.list_json),
                Path(args.instructions) if args.instructions else None, args.batch_size)
            rows = batches.batch_status(profile, Path(args.run_dir) / "manifest.json")
            done = sum(status == "complete" for _, status in rows)
            print(f"{'resumed' if resumed else 'planned'} {len(rows)} batch(es) for "
                  f"{len(manifest['stableIds'])} test(s); complete {done}, to do {len(rows) - done}")
            for batch_id, status in rows:
                print(f"{batch_id}\t{status}")
            return EXIT_OK
        if args.command == "test-batches":
            rows = batches.batch_status(profile, Path(args.manifest))
            for batch_id, status in rows:
                print(f"{batch_id}\t{status}")
            done = sum(status == "complete" for _, status in rows)
            print(f"{done} of {len(rows)} batch(es) complete")
            return EXIT_OK
        if args.command == "check-test-batch":
            errors = batches.check_batch(profile, Path(args.manifest), args.batch)
        elif args.command == "check-dependency-notes":
            scope = ReadScope(profile)
            errors = [f"{Path(n).name}: {e}" for n in args.notes for e in batches.check_notes(scope, Path(n))]
        else:
            inventory = batches.assemble(profile, Path(args.manifest), Path(args.out))
            print(f"assembled {len(inventory['tests'])} test(s) in discovery order; validation OK")
            return EXIT_OK
    except batches.BatchError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return EXIT_FAILURE
    if errors:
        print(f"FAIL {len(errors)} error(s)", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return EXIT_FAILURE
    print("OK")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="test-intelligence-matcher", description=PRODUCT_NAME)
    parser.add_argument("--version", action="version", version=f"{PRODUCT_NAME} {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("validate-requirements", help="Check a requirements inventory against its contract")
    p.add_argument("inventory")
    p = sub.add_parser("validate-tests", help="Check a test inventory against its contract")
    p.add_argument("inventory")

    p = sub.add_parser("discover-tests", help="Build a discovery manifest from Playwright list JSON")
    p.add_argument("--profile", required=True)
    p.add_argument("--list-json", required=True, help="Output of: npx playwright test --list --reporter=json")
    p.add_argument("--out", required=True)

    p = sub.add_parser("read-scope", help="Show the Test Inventory read scope, or classify paths against it")
    p.add_argument("--profile", required=True)
    p.add_argument("paths", nargs="*", help="Paths to classify (corpus, dependency, denied or outside)")

    p = sub.add_parser("plan-test-batches", help="FULL Test Inventory: create or resume the batch manifest")
    p.add_argument("--profile", required=True)
    p.add_argument("--discovery", required=True, help="discovery.json written by discover-tests")
    p.add_argument("--list-json", required=True, help="list.json that discovery.json was built from")
    p.add_argument("--run-dir", required=True, help="Run folder, e.g. runtime/test-inventory/full-run")
    p.add_argument("--batch-size", type=int, default=15)
    p.add_argument("--instructions", help="Instruction file to hash (default: agents/test-inventory.agent.md)")

    p = sub.add_parser("test-batches", help="FULL Test Inventory: status of every batch (from the batch files)")
    p.add_argument("--profile", required=True)
    p.add_argument("--manifest", required=True)

    p = sub.add_parser("test-batch", help="FULL Test Inventory: the brief of one batch (files, IDs, outputs)")
    p.add_argument("--profile", help="include the batch's discovery records (fields to copy, state hints)")
    p.add_argument("--manifest", required=True)
    p.add_argument("--batch", required=True)

    p = sub.add_parser("check-test-batch", help="FULL Test Inventory: check one batch file and its notes")
    p.add_argument("--profile", required=True)
    p.add_argument("--manifest", required=True)
    p.add_argument("--batch", required=True)

    p = sub.add_parser("check-dependency-notes", help="Check dependency notes against the current source")
    p.add_argument("--profile", required=True)
    p.add_argument("notes", nargs="+")

    p = sub.add_parser("assemble-tests", help="FULL Test Inventory: assemble checked batches in discovery order")
    p.add_argument("--profile", required=True)
    p.add_argument("--manifest", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("retrieve", help="Dry run: BM25 rankings and request digests, no adjudication")
    p.add_argument("--profile", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--requirements", help="Comma-separated requirement stable IDs")

    p = sub.add_parser("run", help="Adjudicate requirements and write a durable, resumable run")
    p.add_argument("--profile", required=True)
    p.add_argument("--run-name", required=True)
    p.add_argument("--resume", action="store_true", help="Continue an existing run with identical identity")
    p.add_argument("--retry-interrupted", action="store_true",
                   help="Authorize resending requests whose outcome is unknown (may be billed again)")
    p.add_argument("--max-new", type=int, help="Maximum number of adjudicator calls in this invocation")
    p.add_argument("--requirements", help="Comma-separated requirement stable IDs (part of run identity)")
    p.add_argument("--live", action="store_true",
                   help="Authorize a live adapter to send requests to its external, possibly billed service")

    p = sub.add_parser("pending", help="Agent adapter: list prompts awaiting a response (requirement ID, file)")
    p.add_argument("--profile", required=True)
    p.add_argument("--run-name", required=True)
    p.add_argument("--json", action="store_true", help="Print a JSON list of {requirementId, prompt}")

    p = sub.add_parser("submit", help="Agent adapter: store the JSON answer to one prompt (final once stored)")
    p.add_argument("--profile", required=True)
    p.add_argument("--run-name", required=True)
    p.add_argument("--requirement", required=True, help="Requirement stable ID, as listed by `pending`")
    p.add_argument("--response", required=True, help="File holding only the JSON response object")
    p.add_argument("--agent", help="Optional self-reported label of the answering agent and model")

    p = sub.add_parser("status", help="Show the state of a run")
    p.add_argument("--profile", required=True)
    p.add_argument("--run-name", required=True)

    p = sub.add_parser("report", help="Re-render report.json and report.md for a run")
    p.add_argument("--profile", required=True)
    p.add_argument("--run-name", required=True)

    p = sub.add_parser("evaluate", help="Compare a run with human-approved expected verdicts (sends nothing)")
    p.add_argument("--profile", required=True)
    p.add_argument("--run-name", required=True)
    p.add_argument("--expected", required=True, help="Approved expected-verdicts file")
    p.add_argument("--golden-labels", help="Optional approved golden labels, for candidate agreement (post hoc)")
    for name, label in (("input", "input"), ("output", "output"), ("cache-write", "cache write"),
                        ("cache-read", "cache read")):
        p.add_argument(f"--{name}-price-per-mtok", type=float, help=f"USD per million {label} tokens")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "validate-requirements":
        return _validate(args.inventory, check_requirements, "requirements inventory")
    if args.command == "validate-tests":
        return _validate(args.inventory, check_tests, "test inventory")
    if args.command == "test-batch":
        from . import batches

        try:
            profile = load_profile(Path(args.profile)) if args.profile else None
            print(batches.batch_brief(batches.load_manifest(Path(args.manifest)), args.batch, profile))
        except (batches.BatchError, ProfileError) as exc:
            print(f"FAIL {exc}", file=sys.stderr)
            return EXIT_FAILURE
        return EXIT_OK
    try:
        profile = load_profile(args.profile)
    except ProfileError as exc:
        print(f"profile error: {exc}", file=sys.stderr)
        return EXIT_FAILURE

    if args.command == "discover-tests":
        try:
            data = read_json(Path(args.list_json))
            skips = read_external_skip_list(profile.tests.external_skip_list)
        except (JsonReadError, OSError) as exc:
            print(f"input error: {exc}", file=sys.stderr)
            return EXIT_FAILURE
        manifest = discover(
            data, non_product_projects=profile.tests.non_product_projects,
            excluded_paths=profile.tests.excluded_paths, external_skips=skips,
            source_sha256=sha256_file(Path(args.list_json)), included_paths=profile.tests.included_paths,
        )
        atomic_write_json(Path(args.out), manifest)
        c, sc = manifest["counts"], manifest["scope"]
        print(f"discovered {c['discovered']} tests ({c['product']} product, {c['nonProduct']} non-product, "
              f"{c['excluded']} excluded), {len(manifest['issues'])} issue(s)")
        print(f"scope: {sc['specFiles']} spec file(s) kept; not included: {sc['specFilesNotIncluded']} file(s), "
              f"{sc['testsNotIncluded']} test(s); excluded by pattern: {sc['specFilesExcludedByPattern']} "
              f"file(s), {sc['testsExcludedByPattern']} test(s)")
        for issue in manifest["issues"]:
            print(f"  - {issue}", file=sys.stderr)
        return EXIT_FAILURE if manifest["issues"] else EXIT_OK

    if args.command in BATCH_COMMANDS:
        return _batch_command(args, profile)

    if args.command == "retrieve":
        outcome = dry_run_retrieval(profile, Path(args.out), _ids(args.requirements))
    elif args.command == "run":
        outcome = execute_run(
            profile, run_name=args.run_name, resume=args.resume, retry_interrupted=args.retry_interrupted,
            max_new=args.max_new, requirement_ids=_ids(args.requirements), live=args.live,
        )
    elif args.command == "evaluate":
        prices = {key: value for key, value in (
            ("input", args.input_price_per_mtok), ("output", args.output_price_per_mtok),
            ("cacheWrite", args.cache_write_price_per_mtok), ("cacheRead", args.cache_read_price_per_mtok),
        ) if value is not None}
        outcome = evaluate_run(profile, args.run_name, Path(args.expected),
                               golden_path=Path(args.golden_labels) if args.golden_labels else None,
                               prices=prices or None)
    elif args.command in ("pending", "submit"):
        from . import agent_exchange

        if args.command == "pending":
            outcome = agent_exchange.list_pending(profile, args.run_name, as_json=args.json)
        else:
            outcome = agent_exchange.submit_response(profile, args.run_name, args.requirement,
                                                     Path(args.response), args.agent)
    elif args.command == "status":
        outcome = run_status(profile, args.run_name)
    else:
        outcome = regenerate_report(profile, args.run_name)
    stream = sys.stdout if outcome.exit_code != EXIT_FAILURE else sys.stderr
    print(outcome.message, file=stream)
    return outcome.exit_code


if __name__ == "__main__":
    sys.exit(main())
