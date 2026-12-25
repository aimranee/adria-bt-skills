"""The two Claude Code hooks (hooks/hooks.json). They must never get in the way: exit 0 always, and silence on
anything unexpected. Local files and local git only: the commit hook runs before every Bash command, and no session
may wait on the network to start.
"""
import json
import os
import re
import shlex
import sys

from . import flow, setup

# ---------- reading a shell command ----------

PUNCTUATION = "();<>|&\n"
HEREDOC_RE = re.compile(r"(?<!<)<<-?(?!<)[ \t]*(['\"]?)([A-Za-z_]\w*)\1")
# `$(cat <<'TAG' ... TAG)`, the usual way to pass a message of several lines
CAT_HEREDOC_RE = re.compile(r"\$\(cat[ \t]+<<-?[ \t]*(['\"]?)([A-Za-z_]\w*)\1[ \t]*\n(.*?)\n[ \t]*\2[ \t]*\n\s*\)", re.S)
EXPANSION_RE = re.compile(r"`|\$[({A-Za-z_]")   # what the shell would replace: the text cannot be known from here
VALUE_OPTIONS = ("--author", "--date", "--trailer", "--cleanup")
MESSAGE_ELSEWHERE = ("--file", "--reuse-message", "--reedit-message", "--fixup", "--squash", "--template")
GIT_FLAGS = ("--no-pager", "-P", "-p", "--paginate", "--no-optional-locks", "--literal-pathspecs")


def _without_heredocs(command):
    """The command without the bodies of its here-documents, which are data and not commands."""
    lines, waiting = [], []
    for line in command.split("\n"):
        if waiting:
            if line.strip() == waiting[0]:
                waiting.pop(0)
            continue
        lines.append(line)
        waiting += [m.group(2) for m in HEREDOC_RE.finditer(line)]
    return "\n".join(lines)


def _tokens(command):
    lexer = shlex.shlex(command, posix=True, punctuation_chars=PUNCTUATION)
    lexer.whitespace, lexer.whitespace_split, lexer.commenters = " \t\r", True, ""
    return list(lexer)


def _resolve(base, target):
    """Where `cd target` or `git -C target` leads from `base`, None when that cannot be known."""
    if base is None or EXPANSION_RE.search(target):
        return None
    target = os.path.expanduser(target)
    if os.name == "nt":   # Git Bash writes C:\x as /c/x
        target = re.sub(r"^/([A-Za-z])(?=/|$)", r"\1:", target)
    return os.path.normpath(os.path.join(base, target))


def _message(args):
    """The message `git commit` gets on its command line, None when it comes from somewhere else or nowhere."""
    found, rest = [], iter(args)
    for arg in rest:
        if arg == "--":
            break
        if arg.startswith("--"):
            name, equals, value = arg.partition("=")
            if name == "--message":
                found.append(value if equals else next(rest, None))
            elif name in MESSAGE_ELSEWHERE:
                return None
            elif name in VALUE_OPTIONS and not equals:
                next(rest, None)
        elif arg.startswith("-"):
            for i, flag in enumerate(arg[1:], 1):   # -am "x", -mx
                if flag == "m":
                    found.append(arg[i + 1:] or next(rest, None))
                    break
                if flag in "FCct":
                    return None
                if flag in "uS":   # the rest is this flag's value
                    break
    return None if not found or None in found else "\n\n".join(found)


def git_commits(command, cwd):
    """[(folder, message, whether the branch may have changed since)] for each `git commit` in a shell command
    whose folder and message can be told from the text alone."""
    bodies = []

    def set_aside(m):
        if not m.group(1) and EXPANSION_RE.search(m.group(3)):
            return m.group()
        bodies.append(m.group(3))
        return f"\x00{len(bodies) - 1}\x00"

    command = command.replace("\r\n", "\n").replace("\\\n", "")
    tokens = _tokens(_without_heredocs(CAT_HEREDOC_RE.sub(set_aside, command)))
    found, words, here, outer, switched = [], [], cwd, [], False
    for token in tokens + ["\n"]:
        if token.strip(PUNCTUATION):
            words.append(token)
            continue
        while words and re.match(r"[A-Za-z_]\w*=", words[0]):
            words.pop(0)
        if words[:1] in (["cd"], ["pushd"]):
            targets = [w for w in words[1:] if not w.startswith("-")]
            here = _resolve(here, targets[0]) if len(targets) == 1 else None
        elif words[:1] == ["popd"]:
            here = None
        elif words and os.path.basename(words[0]) in ("git", "git.exe"):
            args, where = words[1:], here
            while args and args[0].startswith("-"):
                if args[0] == "-C" and len(args) > 1:
                    where, args = _resolve(where, args[1]), args[2:]
                elif args[0] == "-c":
                    args = args[2:]
                elif args[0] in GIT_FLAGS:
                    args = args[1:]
                else:   # --git-dir and the like: the repository is not the one of this folder
                    where, args = None, []
            if args[:1] in (["checkout"], ["switch"]):
                switched = True
            elif args[:1] == ["commit"] and where:
                message = _message(args[1:])
                if message is not None and not EXPANSION_RE.search(message):
                    message = re.sub("\x00(\\d+)\x00", lambda m: bodies[int(m.group(1))], message)
                    found.append((where, message, switched))
        words = []
        for char in token:
            if char == "(":
                outer.append(here)
            elif char == ")" and outer:
                here = outer.pop()
    return found


# ---------- the hooks ----------

def commit_hook(event, git):
    """PreToolUse on Bash: the check of `adria commit check`, as a warning. The command runs either way."""
    command = event["tool_input"]["command"]
    if "commit" not in command:
        return None
    problems = []
    for where, message, switched in git_commits(command, event["cwd"]):
        try:
            folder = flow.open_folder(where, git)
        except Exception:   # not a repository, or not configured
            continue
        if len(folder.repos) == 1 and folder.repos[0].commit:
            repo = folder.repos[0]
            branch = None if switched else git.current_branch(repo.path)
            problems += flow.check_message(folder, repo, message, branch)
    if not problems:
        return None
    found = "; ".join(problems)
    return json.dumps({
        "systemMessage": f"adria-bt commit check: {found}",
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": f"adria-bt checked the message of this git commit: {found}. This is a warning, the "
                                 "command still runs. `adria commit message KEY --summary \"TEXT\"` prints the "
                                 "subject each repository expects."}})


SESSION_MAX = 1900   # characters; the whole block stays under 2000


def session_hook(event, git):
    """SessionStart: who the user is here and what the conventions are, from what setup stored."""
    ctx = setup.context(event["cwd"], git)
    if not ctx["repos"]:
        return None
    project, module, ticket = ctx["project"], ctx["module"], ctx["ticket"]
    if not project:
        return "adria-bt: this folder is not configured; /adria-bt:setup configures it."
    head = ["adria-bt configuration of this folder:",
            f"user: {ctx['user']['name'] or 'unknown'}, role {ctx['user']['role'] or 'not set'}",
            f"project: {project['key']}, module {module['name']}",
            f"tickets: epic {module['epic']}, titles \"{module['titlePrefix']}: <summary>\", "
            f"language {ticket['language'] or 'not set'}, detail {ticket['detail']}"]
    tail = [f"not ready: {', '.join(ctx['missing'])}; /adria-bt:setup completes it"] if ctx["missing"] else []
    tail.append("These come from adria-bt; use `adria` commands to read or write Jira here.")
    names = setup.short_names([r["remote"] for r in ctx["repos"]])

    def quoted(template):
        return f'"{template}"' if template else "none stored"

    repos = [f"{names[r['remote']]}: commit {quoted(r['commit'])}, branch {quoted(r['branch'])}" for r in ctx["repos"]]
    shown = list(repos)
    while shown and len("\n".join(head + shown + tail)) > SESSION_MAX:
        shown.pop()
        while len("\n".join(head + shown + tail)) > SESSION_MAX - 60 and shown:
            shown.pop()
    if len(shown) < len(repos):
        shown.append(f"{len(repos) - len(shown)} more repositories: run `adria context`")
    return "\n".join(head + shown + tail)


def run(kind, git):
    """Read the hook's JSON on stdin and print what the hook has to say. Never raises."""
    try:
        data = getattr(sys.stdin, "buffer", sys.stdin).read()
        event = json.loads(data.decode("utf-8-sig") if isinstance(data, bytes) else data)
        text = (commit_hook if kind == "commit" else session_hook)(event, git)
        if text:
            print(text)
    except Exception:
        pass
