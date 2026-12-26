"""The code-flow reads (branch, commit, pr) through main(): names, messages and links from the stored conventions."""
import json
import unittest
from unittest import mock

from adria_bt import commands, config, setup as S
from adria_bt.jira import Jira

from .fake_git import BACKEND, FRONTEND, FakeGit, backend, frontend
from .test_commands_setup import TOKEN, CommandCase


class FlowCase(CommandCase):
    """A folder configured by setup: backend `{key}: {summary}`, frontend `({key}) Demo-App : {summary}`,
    both with branches `{type}/{key}-{summary}`."""

    def setUp(self):
        super().setUp()
        config.save_credentials("jira", "me@test", TOKEN)
        code, out = self.run_main("setup", ".")
        self.assertEqual(code, 0, out)
        patcher = mock.patch.object(commands, "_jira", lambda dry_run=False: Jira(self.fake.client(), dry_run=dry_run))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.fake.calls.clear()

    def ticket(self, key="DEMO-12", summary="Demo-App: Add the export button", **fields):
        self.fake.issues[key]["fields"].update(summary=summary, **fields)

    def templates(self, remote=BACKEND, **changes):
        path = self.home / "repos.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data[remote].update(changes)
        path.write_text(json.dumps(data), encoding="utf-8")

    def lines(self, *argv):
        code, out = self.run_main(*argv)
        self.assertEqual(code, 0, out)
        return out.rstrip("\n").split("\n")


class Branch(FlowCase):
    def test_one_name_per_repository_from_its_template(self):
        self.ticket()
        self.assertEqual(self.lines("branch", "DEMO-12"), [
            "DEMO-12: Demo-App: Add the export button (Story, To Do)",
            "  demo-backend: feature/DEMO-12-add-the-export-button",
            "  demo-frontend: feature/DEMO-12-add-the-export-button"])
        self.assertEqual(len(self.fake.calls), 1, "one read of the ticket")
        self.assertEqual(self.fake.writes, [])

    def test_a_bug_is_a_bugfix_and_type_overrides(self):
        self.ticket(issuetype={"name": "Bug", "hierarchyLevel": 0})
        self.assertIn("  demo-backend: bugfix/DEMO-12-add-the-export-button", self.lines("branch", "DEMO-12"))
        self.assertIn("  demo-backend: hotfix/DEMO-12-add-the-export-button",
                      self.lines("branch", "DEMO-12", "--type", "hotfix"))

    def test_a_french_bug_type_is_a_bugfix_too(self):
        for name, word in (("Bogue", "bugfix"), ("ANOMALIE", "bugfix"), ("Récit", "feature")):
            self.ticket(issuetype={"name": name, "hierarchyLevel": 0})
            self.assertIn(f"  demo-backend: {word}/DEMO-12-add-the-export-button", self.lines("branch", "DEMO-12"), name)

    def test_a_title_cannot_break_the_lines_of_the_branch_or_the_pull_request(self):
        self.ticket(summary="Demo-App: Add\u2028the\x1b export\u202e button")
        self.assertEqual(self.lines("branch", "DEMO-12")[0], "DEMO-12: Demo-App: Add the export button (Story, To Do)")
        self.git = FakeGit(backend())
        self.git.on["demo-backend"] = "feature/DEMO-12-add-the-export-button"
        lines = self.lines("pr", "link")
        self.assertIn("  ticket: DEMO-12 Demo-App: Add the export button", lines)
        self.assertIn("  title: DEMO-12: Add the export button", lines)

    def test_the_summary_is_an_ascii_slug_without_the_module_prefix(self):
        self.ticket(summary="Demo-App : Écran « Rôles » — l'accès à l'œuvre (v2)")
        self.assertIn("  demo-backend: feature/DEMO-12-ecran-roles-l-acces-a-l-oeuvre-v2",
                      self.lines("branch", "DEMO-12"))

    def test_an_english_contraction_stays_one_word(self):
        self.ticket(summary="Demo-App: Show what can't be read in the user\u2019s list")
        self.assertIn("  demo-backend: feature/DEMO-12-show-what-cant-be-read-in-the-users-list",
                      self.lines("branch", "DEMO-12"))

    def test_a_long_summary_is_cut_between_words_at_50_characters(self):
        self.ticket(summary="Demo-App: " + "alpha bravo charlie delta echo foxtrot golf hotel india juliett")
        name = self.lines("branch", "DEMO-12")[1].split(": ", 1)[1]
        self.assertEqual(name, "feature/DEMO-12-alpha-bravo-charlie-delta-echo-foxtrot-golf-hotel")
        self.ticket(summary="x" * 80)
        self.assertEqual(self.lines("branch", "DEMO-12")[1], "  demo-backend: feature/DEMO-12-" + "x" * 50)

    def test_the_sprint_number_comes_from_the_tickets_active_sprint(self):
        self.templates(branch="{type}/sprint{sprint}/{key}-{summary}")
        self.ticket(customfield_1=[{"id": 6, "name": "Sprint 6", "state": "closed"},
                                   {"id": 7, "name": "Demo Sprint 28", "state": "active"}])
        self.assertIn("  demo-backend: feature/sprint28/DEMO-12-add-the-export-button", self.lines("branch", "DEMO-12"))

    def test_without_an_active_sprint_the_placeholder_stays_and_sprint_supplies_it(self):
        self.templates(branch="{type}/sprint{sprint}/{key}-{summary}")
        for sprints in (None, [{"id": 7, "name": "Hardening", "state": "active"}]):
            self.ticket(customfield_1=sprints)
            lines = self.lines("branch", "DEMO-12")
            self.assertIn("  demo-backend: feature/sprint{sprint}/DEMO-12-add-the-export-button", lines)
            self.assertEqual(lines[-1], "missing: the sprint number (DEMO-12 is in no active sprint whose name ends "
                                        "in a number); pass --sprint N")
        self.assertIn("  demo-backend: feature/sprint30/DEMO-12-add-the-export-button",
                      self.lines("branch", "DEMO-12", "--sprint", "30"))

    def test_a_summary_with_nothing_usable_is_not_guessed(self):
        self.ticket(summary="Demo-App: ???")
        lines = self.lines("branch", "DEMO-12")
        self.assertIn("  demo-backend: feature/DEMO-12-{summary}", lines)
        self.assertTrue(lines[-1].startswith("missing: the summary words"), lines[-1])

    def test_a_rendered_name_is_detected_back_as_its_template(self):
        keys = S.key_pattern({"DEMO"})
        for template in ("{type}/{key}-{summary}", "{type}/{key}_{summary}", "{key}-{summary}", "{type}/{key}",
                         "{type}/sprint{sprint}/{key}-{summary}", "{type}/{summary}"):
            self.templates(branch=template)
            self.ticket(summary="Demo-App: Fix the 2 tests of DEMO-3")
            name = self.lines("branch", "DEMO-12", "--sprint", "4")[1].split(": ", 1)[1]
            self.assertEqual(S.branch_template(name, keys), template, name)

    def test_someone_elses_ticket_or_another_module_warns_first_and_still_prints(self):
        self.ticket(assignee={"accountId": "acc-other"})
        lines = self.lines("branch", "DEMO-12")
        self.assertEqual(lines[0], "warning: DEMO-12 is not assigned to you")
        self.assertIn("  demo-backend: feature/DEMO-12-add-the-export-button", lines)
        self.ticket(assignee=None, parent="DEMO-5")
        self.assertEqual(self.lines("branch", "DEMO-12")[0],
                         "warning: DEMO-12 is not assigned to you and is not in module Demo-App (epic DEMO-1)")

    def test_a_repository_without_a_branch_template_says_so(self):
        self.ticket()
        self.templates(remote=FRONTEND, branch=None)
        self.assertEqual(self.lines("branch", "DEMO-12")[2],
                         "  demo-frontend: no branch template stored; run: adria setup")

    def test_an_unconfigured_folder_is_the_usual_error_and_reads_nothing(self):
        self.git = FakeGit(S.Repo(backend().path, "bitbucket.org/acme/other", [], []))
        code, out = self.run_main("branch", "DEMO-12")
        self.assertEqual(code, 3)
        self.assertEqual(out, "error: no configured module for bitbucket.org/acme/other; run setup\n")
        self.assertEqual(self.fake.calls, [])


class CommitMessage(FlowCase):
    def test_each_repository_gets_its_own_subject_and_the_text_is_unchanged(self):
        self.assertEqual(self.lines("commit", "message", "DEMO-12", "--summary", "Add the Export {key} button."), [
            "demo-backend: DEMO-12: Add the Export {key} button.",
            "demo-frontend: (DEMO-12) Demo-App : Add the Export {key} button."])
        self.assertEqual(self.fake.calls, [], "neither template needs the ticket")

    def test_the_ticket_is_read_once_only_when_a_template_needs_type_or_sprint(self):
        self.templates(commit="({type}/Demo-App: sprint{sprint}/{key}): {summary}")
        self.templates(remote=FRONTEND, commit="{type}({key}): {summary}")
        self.ticket(issuetype={"name": "Bug", "hierarchyLevel": 0},
                    customfield_1=[{"id": 7, "name": "Sprint 28", "state": "active"}])
        self.assertEqual(self.lines("commit", "message", "DEMO-12", "--summary", "Fix it"), [
            "demo-backend: (bugfix/Demo-App: sprint28/DEMO-12): Fix it",
            "demo-frontend: bugfix(DEMO-12): Fix it"])
        self.assertEqual(len(self.fake.calls), 1)
        self.fake.calls.clear()
        self.assertEqual(self.lines("commit", "message", "DEMO-12", "--summary", "Fix it", "--type", "fix",
                                    "--sprint", "29")[1], "demo-frontend: fix(DEMO-12): Fix it")
        self.assertEqual(self.fake.calls, [])

    def test_a_missing_sprint_is_named_and_not_guessed(self):
        self.templates(commit="(sprint{sprint}/{key}): {summary}")
        lines = self.lines("commit", "message", "DEMO-12", "--summary", "Fix it")
        self.assertEqual(lines[0], "demo-backend: (sprint{sprint}/DEMO-12): Fix it")
        self.assertIn("pass --sprint N", lines[-1])

    def test_a_repository_without_a_commit_template_says_so(self):
        self.templates(remote=FRONTEND, commit=None)
        self.assertEqual(self.lines("commit", "message", "DEMO-12", "--summary", "Fix it")[1],
                         "demo-frontend: no commit template stored; run: adria setup")

    def test_an_empty_or_two_line_summary_is_a_usage_error(self):
        for text in ("  ", "one\ntwo"):
            with self.assertRaises(SystemExit) as stop, mock.patch("sys.stderr"):
                self.run_main("commit", "message", "DEMO-12", "--summary", text)
            self.assertEqual(stop.exception.code, 1)


class CommitCheck(FlowCase):
    def setUp(self):
        super().setUp()
        self.git = FakeGit(backend())
        self.git.on["demo-backend"] = "feature/DEMO-12-add-the-export-button"

    def check(self, message):
        return self.lines("commit", "check", "--message", message)

    def test_a_fitting_message_is_ok(self):
        self.assertEqual(self.check("DEMO-12: Add the export button"), ["ok"])
        self.assertEqual(self.check("DEMO-12: Add it\n\nAlso see DEMO-9, and why."), ["ok"], "only the subject")
        self.assertEqual(self.fake.calls, [])

    def test_a_subject_that_does_not_fit_shows_the_template_and_a_fitting_one(self):
        self.assertEqual(self.check("DEMO-12 add the button"), [
            'warning: the subject does not fit the commit template of demo-backend, "{key}: {summary}"; '
            'for example "DEMO-12: Say what changed"'])

    def test_a_subject_without_a_key(self):
        lines = self.check("add the button")
        self.assertIn("warning: the subject has no ticket key", lines)
        self.assertEqual(len(lines), 2)

    def test_a_key_of_another_project(self):
        self.assertEqual(self.check("OTHER-5: Add it"), ["warning: OTHER-5 is not a DEMO ticket"])

    def test_a_key_that_differs_from_the_branch(self):
        self.assertEqual(self.check("DEMO-9: Add it"), [
            "warning: the subject says DEMO-9 but the branch feature/DEMO-12-add-the-export-button is for DEMO-12"])

    def test_without_a_key_in_the_branch_any_ticket_of_the_project_is_fine(self):
        for branch in ("feature/add-it", "develop", None):
            self.git.on["demo-backend"] = branch
            self.assertEqual(self.check("DEMO-9: Add it"), ["ok"], branch)

    def test_merges_reverts_and_fixups_are_not_checked(self):
        for message in ("Merge branch 'develop' into x", "Merged in feature/x (pull request #1)",
                        'Revert "DEMO-9: Add it"', "fixup! whatever", "squash! whatever", "amend! whatever"):
            self.assertEqual(self.check(message), ["ok"], message)

    def test_type_and_sprint_templates_are_matched(self):
        self.templates(commit="({type}/Demo-App: sprint{sprint}/{key}): {summary}")
        self.assertEqual(self.check("(bugfix/Demo-App: sprint28/DEMO-12): Fix it"), ["ok"])
        self.assertIn('for example "(feature/Demo-App: sprint1/DEMO-12): Say what changed"',
                      self.check("(bugfix/Demo-App: sprint/DEMO-12): Fix it")[0])

    def test_no_stored_template_is_said(self):
        self.templates(commit=None)
        self.assertEqual(self.check("whatever"), [
            "warning: no commit template is stored for demo-backend, so the message is not checked; run: adria setup"])

    def test_a_folder_with_several_repositories_asks_for_one(self):
        self.git = FakeGit(backend(), frontend())
        code, out = self.run_main("commit", "check", "--message", "DEMO-1: x")
        self.assertEqual(code, 3)
        self.assertEqual(out, "error: . holds several repositories (demo-backend, demo-frontend); "
                              "give the folder of one\n")


WORK = "feature/DEMO-12-add-the-export-button"
ENCODED = "feature%2FDEMO-12-add-the-export-button"


class PullRequestLink(FlowCase):
    def setUp(self):
        super().setUp()
        self.ticket()
        self.git.on = {"demo-backend": WORK, "demo-frontend": "develop"}

    def test_a_repository_on_a_work_branch_gets_everything_to_open_the_pull_request(self):
        self.assertEqual(self.lines("pr", "link"), [
            f"demo-backend: {WORK} -> develop",
            "  ticket: DEMO-12 Demo-App: Add the export button",
            "  title: DEMO-12: Add the export button",
            f"  open: https://bitbucket.org/acme/demo-backend/pull-requests/new?source={ENCODED}&dest=develop&t=1",
            f"  pushed: no (run: git push -u origin {WORK})"])
        self.assertEqual(len(self.fake.calls), 1)
        self.assertEqual(self.fake.writes, [])

    def test_one_block_per_repository_and_one_read_per_ticket(self):
        self.git.on["demo-frontend"] = WORK
        lines = self.lines("pr", "link")
        self.assertIn(f"demo-frontend: {WORK} -> develop", lines)
        self.assertIn("  title: (DEMO-12) Demo-App : Add the export button", lines)
        self.assertEqual(len(self.fake.calls), 1)

    def test_what_is_pushed_comes_from_local_git(self):
        cases = {(0, 0): "  pushed: yes",
                 (2, 0): f"  pushed: no, 2 commit(s) not on the remote (run: git push origin {WORK})",
                 (0, 1): "  pushed: yes (the remote has 1 commit(s) this clone does not)",
                 (2, 1): "  pushed: no, 2 commit(s) not on the remote, which has 1 this clone does not; "
                         "pull or rebase first"}
        for state, want in cases.items():
            self.git.sync["demo-backend"] = state
            self.assertEqual(self.lines("pr", "link")[-1], want, state)

    def test_a_branch_name_a_shell_would_read_is_quoted_in_the_command(self):
        self.git.on["demo-backend"] = "feature/DEMO-12-a;rm"
        self.assertEqual(self.lines("pr", "link")[-1], "  pushed: no (run: git push -u origin 'feature/DEMO-12-a;rm')")

    def test_without_develop_the_base_is_the_default_branch(self):
        self.git = FakeGit(backend(branches=["main", "old"]))
        self.git.on["demo-backend"] = WORK
        self.assertEqual(self.lines("pr", "link")[0], f"demo-backend: {WORK} -> main")
        self.git.heads["demo-backend"] = "trunk"
        self.assertEqual(self.lines("pr", "link")[0], f"demo-backend: {WORK} -> trunk")

    def test_base_overrides_and_an_unknown_base_asks_for_it(self):
        lines = self.lines("pr", "link", "--base", "release/2")
        self.assertIn(f"demo-backend: {WORK} -> release/2", lines)
        self.assertIn("demo-frontend: on develop, not a work branch", lines)
        self.assertIn("dest=release%2F2&t=1", lines[3])
        self.git = FakeGit(backend(branches=[]))
        self.git.on["demo-backend"] = WORK
        self.assertEqual(self.lines("pr", "link"),
                         [f"demo-backend: on {WORK}, but no base branch is found; pass --base NAME"])

    def test_nothing_to_open_and_branches_that_are_no_work_branch(self):
        self.git.on = {"demo-backend": "develop", "demo-frontend": "develop"}
        self.assertEqual(self.lines("pr", "link"), ["nothing to open: no repository is on a work branch"])
        self.git.on = {"demo-backend": "master"}
        self.assertEqual(self.lines("pr", "link"), [
            "demo-backend: on master, not a work branch",
            "demo-frontend: not on a branch",
            "nothing to open: no repository is on a work branch"])
        self.assertEqual(self.fake.calls, [])

    def test_no_push_command_is_ever_printed_for_a_protected_branch(self):
        for source, base, head in (("main", "develop", None), ("master", "develop", None), ("develop", "main", None),
                                   ("main", None, None), ("trunk", "develop", "trunk"), ("trunk", None, "trunk")):
            self.git = FakeGit(backend(branches=["develop", "main", "master", "trunk"]))
            self.git.on["demo-backend"] = source
            if head:
                self.git.heads["demo-backend"] = head
            lines = self.lines("pr", "link", *(["--base", base] if base else []))
            self.assertEqual(lines, [f"demo-backend: on {source}, not a work branch",
                                     "nothing to open: no repository is on a work branch"], (source, base))
        self.assertEqual(self.fake.calls, [])

    def test_a_branch_without_a_key_asks_for_the_ticket(self):
        self.git.on["demo-backend"] = "feature/add-the-export-button"
        lines = self.lines("pr", "link")
        self.assertIn("  ticket: no DEMO key in the branch name; pass --ticket KEY", lines)
        self.assertFalse([l for l in lines if l.startswith("  title:")])
        self.assertEqual(self.fake.calls, [])
        self.assertIn("  title: DEMO-12: Add the export button", self.lines("pr", "link", "--ticket", "DEMO-12"))

    def test_a_ticket_that_does_not_exist_still_leaves_the_link(self):
        self.git.on["demo-backend"] = "feature/DEMO-999-gone"
        lines = self.lines("pr", "link")
        self.assertIn("  ticket: DEMO-999 could not be read (HTTP 404)", lines)
        self.assertTrue(any(l.startswith("  open: https://") for l in lines))

    def test_the_title_follows_the_commit_template(self):
        self.templates(commit="({type}/sprint{sprint}/{key}): {summary}")
        lines = self.lines("pr", "link")
        self.assertIn("  title: (feature/sprint{sprint}/DEMO-12): Add the export button", lines)
        self.assertIn("pass --sprint N", lines[-1])
        self.assertIn("  title: (fix/sprint28/DEMO-12): Add the export button",
                      self.lines("pr", "link", "--type", "fix", "--sprint", "28"))
        self.templates(commit=None)
        self.assertIn("  title: no commit template stored; run: adria setup", self.lines("pr", "link"))

    def test_another_host_has_no_known_link(self):
        remote = "git.example.test/acme/demo-backend"
        path = self.home / "projects" / "DEMO.json"
        path.write_text(path.read_text(encoding="utf-8").replace(BACKEND, remote), encoding="utf-8")
        self.git = FakeGit(S.Repo(backend().path, remote, [], ["develop"]))
        self.git.on["demo-backend"] = WORK
        lines = self.lines("pr", "link")
        self.assertEqual(lines[0], f"demo-backend: {WORK} -> develop")
        self.assertIn("  open: no pull request link is known for git.example.test", lines)


if __name__ == "__main__":
    unittest.main()
