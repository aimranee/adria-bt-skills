"""adria: guarded Jira and MyTime access for the adria-bt skills.

  setup [--set language=fr|en|project] [--set detail=full|light] [--dry-run]
                                                   configure this machine: who you are, your roles, the projects
                                                   you reach; works in any folder
  status [PATH]                                    what is configured, what is missing, the folder's templates
  context [PATH] [--json]                          who and where I am, from local files and git only (no network)
  auth email                                       candidates for the Jira account email, from local files and git
  auth open jira                                   open the page where the Jira API token is created
  auth set jira --from-clipboard [--email E]       check the token on the clipboard, store it, clear the clipboard;
                                                   --email is required until one is stored
  auth set jira [--email E] [--from-claude-json]   store the Jira API token (asked for, never echoed)
  auth status                                      check the stored token
  whoami                                           the Jira account in use
  project list [--json]                            the projects you reach, those with your recent tickets first
  project show KEY [--json]                        a project's stages, ticket types, language and sprints
  project setup KEY [--set stage.STAGE=STATUS] [--set language=fr|en] [--fresh] [--dry-run]
                                                   detect a project, change what was detected, or with --fresh
                                                   detect it again
  epic list [PATH] [--project KEY] [--json]        the epics you may mean, from your recent tickets and the folder's
                                                   history (read-only)
  repo set [PATH] [--repo NAME] [--commit TEMPLATE] [--branch TEMPLATE] [--dry-run]
                                                   store a repository's templates instead of reading its history
  sprint active PROJECT                            the project's active sprint
  ticket get KEY                                   one ticket with its description
  ticket mine [--project KEY]                      my open tickets, each with the blockers still open
  ticket create PLAN.json --dry-run                check a plan, print the writes and the plan's fingerprint
  ticket create PLAN.json --approved FINGERPRINT   create tickets and their blocker links, only as the dry run showed
  ticket move KEY doing|review [--dry-run]         move one of my tickets
  branch KEY [PATH] [--type WORD] [--sprint N]     the branch to create for a ticket in each repository (read-only)
  base [PATH] [--all]                              the branch each repository is on and the base it goes back to;
                                                   needs only git: no configuration, no Jira, no token. --all lists
                                                   every other shared branch, not the first ten
  commit message KEY --summary TEXT [PATH]         the commit subject for each repository (read-only);
                 [--type WORD] [--sprint N]        same options as branch
  commit check --message TEXT [PATH]               check a message against one repository's convention; warns only
  pr link [PATH] [--base BRANCH] [--ticket KEY]    what to open each repository's pull request with: link, title
          [--type WORD] [--sprint N]               and whether the branch is pushed; never pushes. --base must be
                                                   a branch origin has, as last fetched
  hook commit|session                              the plugin's hooks: hook JSON on stdin; local files only, exit 0
  mytime week [--weeks N] [--until DATE] [--json]  my entries, the days under 8h and which weeks are submitted
  mytime log PLAN.json --dry-run                   check entries, print the calls and the plan's fingerprint
  mytime log PLAN.json --approved FINGERPRINT      create the entries, from the dry-run bytes only
  mytime submit [--week DATE] --dry-run            check a week is full, print what would be submitted
  mytime submit [--week DATE] --approved FINGERPRINT   submit it to the team lead; this cannot be taken back
  mytime leave [KIND=KEY]                          list or store my leave tickets: holiday, vacation, sick, travel,
                                                   parental (paternity or maternity leave)
  mytime leave --find KIND                         search Jira for the shared ticket of a kind; reads only

Plan: {"project": "ABC", "epic": "ABC-1", "titlePrefix": "<text before the colon>", "sprint": <id>|"none" (optional),
       "tickets": [{"ref", "type", "summary", "description" (markdown), "blockedBy": [ref or KEY]}]}
The epic must be an open epic of that project; the title prefix is one line without a colon.
A project's configuration is detected and stored the first time a command needs it (ticket create and move, branch,
commit message, pr link, sprint active, project show), said on stderr, --dry-run included: it is a local file. When a
stage cannot be told, nothing is stored and the command exits 3 with the `project setup` commands that settle it.
MyTime plan: {"entries": [{"date": "YYYY-MM-DD", "ticket", "hours" (1 to 8), "description",
              "type": NORMAL|REMOTE|DEPLACEMENT|HORS_PRODUCTION (optional, NORMAL)}]}
Not in MyTime here: recurring entries, overtime, travel expenses, approving a member's week as the team lead,
editing or deleting an entry, un-submitting. The session-start hook does not read MyTime.
Exit codes: 0 done, 1 usage, 2 refused (a rule was broken before any write request was sent),
            3 configuration or API error (no write request was sent, or Jira answered the write with a 4xx status, or MyTime said no),
            4 partial (a write request was sent and something failed after it, or it got no answer, an unusable one or
              a 5xx: the output lists what was written and what was sent with an unknown outcome; check there first).
"""
import argparse
import datetime as dt
import getpass
import hashlib
import json
import os
import re
import sys

from . import adf, config, flow, hooks, setup, timesheet
from .http import ApiError, Client
from .jira import KEY_RE, Jira, Partial, Refused, block_links, check_plan_shape, open_blockers, printable, project_of
from .mytime import MyTime, MyTimeError


MINE_LIMIT = 100
FINGERPRINT_LENGTH = 12
THEN_APPROVE = "show it to the user, then pass the fingerprint it prints as --approved <fingerprint>"


def _jira(dry_run=False):
    email, token = config.credentials("jira")
    return Jira(Client(config.site()["jira"]["site"], email, token), dry_run=dry_run)


def _connect(dry_run=False):
    """(Jira, MyTime) on the stored credentials; ConfigError when there are none yet."""
    jira = _jira(dry_run)
    return jira, MyTime(jira.client, config.site()["mytime"], dry_run=dry_run)


def _name(user):
    return (user or {}).get("displayName", "-")


def _new_jira(email, token):
    """Jira on a token that is not stored yet."""
    return Jira(Client(config.site()["jira"]["site"], email, token))


def _save_protected(service, email, token):
    """Store a token, after making sure the agent is denied the credentials file."""
    how, text = setup.protect_credentials(setup.settings_path())
    print(f"credentials protection: {text}" if how != "kept" else "credentials protection: on")
    config.save_credentials(service, email, token)


def cmd_auth_set(args):
    if args.service != "jira":
        raise config.ConfigError("only jira is supported for now")
    if args.from_clipboard:
        email = args.email or config.stored_email("jira")
        if not email:
            raise config.ConfigError("no email for the Jira account: pass --email (adria auth email lists candidates)")
        name, cleared = setup.store_token_from_clipboard(
            setup.Clipboard(), email, _new_jira, save=_save_protected)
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
    name = setup.check_token(_new_jira, email, token, "check it and retry", "retry later")  # before storing it
    _save_protected("jira", email, token)
    print(f"stored the Jira token for {name}")


def cmd_auth_email(args):
    print(setup.render_email_choice(setup.email_candidates(setup.Git())))


def cmd_auth_open(args):
    if args.service != "jira":
        raise config.ConfigError("only jira is supported for now")
    print(f"opening {setup.open_token_page()}")


def cmd_setup(args):
    print(setup.run(args.set, _connect, dry_run=args.dry_run).render())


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


def _json(value):
    print(json.dumps(value, indent=2, ensure_ascii=False))


def cmd_project_list(args):
    found = setup.project_list(_jira())
    if args.json:
        return _json(found)
    for p in found:
        recent = f"  ({p['mine']} recent ticket(s) of yours)" if p["mine"] else ""
        print(f"{p['key']:<10} {printable(p['name'])}{recent}")


def cmd_project_show(args):
    cfg = setup.load_project(_jira, args.key, sprints=True)
    shown = {"key": cfg["key"], "language": cfg.get("language"), "stages": cfg["stages"],
             "ticketTypes": cfg["ticketTypes"], "sprints": bool(cfg.get("sprintField"))}
    if args.json:
        return _json(shown)
    print(f"project {shown['key']}")
    print(f"  language: {shown['language'] or 'not set'}")
    print("  stages: " + ", ".join(f"{s}={v}" for s, v in shown["stages"].items()))
    print(f"  ticket types: {', '.join(shown['ticketTypes'])}")
    print(f"  sprints: {'yes' if shown['sprints'] else 'no'}")


def cmd_project_setup(args):
    print(setup.setup_project(_jira, args.key, args.set, fresh=args.fresh, dry_run=args.dry_run).render())


def cmd_epic_list(args):
    found = setup.epic_list(_jira(), setup.Git().repositories(args.path), args.project)
    if args.json:
        return _json(found)
    for e in found:
        prefixes = ", ".join(f"{p['text']} ({p['tickets']})" for p in e["prefixes"])
        print(f"{e['key']}  {e['summary']}  [{e['project']}]  here {e['here']}, mine {e['mine']}"
              + (f"  prefixes: {prefixes}" if prefixes else ""))
    if not found:
        print(f"project {args.project} has no open epic" if args.project else
              "no epic found in your recent tickets or this folder's history; "
              "list a project's open epics with: adria epic list --project KEY")


def cmd_sprint_active(args):
    jira = _jira()
    sprint = jira.active_sprint(setup.load_project(lambda: jira, args.project, sprints=True))
    print(f"{sprint[1]} ({sprint[0]})" if sprint else f"{args.project} does not use sprints")


def cmd_ticket_get(args):
    f = _jira().issue(args.key)["fields"]
    print(f"{args.key} [{f['issuetype']['name']}] {printable(f['summary'])}")
    print(f"status: {f['status']['name']} | assignee: {_name(f.get('assignee'))} | "
          f"parent: {(f.get('parent') or {}).get('key', '-')}")
    for blocking, other in block_links(f):
        print(f"{'blocked by' if blocking else 'blocks'}: {other['key']}")
    print()
    print(adf.to_text(f.get("description")) or "(no description)")


def cmd_ticket_mine(args):
    scope = f"project = {args.project} AND " if args.project else ""
    issues = _jira().search(f"{scope}assignee = currentUser() AND statusCategory != Done ORDER BY updated DESC",
                            ["summary", "status", "issuetype", "issuelinks"], MINE_LIMIT)
    projects = config.projects()
    for i in issues:
        f = i["fields"]
        blockers = open_blockers(f, projects)
        print(f"{i['key']:<11} {f['status']['name']:<13} {f['issuetype']['name']:<11} {printable(f['summary'])}"
              + (f"  (blocked by {', '.join(blockers)})" if blockers else ""))
    print(f"first {MINE_LIMIT} open tickets, most recently updated; there may be more" if len(issues) == MINE_LIMIT
          else f"{len(issues)} open ticket(s)")


def plan_fingerprint(data):
    """Short name for a plan file's exact bytes: it ties a create to the dry run the user was shown."""
    return hashlib.sha256(data).hexdigest()[:FINGERPRINT_LENGTH]


def _ticket_part(value):
    """One of the three parts of a ticket plan's fingerprint."""
    data = value if isinstance(value, bytes) else json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return plan_fingerprint(data)[:8]


def _changed_since(approved, shown, project, sprint, sprint_name):
    """Why a create approved as `approved` is not what would be sent now; `shown` is what a dry run would print."""
    now, then = shown.split("-"), approved.split("-")
    what, details = [], []
    if then[1:2] != now[1:2]:
        what.append("the configuration")
        details.append(f"what would be sent for project {project} is not what was shown: its configuration or your "
                       "account changed")
    if then[2:] != now[2:]:
        what.append("the sprint")
        details.append("it is now none" if sprint is None else
                       f"it is now {sprint_name} ({sprint})" if sprint_name else f"it is now {sprint}")
    return (f"{' and '.join(what)} changed since the dry run ({'; '.join(details)}): "
            f"run the dry run again, {THEN_APPROVE}")


def cmd_ticket_create(args):
    """A create is approved with the dry run's fingerprint: one part for the plan file's bytes, one for the requests
    they resolve to, one for the sprint. So it sends what was shown, or nothing and says which of the three moved."""
    with open(args.plan, "rb") as f:
        data = f.read()  # read once: what is fingerprinted is what is created
    if not args.dry_run and args.approved is None:
        raise Refused(f"no create without a dry run: run it with --dry-run, {THEN_APPROVE}")
    plan_part = _ticket_part(data)
    if not args.dry_run and args.approved.split("-")[0] != plan_part:   # refused before anything is read from Jira
        raise Refused(f"the plan file changed since the dry run: run the dry run again, {THEN_APPROVE}")
    plan = json.loads(data.decode("utf-8"))
    check_plan_shape(plan)
    jira, project, shown = _jira(args.dry_run), plan["project"], []
    jira.visible_type_levels(project)   # a project the token cannot see is refused, not detected
    cfg = setup.load_project(lambda: jira, project, sprints=True)

    def approve(requests, sprint, sprint_name):
        shown.append("-".join((plan_part, _ticket_part(requests), _ticket_part(sprint))))
        if not args.dry_run and args.approved != shown[0]:
            raise Refused(_changed_since(args.approved, shown[0], project, sprint, sprint_name))

    created = jira.create_tickets(cfg, plan, approve)
    if args.dry_run:
        print(f"plan: {shown[0]}")
        print("dry run OK, nothing written")
    else:
        print("created: " + ", ".join(key for _, key in created))


def cmd_ticket_move(args):
    Jira.check_movable(args.stage)
    jira = _jira(args.dry_run)
    cfg = setup.load_project(lambda: jira, project_of(args.key))
    status = jira.move(cfg, args.key, args.stage)
    if status is None:   # already there, and move has said so
        return
    print(f"dry run OK, {args.key} would move to {status}" if args.dry_run else f"{args.key} is in {status}")


def cmd_branch(args):
    folder = flow.open_folder(args.path, setup.Git())
    account = config.read_json(config.home() / "profile.json").get("accountId")
    print("\n".join(flow.branch(folder, _jira(), args.key, account, args.type, args.sprint)))


def cmd_base(args):
    print("\n".join(flow.bases(setup.Git(), args.path, every=args.all)))


def cmd_repo_set(args):
    print(setup.set_templates(setup.Git().repositories(args.path), args.repo, args.commit, args.branch,
                              dry_run=args.dry_run).render())


def cmd_commit_message(args):
    folder = flow.open_folder(args.path, setup.Git())
    print("\n".join(flow.commit_messages(folder, _jira, args.key, args.summary, args.type, args.sprint)))


def cmd_commit_check(args):
    git = setup.Git()
    print("\n".join(flow.commit_check(flow.open_folder(args.path, git), git, args.path, args.message)))


def cmd_pr_link(args):
    git = setup.Git()
    folder = flow.open_folder(args.path, git)
    print("\n".join(flow.pull_requests(folder, git, _jira, args.base, args.ticket, args.type, args.sprint)))


def cmd_hook(args):
    hooks.run(args.action, setup.Git())


def cmd_mytime_week(args):
    view = timesheet.week_view(*_connect(), args.weeks, args.until or dt.date.today())
    print(json.dumps(view, indent=2, ensure_ascii=False) if args.json else timesheet.render_weeks(view))


def cmd_mytime_log(args):
    with open(args.plan, "rb") as f:
        data = f.read()
    if not args.dry_run and args.approved is None:
        raise Refused(f"no log without a dry run: run it with --dry-run, {THEN_APPROVE}")
    plan = json.loads(data.decode("utf-8"))
    jira, mytime = _connect(args.dry_run)
    batch = timesheet.prepare_log(jira, mytime, plan, dt.date.today())
    print("\n".join(batch.lines))
    # over the requests as resolved, not the plan file: type and budget line are settled outside it
    fingerprint = plan_fingerprint(timesheet.log_bytes(batch))
    if not args.dry_run and args.approved != fingerprint:
        raise Refused(f"the plan changed since the dry run: run the dry run again, {THEN_APPROVE}")
    timesheet.send_log(mytime, batch, print)
    if args.dry_run:
        print(f"plan: {fingerprint}")
        print("dry run OK, nothing written")


def cmd_mytime_submit(args):
    if not args.dry_run and args.approved is None:
        raise Refused(f"no submit without a dry run: run it with --dry-run, {THEN_APPROVE}")
    jira, mytime = _connect(args.dry_run)
    batch = timesheet.prepare_submit(jira, mytime, args.week or dt.date.today())
    print("\n".join(batch.lines))
    if not batch.items:
        print("nothing to submit")
        return
    fingerprint = plan_fingerprint(timesheet.submission_bytes(batch))
    if not args.dry_run and args.approved != fingerprint:
        raise Refused(f"the week changed since the dry run: run the dry run again, {THEN_APPROVE}")
    timesheet.send_submission(mytime, batch, print)
    if args.dry_run:
        print(f"plan: {fingerprint}")
        print("dry run OK, nothing submitted")


def cmd_mytime_leave(args):
    if args.find:
        print(timesheet.find_leave(_jira(), args.find))
        return
    print(timesheet.store_leave(_jira(), args.assignment) if args.assignment else timesheet.render_leave())


def _date(text):
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            raise ValueError
        return dt.date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a date like 2026-03-02") from None


def _week_count(text):
    if not re.fullmatch(r"[1-9][0-9]?", text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of weeks")
    return int(text)


def _one_line(text):
    if not text.strip() or "\n" in text or "\r" in text:
        raise argparse.ArgumentTypeError("expected one non-empty line")
    return text


def _base_name(text):
    if not flow.safe_name(text):
        raise argparse.ArgumentTypeError(f"{text!r} cannot be a base: give the name of a branch on origin, made of "
                                         "letters, digits and . _ / + @ -")
    return text


def _type_word(text):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a word like feature or bugfix")
    return text


def _sprint_number(text):
    if not re.fullmatch(r"[0-9]+", text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a sprint number")
    return text


def _add_fill_options(parser):
    parser.add_argument("--type", type=_type_word, help="the {type} word, instead of the one from the ticket type")
    parser.add_argument("--sprint", type=_sprint_number, help="the {sprint} number, when the ticket gives none")


def _project_key(text):
    if not config.PROJECT_KEY_RE.fullmatch(text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a Jira project key like ABC")
    return text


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
    auth.add_parser("email").set_defaults(run=cmd_auth_email)

    groups.add_parser("whoami").set_defaults(run=cmd_whoami)

    s = groups.add_parser("setup")
    s.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                   help="language=fr|en|project or detail=full|light")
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
    s = project.add_parser("list")
    s.add_argument("--json", action="store_true")
    s.set_defaults(run=cmd_project_list)
    s = project.add_parser("show")
    s.add_argument("key", type=_project_key)
    s.add_argument("--json", action="store_true")
    s.set_defaults(run=cmd_project_show)
    s = project.add_parser("setup")
    s.add_argument("key", type=_project_key)
    s.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                   help="stage.<stage>=STATUS or language=fr|en")
    s.add_argument("--fresh", action="store_true", help="detect the project again instead of keeping what is stored")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(run=cmd_project_setup)

    epic = groups.add_parser("epic").add_subparsers(dest="action", required=True)
    s = epic.add_parser("list")
    s.add_argument("path", nargs="?", default=".")
    s.add_argument("--project", type=_project_key)
    s.add_argument("--json", action="store_true")
    s.set_defaults(run=cmd_epic_list)

    sprint = groups.add_parser("sprint").add_subparsers(dest="action", required=True)
    s = sprint.add_parser("active")
    s.add_argument("project", type=_project_key)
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
    mode = s.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--approved", metavar="FINGERPRINT", help="the fingerprint the dry run of this plan printed")
    s.set_defaults(run=cmd_ticket_create)
    s = ticket.add_parser("move")
    s.add_argument("key", type=_ticket_key)
    s.add_argument("stage")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(run=cmd_ticket_move)

    s = groups.add_parser("branch")
    s.add_argument("key", type=_ticket_key)
    s.add_argument("path", nargs="?", default=".")
    _add_fill_options(s)
    s.set_defaults(run=cmd_branch)

    s = groups.add_parser("base")
    s.add_argument("path", nargs="?", default=".")
    s.add_argument("--all", action="store_true")
    s.set_defaults(run=cmd_base)

    repo = groups.add_parser("repo").add_subparsers(dest="action", required=True)
    s = repo.add_parser("set")
    s.add_argument("path", nargs="?", default=".")
    s.add_argument("--repo", help="which repository, when the folder holds several")
    s.add_argument("--commit", metavar="TEMPLATE", type=_one_line)
    s.add_argument("--branch", metavar="TEMPLATE", type=_one_line)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(run=cmd_repo_set)

    commit = groups.add_parser("commit").add_subparsers(dest="action", required=True)
    s = commit.add_parser("message")
    s.add_argument("key", type=_ticket_key)
    s.add_argument("path", nargs="?", default=".")
    s.add_argument("--summary", required=True, type=_one_line)
    _add_fill_options(s)
    s.set_defaults(run=cmd_commit_message)
    s = commit.add_parser("check")
    s.add_argument("path", nargs="?", default=".")
    s.add_argument("--message", required=True)
    s.set_defaults(run=cmd_commit_check)

    pr = groups.add_parser("pr").add_subparsers(dest="action", required=True)
    s = pr.add_parser("link")
    s.add_argument("path", nargs="?", default=".")
    s.add_argument("--base", type=_base_name)
    s.add_argument("--ticket", type=_ticket_key)
    _add_fill_options(s)
    s.set_defaults(run=cmd_pr_link)

    hook = groups.add_parser("hook").add_subparsers(dest="action", required=True)
    for kind in ("commit", "session"):
        hook.add_parser(kind).set_defaults(run=cmd_hook)

    mytime = groups.add_parser("mytime").add_subparsers(dest="action", required=True)
    s = mytime.add_parser("week")
    s.add_argument("--weeks", type=_week_count, default=2)
    s.add_argument("--until", type=_date, help="the last day counted as a gap, today unless given")
    s.add_argument("--json", action="store_true")
    s.set_defaults(run=cmd_mytime_week)
    s = mytime.add_parser("log")
    s.add_argument("plan")
    mode = s.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--approved", metavar="FINGERPRINT", help="the fingerprint the dry run of this plan printed")
    s.set_defaults(run=cmd_mytime_log)
    s = mytime.add_parser("submit")
    s.add_argument("--week", type=_date, help="any day of the week, this week unless given")
    mode = s.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--approved", metavar="FINGERPRINT", help="the fingerprint the dry run of this week printed")
    s.set_defaults(run=cmd_mytime_submit)
    s = mytime.add_parser("leave")
    mode = s.add_mutually_exclusive_group()
    mode.add_argument("assignment", nargs="?", metavar="KIND=KEY")
    mode.add_argument("--find", choices=list(timesheet.LEAVE_TYPES), metavar="KIND",
                      help="search Jira for the shared ticket of a kind; stores nothing")
    s.set_defaults(run=cmd_mytime_leave)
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
                  f"then adria auth set jira --from-clipboard; {setup.TOKEN_HINT}")
        else:
            print(f"error: {e}")
        return 3
    except (config.ConfigError, MyTimeError, OSError, KeyError, ValueError, TypeError, AttributeError, IndexError) as e:
        print(f"error: {e}")
        return 3
    return 0
