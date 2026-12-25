# adria-bt

Role-aware Claude Code skills for teams on Jira, Bitbucket and MyTime: grill an idea, turn it into a spec, split it into tickets, build it, open the pull request and log the time.

Author: Aimrane Essakhi. Private repository; see [LICENSE](LICENSE).

## Status

Milestone 1 of 6: the CLI core. The skills come next. The design, the build order and what is still unverified are in [docs/design.md](docs/design.md).

## The CLI

Python 3, standard library only.

```
python cli/adria.py auth set jira            # store your Jira API token
python cli/adria.py project show             # project and module for the current folder
python cli/adria.py ticket mine              # my open tickets
python cli/adria.py ticket create PLAN.json --dry-run
python cli/adria.py ticket move KEY doing --dry-run
```

Every write command has `--dry-run`, which prints the exact requests and sends none. The CLI refuses to create epics or sub-tasks, to move a ticket it does not own, to move anything to done, and to update or delete anything.

Per-user configuration lives in `~/.claude/adria-bt/`, outside this repository.

## Tests

```
python -m unittest discover -s tests -t .
```
