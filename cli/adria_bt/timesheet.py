"""The timesheet rules over MyTime: the week view, logging entries, leave tickets and submitting a week.

Company rules: 8 hours every weekday, whole hours only, and a public holiday still needs its entry.
"""
import datetime as dt
import json
import re
import unicodedata
from dataclasses import dataclass

from . import config
from .http import ApiError
from .jira import HIDDEN_CATEGORIES, KEY_RE, Partial, Refused, describe, printable, visible
from .mytime import MyTimeError, NotSaved, date_slashes

DAY_HOURS = 8
# The entry types and the label MyTime's dialog sends with each.
TYPES = {"NORMAL": "In Office", "REMOTE": "Remote", "DEPLACEMENT": "Deplacement",
         "HORS_PRODUCTION": "Transversal Activities"}
# Leave is logged on company-wide tickets assigned to nobody. Which ones is per-user configuration; what may be one is
# not: see _not_a_leave_ticket.
LEAVE_TYPES = {"holiday": "HORS_PRODUCTION", "vacation": "HORS_PRODUCTION", "sick": "HORS_PRODUCTION",
               "travel": "DEPLACEMENT", "parental": "HORS_PRODUCTION"}
ENTRY_FIELDS = ("date", "ticket", "hours", "description", "type", "budgetLine")


def holidays():
    """{"YYYY-MM-DD": label} from config/holidays.json."""
    data = config.read_json(config.ROOT / "config" / "holidays.json")
    return {day: label for day, label in data.items() if not day.startswith("_")}


def monday_of(day):
    return day - dt.timedelta(days=day.weekday())


def _project_of(ticket):
    return ticket.rsplit("-", 1)[0]


def _total(entries):
    return sum(e["hours"] for e in entries)


# ---------- the week view ----------

def week_view(jira, mytime, weeks, until):
    """The `weeks` weeks ending with the one holding `until`, oldest first, and the weekdays up to `until` that
    are under 8 hours. Reads only."""
    free = holidays()
    account = jira.me()["accountId"]
    view = {"until": until.isoformat(), "weeks": [], "gaps": []}
    for back in range(weeks - 1, -1, -1):
        monday = monday_of(until) - dt.timedelta(weeks=back)
        entries = mytime.entries(monday, monday + dt.timedelta(days=6))
        days = []
        for i in range(7):
            day = monday + dt.timedelta(days=i)
            iso = day.isoformat()
            logged = [e for e in entries if e["date"] == iso]
            if i >= 5 and not logged:
                continue
            hours = _total(logged)
            gap = max(DAY_HOURS - hours, 0) if i < 5 and day <= until else 0
            days.append({"date": iso, "weekday": f"{day:%a}", "hours": hours, "gap": gap, "holiday": free.get(iso),
                         "entries": [{k: v for k, v in e.items() if k != "date"} for e in logged]})
            if gap:
                view["gaps"].append({"date": iso, "missing": gap, "holiday": free.get(iso)})
        view["weeks"].append({"monday": monday.isoformat(), "days": days, "total": _total(entries),
                              "projects": [_approval_state(mytime, p, monday, account)
                                           for p in sorted({_project_of(e["ticket"]) for e in entries})]})
    return view


def _approval_state(mytime, project, monday, account):
    try:
        status = mytime.approval(project, monday, account)
    except (Refused, MyTimeError, ApiError) as e:  # shown as unknown: never as "not submitted"
        return {"key": project, "submitted": None, "status": None, "problem": str(e)}
    return {"key": project, "submitted": status is not None, "status": status, "problem": None}


def render_weeks(view):
    lines = []
    for week in view["weeks"]:
        lines.append(f"week of {week['monday']}")
        for day in week["days"]:
            line = f"  {day['date']} {day['weekday']} {day['hours']}h"
            if day["gap"]:
                line += f"  GAP {day['gap']}h"
            if day["holiday"]:
                line += f"  [holiday: {day['holiday']}]"
            lines.append(line)
            lines += [f"      {e['ticket']} {e['hours']}h {TYPES.get(e['type']) or e['type']} | {e['description']}"
                      for e in day["entries"]]
        lines.append(f"  total {week['total']}h")
        if not week["projects"]:
            lines.append("  nothing logged, so no project to submit")
        for p in week["projects"]:
            state = (f"approval unknown ({p['problem']})" if p["submitted"] is None
                     else f"submitted, status {p['status']}" if p["submitted"] else "not submitted")
            lines.append(f"  {p['key']}: {state}")
    gaps = ", ".join(f"{g['date']} {g['missing']}h" for g in view["gaps"])
    lines.append(f"gaps up to {view['until']}: {gaps}" if gaps else f"no gaps up to {view['until']}")
    return "\n".join(lines)


# ---------- leave tickets ----------

def leave_tickets():
    """{kind: ticket key} stored in the user's profile."""
    path = config.home() / "profile.json"
    stored = config.read_json(path).get("leave") or {}
    if not (isinstance(stored, dict) and all(k in LEAVE_TYPES and isinstance(v, str) and KEY_RE.fullmatch(v)
                                             for k, v in stored.items())):
        raise config.ConfigError(f'{path}: "leave" must map {", ".join(LEAVE_TYPES)} to ticket keys')
    return stored


def _not_a_leave_ticket(fields, account):
    """Why this ticket cannot be one the user logs leave on, None when it can. Such a ticket is exempt from the
    assignee rule, so it has to look like the real ones: standard tickets of a business project, held by nobody."""
    why = []
    level = fields["issuetype"].get("hierarchyLevel")
    if level != 0:
        why.append("it is an epic" if level == 1 else "it is not a standard ticket")
    if fields.get("assignee") and fields["assignee"].get("accountId") != account:
        why.append("it is assigned to someone else")
    if fields["project"].get("projectTypeKey") != "business":
        why.append("its project is not a business project")
    return ", ".join(why) or None


def _clashing(stored, kind, key):
    """The kinds `key` is already stored for that are logged with another type, so it cannot be `kind`'s too."""
    return [k for k, v in stored.items() if v == key and k != kind and LEAVE_TYPES[k] != LEAVE_TYPES[kind]]


def store_leave(jira, assignment):
    """Store one `kind=KEY` in the user's profile, after checking the ticket can be a leave ticket. -> the line
    saying so."""
    kind, _, key = assignment.partition("=")
    if kind not in LEAVE_TYPES or not KEY_RE.fullmatch(key):
        raise Refused(f"expected <kind>=<KEY>, with a kind of {', '.join(LEAVE_TYPES)}; got {assignment!r}")
    stored = leave_tickets()
    shared = _clashing(stored, kind, key)
    if shared:
        raise Refused(f"{key} is stored for {', '.join(shared)}: travel is logged as DEPLACEMENT, "
                      "so it needs its own ticket")
    issue = _issue(jira, key, {})
    if issue is None:
        raise Refused(f"{key}: no such ticket, or you cannot see it")
    if issue["key"] != key:
        raise Refused(f"{key}: this ticket is now {issue['key']}; use that key")
    fields = issue["fields"]
    why = _not_a_leave_ticket(fields, jira.me()["accountId"] if fields.get("assignee") else None)
    if why:
        raise Refused(f"{key} cannot be a leave ticket: {why}. A leave ticket is a standard ticket of a business "
                      "project, assigned to nobody or to you")
    path = config.home() / "profile.json"
    profile = config.read_json(path)
    profile["leave"] = {**stored, kind: key}
    config.write_json(path, profile)
    return f"stored: {kind} = {key} ({printable(fields['summary'])})"


def render_leave():
    stored = leave_tickets()
    return "\n".join(f"{kind}: {stored.get(kind, 'not set')}" for kind in LEAVE_TYPES)


FIND_LIMIT = 100
# The title words of each kind. Jira's wildcard search is accent-sensitive, so both spellings are searched.
LEAVE_WORDS = {
    "holiday": ("ferie", "férié", "holiday"),
    "vacation": ("conge", "congé", "vacation", "vacance", "leave"),
    "sick": ("maladie", "sick"),
    "travel": ("deplacement", "déplacement", "mission", "travel"),
    "parental": ("paternite", "paternité", "maternite", "maternité", "paternity", "maternity", "parental")}


def _plain(text):
    """Lower case, accents removed."""
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))


def _kinds_named(title):
    """The kinds of leave a title names. Sick, parental and holiday titles say "conge" or "leave" too, so those
    are not vacation."""
    title = _plain(title)
    kinds = {kind for kind, words in LEAVE_WORDS.items() if any(re.search(rf"\b{_plain(w)}", title) for w in words)}
    return kinds - {"vacation"} if kinds & {"sick", "parental", "holiday"} else kinds


def find_leave(jira, kind):
    """One line per ticket that could be stored as the `kind` leave ticket. Reads only."""
    words = " OR ".join(f'summary ~ "{word}*"' for word in LEAVE_WORDS[kind])
    issues = jira.search("projectType = business AND issuetype not in subTaskIssueTypes() AND statusCategory != Done "
                         f"AND ({words}) ORDER BY key", ["summary", "parent", "issuetype", "assignee", "project"],
                         FIND_LIMIT)
    account, stored = jira.me()["accountId"], leave_tickets()
    found = [i for i in issues if kind in _kinds_named(i["fields"]["summary"])
             and not _not_a_leave_ticket(i["fields"], account) and not _clashing(stored, kind, i["key"])]
    # tickets under an epic first, then by key number
    found.sort(key=lambda i: (not i["fields"].get("parent"), _project_of(i["key"]), int(i["key"].rsplit("-", 1)[1])))
    lines = []
    for i in found:
        parent = i["fields"].get("parent")
        under = f"epic {parent['key']}" if parent else "no epic"
        lines.append(f"{i['key']} {printable(i['fields']['summary'])} [{under}]")
    lines = lines or [f"no shared {kind} ticket found"]
    if len(issues) == FIND_LIMIT:
        lines.append(f"only the first {FIND_LIMIT} matches were read; there may be more")
    return "\n".join(lines)


# ---------- sending ----------

@dataclass
class Batch:
    """What the user is shown and what would be sent."""
    lines: list
    items: list            # (label, write function key, payload), in send order
    monday: dt.date = None  # the week, for a submission


def _why(error):
    return str(error) if isinstance(error, MyTimeError) else describe(error)


def _send(mytime, items, confirm, out):
    """Send the writes one at a time and stop at the first failure, never retrying. `confirm(label, payload)` reads
    one back and returns the line saying it is done. A failure that leaves nothing written is raised as it is;
    any other becomes Partial, listing what was written, what may have been and what was not sent."""
    done = []
    for n, (label, function_key, payload) in enumerate(items):
        sent = False
        try:
            mytime.write(function_key, payload)
            sent = True
            if not mytime.dry_run:
                done.append(confirm(label, payload))
                out(done[-1])
        except (Exception, KeyboardInterrupt) as e:
            refused = not sent and (isinstance(e, NotSaved) or (isinstance(e, ApiError) and e.refused_by_server))
            if refused and not done:
                if isinstance(e, NotSaved):
                    raise NotSaved(f"{label}: {e}; nothing written") from e
                raise
            state = [] if len(done) > n else [f"{'not written' if refused else 'sent, outcome unknown'}: {label}"]
            raise Partial(done + state + [f"not sent: {item[0]}" for item in items[n + 1:]], _why(e)) from e


# ---------- logging entries ----------

def _check_shape(plan):
    """-> (usable entries, reasons). An entry without a readable date and ticket is not checked any further."""
    if not (isinstance(plan, dict) and set(plan) == {"entries"} and isinstance(plan["entries"], list)
            and plan["entries"]):
        raise Refused('the plan must be {"entries": [...]} with at least one entry and nothing else')
    usable, errors = [], []
    for n, raw in enumerate(plan["entries"], 1):
        if not isinstance(raw, dict):
            errors.append(f"entry {n}: must be an object")
            continue
        date, ticket = raw.get("date"), raw.get("ticket")
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(date)):
                raise ValueError
            day = dt.date.fromisoformat(date)
        except ValueError:
            errors.append(f"entry {n}: date must be YYYY-MM-DD, got {date!r}")
            continue
        if not (isinstance(ticket, str) and KEY_RE.fullmatch(ticket)):
            errors.append(f"entry {n}: ticket must be a key like ABC-123, got {ticket!r}")
            continue
        where = f"{date} {ticket}"
        unknown = sorted(set(raw) - set(ENTRY_FIELDS))
        if unknown:
            errors.append(f"{where}: unknown field(s) {', '.join(unknown)}; an entry has {', '.join(ENTRY_FIELDS)}")
        hours = raw.get("hours")
        if not (isinstance(hours, int) and not isinstance(hours, bool) and 1 <= hours <= DAY_HOURS):
            errors.append(f"{where}: hours must be a whole number from 1 to {DAY_HOURS}")
            hours = None
        text = raw.get("description")
        if not (isinstance(text, str) and text.strip()) or any(unicodedata.category(c) in HIDDEN_CATEGORIES
                                                               for c in text.strip()):
            errors.append(f"{where}: description must be one non-empty line, with no hidden character")
            text = ""
        kind = raw.get("type", "NORMAL")
        if not (isinstance(kind, str) and kind in TYPES):
            errors.append(f"{where}: type {kind!r} is not one of {', '.join(TYPES)}")
            kind = "NORMAL"
        line = raw.get("budgetLine")
        if "budgetLine" in raw and not (isinstance(line, str) and line.strip()):
            errors.append(f"{where}: budgetLine must be the name of a budget line")
            line = None
        usable.append({"day": day, "date": date, "ticket": ticket, "hours": hours, "description": text.strip(),
                       "type": kind, "budgetLine": line, "where": where})
    return usable, errors


def _inside(name):
    """The name of a budget line as shown between brackets: it cannot close them, nor start another entry."""
    return visible(name).replace("[", "(").replace("]", ")")


def _same_name(name, other):
    """Whether two budget line names differ only in case, spaces or the way accents are encoded."""
    if not (isinstance(name, str) and isinstance(other, str)):
        return False
    one, two = (" ".join(unicodedata.normalize("NFC", n).casefold().split()) for n in (name, other))
    return one == two


def _budget_line(mytime, ticket, project, cache, asked=None):
    """-> (the line the entry is booked on, what to say about it). The ticket's default one by name, which `asked`
    cannot replace; without one, the open line the entry names in `asked`, else the project's only open one."""
    if project not in cache:
        cache[project] = mytime.phases(project)
    default = mytime.default_phase(ticket)
    # the ticket's own line: the one its default names, even written a little differently; none when no line has that name
    own = [] if not default else ([p for p in cache[project] if p["nomPhase"] == default]
                                  or [p for p in cache[project] if _same_name(p["nomPhase"], default)])
    open_lines = [p for p in cache[project] if not p["closed"]]
    if asked is not None:
        if own and asked not in [p["nomPhase"] for p in own]:
            raise Refused(f'its default budget line is {default!r}, not {asked!r}; leave "budgetLine" out')
        found = [p for p in open_lines if p["nomPhase"] == asked]
        if len(found) > 1:
            raise Refused(f"{project} has {len(found)} open budget lines named {asked!r}; log this entry in MyTime itself")
        if not found:
            names = ", ".join(visible(p["nomPhase"]) for p in open_lines) or "none"
            raise Refused(f"{project} has no open budget line named {asked!r}; the open ones: {names}")
    else:
        if own and all(p["closed"] for p in own):
            raise Refused(f"its default budget line {default!r} is closed")
        if len({p["nomPhase"] for p in own}) > 1:
            names = ", ".join(visible(p["nomPhase"]) + (" (closed)" if p["closed"] else "") for p in own)
            raise Refused(f'its default budget line {default!r} could be {names}; name one of them in "budgetLine" of the entry')
        found = [p for p in own if not p["closed"]] or open_lines   # a closed line of the same name is not booked
        if own and len(found) > 1:
            raise Refused(f"its default budget line {default!r} is the name of {len(found)} open lines of {project}; "
                          "log this entry in MyTime itself")
        if len(found) != 1:
            names = f" ({', '.join(visible(p['nomPhase']) for p in found)})" if found else ""
            then = 'name one of them in "budgetLine" of the entry' if found else "set one in MyTime"
            raise Refused(f"no default budget line and {len(found)} open ones{names}; {then}")
    note = f" | its default budget line {default!r} is not one of {project}'s" if default and not own else ""
    return {"value": found[0]["idPhase"], "label": found[0]["nomPhase"], "closed": False}, note


def _issue(jira, key, cache):
    """{key, fields} of the ticket, None when it does not exist for this account. The key is the ticket's current
    one: Jira also answers to the key a ticket had before it changed project."""
    if key not in cache:
        try:
            cache[key] = jira.issue(key, "summary,issuetype,created,assignee,parent,project")
        except ApiError as e:
            if e.status not in (400, 404):
                raise
            cache[key] = None
    return cache[key]


def _locked_week(mytime, project, monday, account, cache):
    """Why the project's week takes no entry, None when it is not submitted. One approval read per project and week."""
    if (project, monday) not in cache:
        cache[(project, monday)] = _approval_state(mytime, project, monday, account)
    state = cache[(project, monday)]
    if state["submitted"] is None:
        return f"could not check whether the week of {monday} is submitted for {project} ({state['problem']})"
    if state["submitted"]:  # whatever the status: none is known to take entries again
        return f"the week of {monday} is already submitted for {project} ({state['status']})"
    return None


def prepare_log(jira, mytime, plan, today):
    """Check the whole plan against the company rules, MyTime and Jira. -> the Batch of SaveImputation calls.
    Reads only; any broken rule refuses the whole plan, with every reason."""
    entries, errors = _check_shape(plan)
    leave = leave_tickets()
    leave_kinds = {key: kind for kind, key in leave.items()}
    logged = [e for monday in sorted({monday_of(e["day"]) for e in entries})
              for e in mytime.entries(monday, monday + dt.timedelta(days=6))]
    account = jira.me()["accountId"]
    issues, phases, approvals, seen, planned, lines, items = {}, {}, {}, set(), {}, [], []
    # (day, current key) -> the key it is logged under, which is older when the ticket has moved since
    taken = {}
    for done in logged:
        if done["date"] in {e["date"] for e in entries}:
            current = _issue(jira, done["ticket"], issues)
            taken[(done["date"], current["key"] if current else done["ticket"])] = done["ticket"]
    for e in entries:
        where, date, key, hours = e["where"], e["date"], e["ticket"], e["hours"]
        if e["day"].weekday() >= 5:
            errors.append(f"{where}: weekend")
        if e["day"] > today:
            errors.append(f"{where}: in the future")
        if (date, key) in taken:
            before = taken[(date, key)]
            errors.append(f"{where}: already logged that day" + (f", as {before}" if before != key else ""))
        if (date, key) in seen:
            errors.append(f"{where}: twice in the plan")
        seen.add((date, key))
        planned[date] = planned.get(date, 0) + (hours or 0)
        issue = _issue(jira, key, issues)
        if issue is None:
            errors.append(f"{where}: no such ticket, or you cannot see it")
            continue
        if issue["key"] != key:
            errors.append(f"{where}: this ticket is now {issue['key']}; use that key")
            continue
        fields = issue["fields"]
        if key in leave_kinds:
            why = _not_a_leave_ticket(fields, account)
            if why:
                errors.append(f"{where}: stored as your {leave_kinds[key]} ticket but cannot be one: {why}; "
                              "store the right one with adria mytime leave")
        elif (fields.get("assignee") or {}).get("accountId") != account:
            errors.append(f"{where}: not assigned to you")
        project = fields["project"]["key"]
        locked = _locked_week(mytime, project, monday_of(e["day"]), account, approvals)
        if locked:
            errors.append(f"{where}: {locked}")
        try:
            line, note = _budget_line(mytime, key, project, phases, e["budgetLine"])
        except Refused as reason:
            errors.append(f"{where}: {reason}")
            continue
        if hours is None:
            continue
        kind = LEAVE_TYPES[leave_kinds[key]] if key in leave_kinds else e["type"]
        payload = {
            "issue": {"key": key, "value": key, "label": f"{key} {fields['summary']}", "summary": fields["summary"],
                      "type": fields["issuetype"]["name"], "created": fields["created"],
                      "parentKey": (fields.get("parent") or {}).get("key")},
            "spentTimeDate": date, "timeSpent": f"{hours}h", "timeSpentInHours": hours, "phase": line,
            "type": {"value": kind, "label": TYPES[kind]}, "description": e["description"], "projectKey": project}
        shown = f"{date} {key} {hours}h {TYPES.get(kind) or kind} [{_inside(line['label'])}] | {e['description']}{note}"
        if key in leave_kinds:  # the one entry on a ticket that is not the user's: say which and whose
            holder = "you" if fields.get("assignee") else "nobody"
            shown += f' | leave ticket "{printable(fields["summary"])}", assigned to {holder}'
        lines.append(shown)
        items.append((f"{date} {key} {hours}h", "SaveImputation", payload))
    for date, hours in sorted(planned.items()):
        already = _total([e for e in logged if e["date"] == date])
        if already + hours > DAY_HOURS:
            errors.append(f"{date}: {already}h logged + {hours}h planned is over {DAY_HOURS}h")
        lines.append(f"  {date}: {already}h logged + {hours}h planned = {already + hours}h")
    if errors:
        raise Refused(list(dict.fromkeys(errors)))
    return Batch(lines, items)


def log_bytes(batch):
    """The requests exactly as they will be sent, in send order."""
    return json.dumps([[function_key, payload] for _, function_key, payload in batch.items], sort_keys=True).encode()


def send_log(mytime, batch, out):
    """One SaveImputation per entry, then read the weeks back. On a dry run, print the calls and send none."""
    _send(mytime, batch.items, lambda label, payload: f"written {label}", out)
    if mytime.dry_run:
        return
    days = {p["spentTimeDate"] for _, _, p in batch.items}
    try:
        after = [e for monday in sorted({monday_of(dt.date.fromisoformat(d)) for d in days})
                 for e in mytime.entries(monday, monday + dt.timedelta(days=6))]
        held = {(e["date"], e["ticket"], e["hours"]) for e in after}
        missing = [label for label, _, p in batch.items
                   if (p["spentTimeDate"], p["issue"]["key"], p["timeSpentInHours"]) not in held]
        if missing:
            raise MyTimeError(f"it does not show: {', '.join(missing)}")
        out("read back: " + ", ".join(f"{d} {_total([e for e in after if e['date'] == d])}h" for d in sorted(days)))
    except (Exception, KeyboardInterrupt) as e:
        raise Partial([f"written {label}" for label, _, _ in batch.items], f"read back failed: {_why(e)}") from e


# ---------- submitting a week ----------

EARLIER_WEEKS = 10   # how far back to look for who received the user's last submitted week

def _recipient(mytime, project, monday, account, emails):
    """-> (the person the project's week goes to, how to show them). The one team lead other than the user. When
    MyTime gives no account for the lead it records, whoever received the user's latest earlier week, named as such.
    `emails`: the user's own, in lower case, since a lead can be recorded by email."""
    leads = {t["responsable"] for t in mytime.teams_of(account, project) if t.get("responsable")}
    others = {lead for lead in leads if lead != account and str(lead).lower() not in emails}
    if leads and not others:
        raise Refused("you are the team lead: your own week is submitted in MyTime itself")
    if len(others) != 1:
        raise Refused(f"expected one team lead, found {len(others)}")
    lead = others.pop()
    found = mytime.reviewer(lead)
    if found is None:
        found, week = _last_recipient(mytime, project, monday, account)
        if found:
            return found, (f"{found['displayName']}, who received your week of {week} "
                           "(MyTime gives no account for the team lead it records)")
        raise Refused(f"MyTime gives no account for the team lead it records ({lead}), so there is nobody to "
                      "send to: submit this week in MyTime itself, or ask for the team's lead to be corrected")
    return found, f"team lead {found['displayName']}"


def _last_recipient(mytime, project, monday, account):
    """-> (person, monday) from the latest week submitted in the EARLIER_WEEKS before `monday`, else (None, None).
    Only that one week counts: an older one could name somebody who has since been replaced."""
    for back in range(1, EARLIER_WEEKS + 1):
        week = monday - dt.timedelta(weeks=back)
        submitted, person = mytime.submitted_to(project, week, account)
        if submitted:
            usable = isinstance(person, str) and person and person != account
            found = mytime.reviewer(person) if usable else None
            return (found, week) if found else (None, None)
    return None, None


def _project_week(mytime, project, monday, account, emails, logged):
    """-> (line to show, SaveApprobation payload) for one project not yet submitted."""
    lead, shown = _recipient(mytime, project, monday, account, emails)
    rows = mytime.project_imputations(account, project, monday, monday + dt.timedelta(days=6))
    mine = [e for e in logged if _project_of(e["ticket"]) == project]
    hours = sum(row["timeSpentInHours"] for row in rows)
    # the same entries, day for day: a read of another week can have the same count and hours
    sent = sorted((str(r.get("spentTimeDate")), str(r.get("issueKey")), float(r["timeSpentInHours"])) for r in rows)
    if sent != sorted((e["date"], e["ticket"], float(e["hours"])) for e in mine):
        raise Refused(f"MyTime's two reads of the week disagree: {len(mine)} entries, {_total(mine)}h in the week, "
                      f"{len(rows)} entries, {hours:g}h to be submitted, compared by day, ticket and hours")
    payload = {"reviewer": {"id": lead["accountId"], "value": lead["accountId"], "label": lead["displayName"]},
               "projectKey": project, "period": date_slashes(monday), "status": "WAITING_FOR_APPROVAL",
               "imputations": rows, "accountId": account}
    return f"{project}: {len(rows)} entries, {_total(mine)}h -> {shown}", payload


def prepare_submit(jira, mytime, day):
    """Check the week holding `day` can be submitted. -> the Batch of SaveApprobation calls, one per project not
    yet submitted. Reads only, and every refusal is here: a submission cannot be taken back."""
    monday = monday_of(day)
    logged = mytime.entries(monday, monday + dt.timedelta(days=6))
    short = []
    for i in range(5):
        date = (monday + dt.timedelta(days=i)).isoformat()
        hours = _total([e for e in logged if e["date"] == date])
        if hours != DAY_HOURS:
            short.append(f"{date} {hours}h")
    if short:
        raise Refused(f"the week of {monday} is not full, every weekday needs exactly {DAY_HOURS}h: {', '.join(short)}")
    me = jira.me()
    account = me["accountId"]
    emails = {str(email).lower() for email in (me.get("emailAddress"), jira.client.email) if email}
    lines, items, errors = [f"week of {monday}: {_total(logged)}h"], [], []
    for project in sorted({_project_of(e["ticket"]) for e in logged}):
        try:
            status = mytime.approval(project, monday, account)
            if status is not None:
                lines.append(f"{project}: already submitted ({status}), skipped")
                continue
            line, payload = _project_week(mytime, project, monday, account, emails, logged)
        except Refused as reason:
            text = "; ".join(reason.reasons)
            errors.append(text if text.startswith(f"{project}:") else f"{project}: {text}")
            continue
        lines.append(line)
        items.append((f"{project} week of {monday}", "SaveApprobation", payload))
    if errors:
        raise Refused(errors)
    return Batch(lines, items, monday)


def submission_bytes(batch):
    """What would be sent, in a canonical form: the same whatever order MyTime lists the entries in."""
    payloads = [{**p, "imputations": sorted(json.dumps(row, sort_keys=True) for row in p["imputations"])}
                for _, _, p in batch.items]
    return json.dumps(payloads, sort_keys=True).encode()


def send_submission(mytime, batch, out):
    """One SaveApprobation per project, each read back. On a dry run, print the calls and send none."""
    def confirm(label, payload):
        status = mytime.approval(payload["projectKey"], batch.monday, payload["accountId"])
        if status is None:
            raise MyTimeError("the read back shows no approval")
        return f"submitted {label}: status {status}"

    _send(mytime, batch.items, confirm, out)
