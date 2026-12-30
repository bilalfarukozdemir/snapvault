import argparse
import sys
from pathlib import Path

import yaml

from snapvault.capture import client_info, create_capture
from snapvault.processor import describe, log_text, process
from snapvault.publish import publish
from snapvault.save import save, save_json
from snapvault.update import update


def report_errors(command, *args):
    """Run command and print a configuration error as one line instead of a traceback."""
    try:
        return int(bool(command(*args)))
    except (OSError, TypeError, ValueError, yaml.YAMLError) as exc:
        print(f"Could not process captures: {log_text(' '.join(describe(exc).split()))}")
        return 1


def serve(folder):
    """Run the MCP server. Its package is optional, so it is imported only here."""
    try:
        from snapvault.mcp_server import create_server
    except ModuleNotFoundError as exc:
        if (exc.name or "").partition(".")[0] != "mcp":
            raise
        print("Could not start: the MCP server needs an extra package. Install it with "
              "pipx install --force 'snapvault[mcp,youtube]'", file=sys.stderr)
        return 1
    try:
        server = create_server(folder)
    except (OSError, ValueError) as exc:
        print(f"Could not start: {log_text(exc)}", file=sys.stderr)
        return 1
    server.run()
    return 0


def main():
    parser = argparse.ArgumentParser(prog="snapvault")
    parser.add_argument("--version", action="version",
                        version=f"snapvault {client_info()['version']}")
    commands = parser.add_subparsers(dest="command", required=True)
    saving = commands.add_parser("save", help="save a link as a Markdown note in a folder")
    saving.add_argument("urls", metavar="URL", nargs="+",
                        help="'snapvault URL' is short for 'snapvault save URL'")
    saving.add_argument("--to", metavar="FOLDER", type=Path,
                        help="folder for the notes; the current folder by default")
    saving.add_argument("--print", dest="to_stdout", action="store_true",
                        help="print the notes instead of writing files")
    saving.add_argument("--json", dest="as_json", action="store_true",
                        help="print one JSON object for each note instead of writing files")
    saving.add_argument("--title", metavar="TITLE",
                        help="use this title for the note and its file name (one link only)")
    saving.add_argument("--readme", action="store_true",
                        help="add the GitHub repository README after the description")
    serving = commands.add_parser("mcp", help="let AI agents read and save links")
    serving.add_argument("--to", metavar="FOLDER", type=Path,
                         help="folder where agents may save notes; without it they only read")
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
        if args.as_json and (args.to is not None or args.to_stdout):
            print("Could not save: --json cannot be used with --to or --print", file=sys.stderr)
            return 1
        if args.title is not None and len(args.urls) > 1:
            print("Could not save: --title can only be used with one link", file=sys.stderr)
            return 1
        folder = args.to if args.to is not None else Path(".")
        failed = False
        for url in args.urls:
            try:
                if args.as_json:
                    save_json(url, title=args.title, readme=args.readme)
                else:
                    save(url, folder, args.to_stdout, title=args.title, readme=args.readme)
            except (OSError, ValueError) as exc:
                link = "the link" if len(args.urls) == 1 else log_text(url)
                print(f"Could not save {link}: {log_text(exc)}", file=sys.stderr)
                failed = True
        return int(failed)
    if args.command == "mcp":
        return serve(args.to)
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
