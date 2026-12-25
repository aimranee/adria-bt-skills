# adria-bt

Role-aware Claude Code skills for teams on Jira, Bitbucket and MyTime: challenge an idea, turn it into a spec, split it into tickets, build it, open the pull request and log the time.

Author: Aimrane Essakhi. Private repository; see [LICENSE](LICENSE).

## Status

Milestones 1 and 2 of 6 are done: the CLI core and `setup`. The ticket flow comes next. The design, the build order and what is still unverified are in [docs/design.md](docs/design.md).

## Install

```
claude plugin marketplace add aimranee/adria-bt-skills
claude plugin install adria-bt@aimranee
```

Then open a product folder and run `/adria-bt:setup`.

## The CLI

Python 3, standard library only.

```
python cli/adria.py auth open jira           # open the page where the API token is created
python cli/adria.py auth set jira --from-clipboard   # check the copied token, store it, clear the clipboard
python cli/adria.py setup [PATH] [--dry-run] # configure a product folder from Jira, MyTime and git history
python cli/adria.py status [PATH]            # what is configured for the folder, what is missing
python cli/adria.py project show             # project and module for the current folder
python cli/adria.py ticket mine              # my open tickets
python cli/adria.py ticket create PLAN.json --dry-run
python cli/adria.py ticket move KEY doing --dry-run
```

`setup` works everything out itself and asks only what it cannot infer: the answers go back as `--set key=value`. `bin/adria` and `bin/adria.cmd` run the same CLI as a plain `adria` command. MyTime is only ever read.

Every write command has `--dry-run`, which prints the exact requests and sends none. The CLI refuses to create epics or sub-tasks, to move a ticket it does not own, to move anything to done, and to update or delete anything.

Per-user configuration lives in `~/.claude/adria-bt/`, outside this repository.

## Tests

```
python -m unittest discover -s tests -t .
```
