"""adria: guarded Jira access for the adria-bt skills.

  setup [PATH] [--set key=value ...] [--dry-run]   configure everything for a folder; asks only what it cannot infer
  status [PATH]                                    what is configured for a folder and what is missing
  context [PATH] [--json]                          who and where I am, from local files only (no network)
  auth open jira                                   open the page where the Jira API token is created
  auth set jira --from-clipboard [--email E]       check the token on the clipboard, store it, clear the clipboard
  auth set jira [--email E] [--from-claude-json]   store the Jira API token (asked for, never echoed)
  auth status                                      check the stored token
  whoami                                           the Jira account in use
  project show [PATH]                              project and module configured for a folder
  sprint active PROJECT                            the project's active sprint
  ticket get KEY                                   one ticket with its description
  ticket mine [--project KEY]                      my open tickets
  ticket create PLAN.json [--dry-run]              create tickets and their blocker links
  ticket move KEY doing|review [--dry-run]         move one of my tickets

Plan: {"module": "<name>", "sprint": <id>|"none" (optional),
       "tickets": [{"ref", "type", "summary", "description" (markdown), "blockedBy": [ref or KEY]}]}
Exit codes: 0 done, 1 usage, 2 refused (a rule was broken before any write request was sent),
            3 configuration or API error (no write request was sent, or Jira answered the write with a 4xx status),
            4 partial (a write request was sent and something failed after it, or it got no answer, an unusable one or
              a 5xx: the output lists what was written and what was sent with an unknown outcome; check Jira first).
"""
import argparse
import getpass
import json
import os
import sys

from . import adf, config, setup
from .http import ApiError, Client
from .jira import KEY_RE, Jira, Partial, Refused, check_plan_shape
from .mytime import MyTime, MyTimeError


MINE_LIMIT = 100


def _jira(dry_run=False):
    email, token = config.credentials("jira")
    return Jira(Client(config.site()["jira"]["site"], email, token), dry_run=dry_run)


def _connect(dry_run=False):
    """(Jira, MyTime) on the stored credentials; ConfigError when there are none yet."""
    jira = _jira(dry_run)
    return jira, MyTime(jira.client, config.site()["mytime"])


def _name(user):
    return (user or {}).get("displayName", "-")


def _save_protected(service, email, token):
    """Store a token, after making sure the agent is denied the credentials file."""
    how, text = setup.protect_credentials(setup.settings_path())
    print(f"credentials protection: {text}" if how != "kept" else "credentials protection: on")
    config.save_credentials(service, email, token)


def cmd_auth_set(args):
    if args.service != "jira":
        raise config.ConfigError("only jira is supported for now")
    if args.from_clipboard:
        email = args.email or config.stored_email("jira") or setup.Git().user_email()
        if not email:
            raise config.ConfigError("no email known for the account: pass --email")
        name, cleared = setup.store_token_from_clipboard(
            setup.Clipboard(), email, lambda e, t: Jira(Client(config.site()["jira"]["site"], e, t)),
            save=_save_protected)
        print(f"stored the Jira token for {name}")
        if not cleared:
            print("could not clear the clipboard: clear it yourself")
        return
    if args.from_claude_json:
        with open(os.path.expanduser("~/.claude.json"), encoding="utf-8") as f:
            env = json.load(f)["mcpServers"]["atlassian"]["env"]
        email, token = env["JIRA_USERNAME"], env["JIRA_API_TOKEN"]
    else:
        try:
            email = args.email or input("Atlassian account email: ").strip()
            token = getpass.getpass("Jira API token (hidden): ").strip()
        except EOFError:
            raise config.ConfigError("no terminal to type the token in; use: adria auth set jira --from-clipboard") from None
    try:
        me = Jira(Client(config.site()["jira"]["site"], email, token)).me()  # refuse to store a token that fails
    except ApiError as e:
        raise config.ConfigError(f"Jira refused the token (HTTP {e.status}); check it and retry") from None
    _save_protected("jira", email, token)
    print(f"stored the Jira token for {me['displayName']}")


def cmd_auth_open(args):
    if args.service != "jira":
        raise config.ConfigError("only jira is supported for now")
    print(f"opening {setup.open_token_page()}")


def cmd_setup(args):
    print(setup.run(args.path, args.set, _connect, setup.Git(), dry_run=args.dry_run).render())


def cmd_status(args):
    print(setup.status(args.path, setup.Git()))


def cmd_context(args):
    ctx = setup.context(args.path, setup.Git())
    print(json.dumps(ctx, indent=2, ensure_ascii=False) if args.json else setup.render_context(ctx))


def cmd_auth_status(args):
    print(f"jira: OK, {_jira().me()['displayName']}")


def cmd_whoami(args):
    me = _jira().me()
    print(f"{me['displayName']} ({me['accountId']})")


def cmd_project_show(args):
    cfg, name = config.resolve(config.remotes(args.path), config.projects())
    module = cfg["modules"][name]
    print(f"project {cfg['key']}, module {name}")
    print(f"  title: {module['titlePrefix']}: <summary>")
    print(f"  epic: {module['epic']}")
    print(f"  ticket types: {', '.join(cfg['ticketTypes'])}")
    print("  stages: " + ", ".join(f"{s}={cfg['stages'][s]}" for s in config.STAGES))
    print(f"  sprints: {'yes' if cfg.get('sprintField') else 'no'}")
    print(f"  language: {cfg.get('language', 'not set')}")


def cmd_sprint_active(args):
    sprint = _jira().active_sprint(config.project(args.project))
    print(f"{sprint[1]} ({sprint[0]})" if sprint else f"{args.project} does not use sprints")


def cmd_ticket_get(args):
    f = _jira().issue(args.key)["fields"]
    print(f"{args.key} [{f['issuetype']['name']}] {f['summary']}")
    print(f"status: {f['status']['name']} | assignee: {_name(f.get('assignee'))} | "
          f"parent: {(f.get('parent') or {}).get('key', '-')}")
    for link in f.get("issuelinks", []):
        if link["type"]["name"] == "Blocks":
            other = link.get("inwardIssue") or link.get("outwardIssue")
            print(f"{'blocked by' if 'inwardIssue' in link else 'blocks'}: {other['key']}")
    print()
    print(adf.to_text(f.get("description")) or "(no description)")


def cmd_ticket_mine(args):
    scope = f"project = {args.project} AND " if args.project else ""
    issues = _jira().search(f"{scope}assignee = currentUser() AND statusCategory != Done ORDER BY updated DESC",
                            ["summary", "status", "issuetype"], MINE_LIMIT)
    for i in issues:
        f = i["fields"]
        print(f"{i['key']:<11} {f['status']['name']:<13} {f['issuetype']['name']:<11} {f['summary']}")
    print(f"first {MINE_LIMIT} open tickets, most recently updated; there may be more" if len(issues) == MINE_LIMIT
          else f"{len(issues)} open ticket(s)")


def cmd_ticket_create(args):
    with open(args.plan, encoding="utf-8") as f:
        plan = json.load(f)
    check_plan_shape(plan)
    all_projects = config.projects()
    owners = [c for c in all_projects.values() if plan.get("module") in (c.get("modules") or {})]
    if len(owners) != 1:
        raise Refused(f"module {plan.get('module')!r} is configured in {len(owners)} projects, expected one")
    created = _jira(args.dry_run).create_tickets(owners[0], plan)
    print("dry run OK, nothing written" if args.dry_run else
          "created: " + ", ".join(key for _, key in created))


def cmd_ticket_move(args):
    cfg = config.project(args.key.split("-")[0])
    status = _jira(args.dry_run).move(cfg, args.key, args.stage)
    print(f"dry run OK, {args.key} would move to {status}" if args.dry_run else f"{args.key} is in {status}")


def _ticket_key(text):
    if not KEY_RE.fullmatch(text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a ticket key like ABC-123")
    return text


class _Parser(argparse.ArgumentParser):
    """Usage errors exit 1, as documented; argparse's default 2 would read as "refused"."""

    def error(self, message):
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        sys.exit(1)


def _parser():
    p = _Parser(prog="adria", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    groups = p.add_subparsers(dest="group", required=True)

    auth = groups.add_parser("auth").add_subparsers(dest="action", required=True)
    s = auth.add_parser("set")
    s.add_argument("service")
    s.add_argument("--email")
    s.add_argument("--from-claude-json", action="store_true")
    s.add_argument("--from-clipboard", action="store_true")
    s.set_defaults(run=cmd_auth_set)
    s = auth.add_parser("open")
    s.add_argument("service")
    s.set_defaults(run=cmd_auth_open)
    auth.add_parser("status").set_defaults(run=cmd_auth_status)

    groups.add_parser("whoami").set_defaults(run=cmd_whoami)

    s = groups.add_parser("setup")
    s.add_argument("path", nargs="?", default=".")
    s.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(run=cmd_setup)
    s = groups.add_parser("status")
    s.add_argument("path", nargs="?", default=".")
    s.set_defaults(run=cmd_status)

    s = groups.add_parser("context")
    s.add_argument("path", nargs="?", default=".")
    s.add_argument("--json", action="store_true")
    s.set_defaults(run=cmd_context)

    project = groups.add_parser("project").add_subparsers(dest="action", required=True)
    s = project.add_parser("show")
    s.add_argument("path", nargs="?", default=".")
    s.set_defaults(run=cmd_project_show)

    sprint = groups.add_parser("sprint").add_subparsers(dest="action", required=True)
    s = sprint.add_parser("active")
    s.add_argument("project")
    s.set_defaults(run=cmd_sprint_active)

    ticket = groups.add_parser("ticket").add_subparsers(dest="action", required=True)
    s = ticket.add_parser("get")
    s.add_argument("key", type=_ticket_key)
    s.set_defaults(run=cmd_ticket_get)
    s = ticket.add_parser("mine")
    s.add_argument("--project")
    s.set_defaults(run=cmd_ticket_mine)
    s = ticket.add_parser("create")
    s.add_argument("plan")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(run=cmd_ticket_create)
    s = ticket.add_parser("move")
    s.add_argument("key", type=_ticket_key)
    s.add_argument("stage")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(run=cmd_ticket_move)
    return p


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = _parser().parse_args(argv)
    try:
        args.run(args)
    except Refused as e:
        print("REFUSED, nothing written:\n  " + "\n  ".join(e.reasons))
        return 2
    except Partial as e:
        print("PARTIAL, some changes were written:")
        for line in e.written:
            print(f"  {line}")
        print(f"then it failed: {e.failure}")
        return 4
    except ApiError as e:
        if e.status == 401:
            print("error: Jira rejected the stored token (HTTP 401). Renew it: adria auth open jira, "
                  "then adria auth set jira --from-clipboard")
        else:
            print(f"error: {e}")
        return 3
    except (config.ConfigError, MyTimeError, OSError, KeyError, ValueError, TypeError, AttributeError, IndexError) as e:
        print(f"error: {e}")
        return 3
    return 0
