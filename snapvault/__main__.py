import argparse
import sys
from pathlib import Path

import yaml

from snapvault.capture import client_info, create_capture
from snapvault.processor import describe, log_text, process
from snapvault.publish import publish
from snapvault.save import save
from snapvault.update import update


def report_errors(command, *args):
    """Run command and print a configuration error as one line instead of a traceback."""
    try:
        return int(bool(command(*args)))
    except (OSError, TypeError, ValueError, yaml.YAMLError) as exc:
        print(f"Could not process captures: {log_text(' '.join(describe(exc).split()))}")
        return 1


def main():
    parser = argparse.ArgumentParser(prog="snapvault")
    parser.add_argument("--version", action="version",
                        version=f"snapvault {client_info()['version']}")
    commands = parser.add_subparsers(dest="command", required=True)
    saving = commands.add_parser("save", help="save a link as a Markdown note in a folder")
    saving.add_argument("url", help="'snapvault URL' is short for 'snapvault save URL'")
    saving.add_argument("--to", metavar="FOLDER", type=Path, default=Path("."),
                        help="folder for the note; the current folder by default")
    saving.add_argument("--print", dest="to_stdout", action="store_true",
                        help="print the note instead of writing a file")
    command = commands.add_parser("process")
    command.add_argument("--repo-root", type=Path, default=Path("."))
    command.add_argument("--dry-run", action="store_true")
    publishing = commands.add_parser("publish")
    publishing.add_argument("branch")
    creating = commands.add_parser("new", help="create a READY capture in the inbox")
    source = creating.add_mutually_exclusive_group(required=True)
    source.add_argument("--url")
    source.add_argument("--text")
    creating.add_argument("--title", help="stored as the capture's note")
    creating.add_argument("--repo-root", type=Path, default=Path("."))
    updating = commands.add_parser("update", help="move this repository to a snapvault release")
    updating.add_argument("--to", metavar="VERSION", help="release to use; the latest by default")
    updating.add_argument("--apply", action="store_true", help="write and commit the changes")
    updating.add_argument("--overwrite", action="store_true",
                          help="also replace processor files that you edited")
    updating.add_argument("--repo-root", type=Path, default=Path("."))
    arguments = sys.argv[1:]
    if arguments and arguments[0].lower().startswith(("http://", "https://")):
        arguments.insert(0, "save")
    args = parser.parse_args(arguments)
    if args.command == "save":
        try:
            return save(args.url, args.to, args.to_stdout)
        except (OSError, ValueError) as exc:
            print(f"Could not save the link: {log_text(exc)}", file=sys.stderr)
            return 1
    if args.command == "publish":
        return report_errors(publish, args.branch)
    if args.command == "update":
        try:
            return update(args.repo_root, args.to, args.apply, args.overwrite)
        except (OSError, TypeError, ValueError, yaml.YAMLError) as exc:
            print(f"Could not update: {log_text(' '.join(describe(exc).split()))}")
            return 1
    if args.command == "new":
        try:
            folder = create_capture(args.repo_root, args.url, args.text, args.title)
        except (OSError, ValueError) as exc:
            print(f"Could not create capture: {exc}")
            return 1
        print(folder)
        return 0
    return report_errors(process, args.repo_root, args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
