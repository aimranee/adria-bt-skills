"""The code-flow reads (branch, commit, pr) through main(): names, messages and links from the stored conventions."""
import contextlib
import copy
import io
import json
import unittest
from unittest import mock

from adria_bt import commands, config, flow, setup as S
from adria_bt.jira import Jira

from .fake_git import BACKEND, FRONTEND, FakeGit, backend, frontend
from .fake_jira import PROJECT
from .test_commands_setup import TOKEN, CommandCase


class FlowCase(CommandCase):
    """A configured machine and project, nothing stored for the repositories: their history gives backend
    `{key}: {summary}`, frontend `({key}) Demo-App : {summary}`, both with branches `{type}/{key}-{summary}`."""

    def setUp(self):
        super().setUp()
        config.save_credentials("jira", "me@test", TOKEN)
        code, out = self.run_main("setup")
        self.assertEqual(code, 0, out)
        config.write_json(self.home / "projects" / "DEMO.json", copy.deepcopy(PROJECT))
        self.fake.calls.clear()

    def ticket(self, key="DEMO-12", summary="Demo-App: Add the export button", **fields):
        self.fake.issues[key]["fields"].update(summary=summary, **fields)

    def templates(self, remote=BACKEND, **changes):
        path = self.home / "repos.json"
        data = config.read_json(path)
        data.setdefault(remote, {}).update(changes)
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

    def test_a_cut_does_not_leave_a_lone_letter_at_the_end(self):
        self.ticket(summary="Demo-App: Ajouter le nombre de rapports envoyés dans l'e-mail de rapport")
        self.assertIn("  demo-backend: feature/DEMO-12-ajouter-le-nombre-de-rapports-envoyes-dans",
                      self.lines("branch", "DEMO-12"))
        self.ticket(summary="Demo-App: Move to plan b")   # not cut: the letter is the ticket's own word
        self.assertIn("  demo-backend: feature/DEMO-12-move-to-plan-b", self.lines("branch", "DEMO-12"))

    def test_a_service_desk_title_has_no_module_prefix(self):
        # a client writes it: what stands before the colon is what the ticket is about
        self.fake.project_types["DEMO"] = "service_desk"
        self.ticket(summary="Excel report: the file has to be repaired")
        self.assertIn("  demo-backend: feature/DEMO-12-excel-report-the-file-has-to-be-repaired",
                      self.lines("branch", "DEMO-12"))
        self.git = FakeGit(backend())
        self.git.on["demo-backend"] = "feature/DEMO-12-excel-report"
        self.assertIn("  title: DEMO-12: Excel report: the file has to be repaired", self.lines("pr", "link"))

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

    def test_someone_elses_ticket_warns_first_and_still_prints(self):
        self.ticket(assignee={"accountId": "acc-other"}, parent="DEMO-5")
        lines = self.lines("branch", "DEMO-12")
        self.assertEqual(lines[0], "warning: DEMO-12 is not assigned to you")
        self.assertIn("  demo-backend: feature/DEMO-12-add-the-export-button", lines)

    def without_a_branch_in_the_history(self):
        self.git = FakeGit(backend(), frontend(branches=["develop"]))

    def test_a_repository_without_a_branch_template_says_so(self):
        self.ticket()
        self.without_a_branch_in_the_history()
        self.assertEqual(self.lines("branch", "DEMO-12")[2],
                         "  demo-frontend: no branch template stored or found in the history; run: "
                         "adria repo set --repo demo-frontend --branch TEMPLATE")

    def test_a_stored_template_wins_over_the_history(self):
        self.ticket()
        self.templates(branch="{key}/{summary}")
        self.assertEqual(self.lines("branch", "DEMO-12")[1:], [
            "  demo-backend: DEMO-12/add-the-export-button",
            "  demo-frontend: feature/DEMO-12-add-the-export-button"])

    def test_the_tickets_key_names_the_project_which_is_detected_at_first_use(self):
        self.fake.add_ticket("OTHER-7", "Admin: Export it", project="OTHER")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            lines = self.lines("branch", "OTHER-7")
        self.assertIn("  demo-backend: feature/OTHER-7-export-it", lines, "the title's own prefix is stripped")
        self.assertIn("project OTHER: settings read from Jira and kept in", err.getvalue())
        self.assertTrue((self.home / "projects" / "OTHER.json").exists())
        self.assertEqual(self.fake.writes, [])

    def test_a_folder_without_a_repository_that_has_an_origin_is_an_error_and_reads_nothing(self):
        for repos in ([], [S.Repo(backend().path, None, [], [])]):
            self.git = FakeGit(*repos)
            code, out = self.run_main("branch", "DEMO-12")
            self.assertEqual((code, out), (3, "error: .: no git repository with an origin remote here or in its "
                                              "sub-folders\n"))
        self.assertEqual(self.fake.calls, [])


class CommitMessage(FlowCase):
    def test_each_repository_gets_its_own_subject_and_the_text_is_unchanged(self):
        self.assertEqual(self.lines("commit", "message", "DEMO-12", "--summary", "Add the Export {key} button."), [
            "demo-backend: DEMO-12: Add the Export {key} button.",
            "demo-frontend: (DEMO-12) Demo-App : Add the Export {key} button."])
        self.assertEqual(self.fake.calls, [], "neither template needs the ticket")
        (self.home / "projects" / "DEMO.json").unlink()
        self.lines("commit", "message", "DEMO-12", "--summary", "Fix it")
        self.assertEqual(self.fake.calls, [], "nor the project")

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
        self.git = FakeGit(backend(), frontend(subjects=["wip"]))
        self.assertEqual(self.lines("commit", "message", "DEMO-12", "--summary", "Fix it")[1],
                         "demo-frontend: no commit template stored or found in the history; run: "
                         "adria repo set --repo demo-frontend --commit TEMPLATE")

    def test_an_empty_or_two_line_summary_is_a_usage_error(self):
        for text in ("  ", "one\ntwo"):
            with self.assertRaises(SystemExit) as stop, mock.patch("sys.stderr"):
                self.run_main("commit", "message", "DEMO-12", "--summary", text)
            self.assertEqual(stop.exception.code, 1)


class TypeWord(FlowCase):
    """A type that does not say whether it is a bug is put to the user, and the word the branch was made with is the one
    the commits and the pull request keep."""

    UNSURE = 'type: to confirm, "Incident" does not say whether it is a bug'

    def kind(self, name):
        self.ticket(issuetype={"name": name, "hierarchyLevel": 0})

    def on(self, branch):
        self.git = FakeGit(backend())
        self.git.on["demo-backend"] = branch
        self.templates(commit="{type}({key}): {summary}")

    def test_branch_says_when_the_type_word_is_a_guess(self):
        self.kind("Incident")
        lines = self.lines("branch", "DEMO-12")
        self.assertIn("  demo-backend: feature/DEMO-12-add-the-export-button", lines)
        self.assertEqual(lines[-1], self.UNSURE)
        self.assertNotIn(self.UNSURE, self.lines("branch", "DEMO-12", "--type", "bugfix"))
        self.templates(branch="{key}/{summary}")
        self.templates(remote=FRONTEND, branch="{key}/{summary}")
        self.assertNotIn(self.UNSURE, self.lines("branch", "DEMO-12"), "no template asks for the word")

    def test_a_known_type_is_not_asked_about(self):
        for name in ("Bug", "Bogue", "Anomalie", "Story", "Task", "T\u00e2che", "Improvement", "Am\u00e9lioration",
                     "New Feature", "Sub-task", "Subtask", "Sous-t\u00e2che", "R\u00e9cit", "Nouvelle fonctionnalit\u00e9"):
            self.kind(name)
            self.assertFalse([l for l in self.lines("branch", "DEMO-12") if l.startswith("type:")], name)

    def test_commit_message_takes_the_word_of_the_branch_and_reads_nothing(self):
        self.on("hotfix/DEMO-12-add-it")
        self.assertEqual(self.lines("commit", "message", "DEMO-12", "--summary", "Fix it"),
                         ["demo-backend: hotfix(DEMO-12): Fix it"])
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self.lines("commit", "message", "DEMO-12", "--summary", "Fix it", "--type", "chore"),
                         ["demo-backend: chore(DEMO-12): Fix it"])

    def test_a_branch_that_is_not_the_tickets_or_starts_otherwise_decides_nothing(self):
        for branch in ("hotfix/DEMO-123-add-it", "hotfix/XDEMO-12", "acme/hotfix/DEMO-12", "DEMO-12-hotfix",
                       "hotfixes/DEMO-12", "hotfix/add-it", "develop", None):
            self.on(branch)
            self.assertEqual(self.lines("commit", "message", "DEMO-12", "--summary", "Fix it"),
                             ["demo-backend: feature(DEMO-12): Fix it"], branch)

    def test_a_branch_without_any_key_decides_only_for_a_type_that_does_not_say(self):
        self.on("hotfix/add-it")
        for name, word in (("Incident", "hotfix"), ("Story", "feature"), ("Bug", "bugfix")):
            self.kind(name)
            self.assertEqual(self.lines("commit", "message", "DEMO-12", "--summary", "Fix it"),
                             [f"demo-backend: {word}(DEMO-12): Fix it"], name)
            self.assertIn(f"  title: {word}(DEMO-12): Add the export button",
                          self.lines("pr", "link", "--ticket", "DEMO-12"), name)
        self.kind("Incident")
        for branch in ("hotfix/DEMO-9-add-it", "add-it", "acme/hotfix/add-it"):
            self.on(branch)
            self.assertEqual(self.lines("commit", "message", "DEMO-12", "--summary", "Fix it"),
                             ["demo-backend: feature(DEMO-12): Fix it"], branch)

    def test_each_repository_has_the_word_of_its_own_branch(self):
        self.templates(commit="{type}({key}): {summary}")
        self.templates(remote=FRONTEND, commit="{type}({key}): {summary}")
        self.git.on = {"demo-backend": "fix/DEMO-12-add-it", "demo-frontend": "develop"}
        self.kind("Bug")
        self.assertEqual(self.lines("commit", "message", "DEMO-12", "--summary", "Fix it"),
                         ["demo-backend: fix(DEMO-12): Fix it", "demo-frontend: bugfix(DEMO-12): Fix it"])

    def test_the_pull_request_title_takes_it_too(self):
        self.on("refactor/DEMO-12_add-it")
        self.ticket()
        self.assertIn("  title: refactor(DEMO-12): Add the export button", self.lines("pr", "link"))
        self.assertIn("  title: chore(DEMO-12): Add the export button", self.lines("pr", "link", "--type", "chore"))
        self.on("DEMO-12-add-it")
        self.assertIn("  title: feature(DEMO-12): Add the export button", self.lines("pr", "link"))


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

    def test_a_key_of_a_project_that_cannot_be_seen(self):
        self.git.on["demo-backend"] = "develop"
        self.assertEqual(self.check("NOPE-5: Add it"), ["warning: NOPE-5 is not a ticket of a project you can see"])
        self.assertEqual(self.check("OTHER-5: Add it"), ["ok"], "any reachable project")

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

    def test_no_template_at_all_is_said(self):
        self.git = FakeGit(backend(subjects=["wip"]))
        self.assertEqual(self.check("whatever"), [
            "warning: no commit template is stored for demo-backend or found in its history, so the message is not "
            "checked; run: adria repo set --repo demo-backend --commit TEMPLATE"])

    def test_a_folder_with_several_repositories_asks_for_one(self):
        self.git = FakeGit(backend(), frontend())
        code, out = self.run_main("commit", "check", "--message", "DEMO-1: x")
        self.assertEqual(code, 3)
        self.assertEqual(out, "error: . holds several repositories (demo-backend, demo-frontend); "
                              "give the folder of one\n")


class RepoSetRefusals(CommandCase):
    def test_hidden_text_and_an_endless_template_are_refused(self):
        self.git = FakeGit(backend())
        for template in ("\x1b[2J{key}: {summary}", "{key}\u202e: {summary}", "{key}: " + "{summary}" * 400):
            code, _ = self.run_main("repo", "set", "--commit", template)
            self.assertNotEqual(code, 0, repr(template[:20]))
            self.assertFalse((self.home / "repos.json").exists())


class RepoSet(CommandCase):
    def stored(self):
        return config.read_json(self.home / "repos.json")

    def test_one_repository_needs_no_name(self):
        self.git = FakeGit(backend())
        code, out = self.run_main("repo", "set", "--commit", "{key} - {summary}")
        self.assertEqual(code, 0, out)
        self.assertEqual(out.splitlines(), ["set:", "  repos.demo-backend.commit = {key} - {summary}",
                                            "repository demo-backend: stored"])
        self.assertEqual(self.stored(), {BACKEND: {"commit": "{key} - {summary}"}})
        self.run_main("repo", "set", "--branch", "{type}/{key}")
        self.assertEqual(self.stored(), {BACKEND: {"commit": "{key} - {summary}", "branch": "{type}/{key}"}})

    def test_several_repositories_need_the_name_of_one(self):
        code, out = self.run_main("repo", "set", ".", "--branch", "{type}/{key}")
        self.assertEqual((code, out), (3, "error: this folder holds several repositories: pass --repo with one of "
                                          "demo-backend, demo-frontend\n"))
        code, out = self.run_main("repo", "set", ".", "--repo", "nope", "--branch", "{type}/{key}")
        self.assertEqual(code, 3)
        self.assertIn("no repository 'nope' here", out)
        self.assertFalse(self.home.exists())
        code, out = self.run_main("repo", "set", ".", "--repo", "demo-frontend", "--branch", "{type}/{key}")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.stored(), {FRONTEND: {"branch": "{type}/{key}"}})

    def test_a_dry_run_writes_nothing(self):
        self.git = FakeGit(backend())
        code, out = self.run_main("repo", "set", "--commit", "{key}: {summary}", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertTrue(out.startswith("dry run: nothing is written"))
        self.assertFalse(self.home.exists())

    def test_a_template_that_cannot_be_right_stores_nothing(self):
        self.git = FakeGit(backend())
        for argv, said in ((["--commit", "{summary}"], "must contain {key}"),
                           (["--branch", "{type}/{ticket}"], "placeholders are"),
                           (["--commit", "{key}: {summary}", "--branch", "x"], "must contain"),
                           ([], "pass --commit TEMPLATE, --branch TEMPLATE or both")):
            code, out = self.run_main("repo", "set", *argv)
            self.assertEqual(code, 3, argv)
            self.assertIn(said, out)
        self.assertFalse(self.home.exists())

    def test_what_was_stored_under_the_new_ssh_host_is_kept_and_rewritten(self):
        self.git = FakeGit(backend())
        config.write_json(self.home / "repos.json", {"ssh." + BACKEND: {"commit": "{key} / {summary}"}})
        self.assertEqual(S.context(".", self.git)["repos"][0]["commit"], "{key} / {summary}")
        self.run_main("repo", "set", "--branch", "{type}/{key}")
        self.assertEqual(self.stored(), {BACKEND: {"commit": "{key} / {summary}", "branch": "{type}/{key}"}})
        self.assertEqual(self.fake.calls, [])


class BaseCommand(CommandCase):
    """`adria base` in a folder where nothing is configured: no setup, no token, git only."""

    def setUp(self):
        super().setUp()
        self.git = FakeGit(backend())
        self.git.origin["demo-backend"] = ["develop"]
        self.git.heads["demo-backend"] = "develop"

    def base(self, branch=None, origin=None, *options):
        if branch:
            self.git.on["demo-backend"] = branch
        if origin is not None:
            self.git.origin["demo-backend"] = origin
        code, out = self.run_main("base", *options, ".")
        self.assertEqual(code, 0, out)
        return out.rstrip("\n").split("\n")

    def test_on_a_shared_branch_the_base_is_that_branch(self):
        self.assertEqual(self.base("develop"), ["demo-backend: on develop (shared), base develop"])
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self.dry_flags, [], "no service is connected")

    def test_names_that_are_shared(self):
        for name in ("develop", "dev", "main", "Master", "trunk", "acme/develop", "ACME/develop", "sprint28/Acme/develop",
                     "release/poc-acme", "release1.0", "acme/Billing_release5", "acme/release/release1.0.4",
                     "globex/Release-2", "Releases/x", "acme/app-release", "release/x", "release", "acme/releases",
                     "release-2.1", "release_3", "acme/Billing_release17.1", "app-release-2", "release/prod-engine2",
                     "globex/App_Release", "release/1.0-RC-1", "release/V2-1", "release/UTF-8", "release/DEMO-9",
                     "acme/Billing_release5-RC-1", "RELEASE-2", "ACME-2/release3", "DEMO-12/release", "release/hotfix",
                     "release/fix", "SPRINT-28/acme/develop", "test/develop", "PHASE-2/main", "feature/develop",
                     "chore/develop"):
            self.assertEqual(self.base(name, ["develop", name])[0], f"demo-backend: on {name} (shared), base {name}")

    def test_an_environment_is_shared(self):
        for name in ("staging", "acme/preprod", "preproduction", "acme/prod", "Production", "uat", "acme/recette",
                     "acme/integration", "qa", "acme/test", "test", "DEMO-12/qa"):
            self.assertEqual(self.base(name, [name])[0], f"demo-backend: on {name} (shared), base {name}")

    def test_the_repositorys_default_branch_is_shared_whatever_its_name(self):
        for name in ("acme/next", "DEMO-1-line", "feature/x"):
            self.git.heads["demo-backend"] = name
            self.assertEqual(self.base(name, [name])[0], f"demo-backend: on {name} (shared), base {name}")

    def test_a_change_word_or_a_ticket_key_that_comes_first_makes_a_work_branch(self):
        for name in ("feature/x", "feat/x", "acme/fix/x", "bugfix/x", "HotFix/release1.0", "refactor/x",
                     "acme/feature/x", "feature/DEMO-9-release-notes", "DEMO-9-release-notes", "DEMO-12-release-2",
                     "DEMO-12_release", "acme/UTF-8", "acme/hotfix/release1.0", "feature/hotfix",
                     "feature/integration", "bugfix/DEMO-4/test",
                     "feature/DEMO-12/release"):
            self.assertTrue(self.base(name)[0].startswith(f"demo-backend: on {name} (work), "), name)

    def test_any_other_name_is_unclear(self):
        for name in ("sprint30/local/new-engine", "fix", "acme/feature", "fix-the-login", "acme/prerelease",
                     "acme/app-released", "developer", "develop/acme", "release-notes", "add-release-button",
                     "acme/app-release-notes", "releases-old", "acme/releasex", "acme/pre_release_tools"):
            self.assertTrue(self.base(name)[0].startswith(f"demo-backend: on {name} (unclear), "), name)

    def test_a_shared_branch_that_origin_does_not_have_says_so(self):
        self.assertEqual(self.base("acme/develop", [])[0],
                         "demo-backend: on acme/develop (shared), base acme/develop, not on origin")

    def test_the_other_shared_branches_of_origin_are_listed_as_origin_orders_them(self):
        origin = ["acme/develop", "feature/x", "develop", "sprint30/local/x", "release/1", "DEMO-9"]
        self.assertEqual(self.base("develop", origin), [
            "demo-backend: on develop (shared), base develop",
            "  other shared branches: acme/develop, release/1"])

    def test_ten_other_shared_branches_at_most(self):
        others = [f"release/{i}" for i in range(12, 0, -1)]
        self.assertEqual(self.base("develop", ["develop", *others])[1],
                         "  other shared branches: release/12, release/11, release/10, release/9, release/8, release/7, "
                         "release/6, release/5, release/4, release/3, and 2 more")
        self.assertEqual(self.base("develop", ["develop", *others[:10]])[1].split(", ")[-1], "release/3")

    ORIGIN = ["acme/develop", "develop", "globex/develop"]

    def distances(self, **counts):
        self.git.ahead["demo-backend"] = {f"{name}/develop" if name != "develop" else name: n
                                          for name, n in counts.items()}

    def test_the_base_is_the_shared_branch_with_the_fewest_commits_it_does_not_contain(self):
        self.distances(develop=5, acme=2, globex=9)
        self.assertEqual(self.base("feature/x", self.ORIGIN), [
            "demo-backend: on feature/x (work), base acme/develop, nearest; to confirm, could also be develop, "
            "globex/develop",
            "  other shared branches: develop, globex/develop"])
        self.assertEqual(self.base("sprint30/local/x")[0],
                         "demo-backend: on sprint30/local/x (unclear), base acme/develop, nearest; to confirm, could "
                         "also be develop, globex/develop")

    def test_on_a_tie_todays_answer_wins_when_it_is_among_the_tied(self):
        self.distances(develop=2, acme=2, globex=9)
        self.assertEqual(self.base("feature/x", self.ORIGIN)[0],
                         "demo-backend: on feature/x (work), base develop, nearest; to confirm, could also be "
                         "acme/develop, globex/develop")

    def test_on_a_tie_without_todays_answer_no_base_is_chosen(self):
        self.distances(develop=5, acme=2, globex=2)
        self.assertEqual(self.base("feature/x", self.ORIGIN), [
            "demo-backend: on feature/x (work), no base: acme/develop, globex/develop fit equally",
            "  other shared branches: develop"])

    def test_without_develop_the_default_branch_breaks_the_tie(self):
        self.git = FakeGit(backend(branches=[]))
        self.git.heads["demo-backend"] = "globex/develop"
        self.assertEqual(self.base("feature/x", ["acme/develop", "globex/develop"])[0],
                         "demo-backend: on feature/x (work), base globex/develop, nearest; to confirm, could also be "
                         "acme/develop")

    def test_the_next_nearest_are_named_three_at_most(self):
        origin = ["a/develop", "b/develop", "c/develop", "d/develop", "e/develop", "develop"]
        self.distances(a=7, b=1, c=5, d=3, e=5, develop=9)
        self.assertEqual(self.base("feature/x", origin)[0],
                         "demo-backend: on feature/x (work), base b/develop, nearest; to confirm, could also be "
                         "d/develop, c/develop, e/develop")

    def test_nothing_to_confirm_with_only_the_default_branch_main_and_master(self):
        for counts in ({}, {"main": 4, "master": 4}):
            self.git.ahead["demo-backend"] = counts
            self.assertEqual(self.base("feature/x", ["develop", "main", "master"])[0],
                             "demo-backend: on feature/x (work), base develop, nearest", counts)
        self.git.ahead["demo-backend"] = {"develop": 4, "master": 4}
        self.assertEqual(self.base("feature/x", ["develop", "main", "master"])[0],
                         "demo-backend: on feature/x (work), base main, nearest")

    def test_a_line_of_its_own_makes_the_guess_worth_confirming_even_when_it_is_the_one_chosen(self):
        self.distances(develop=4, acme=1)
        self.assertEqual(self.base("feature/x", ["develop", "acme/develop"])[0],
                         "demo-backend: on feature/x (work), base acme/develop, nearest; to confirm, could also be "
                         "develop")

    def test_an_environment_is_never_the_nearest_base_and_only_a_lines_own_is_suggested(self):
        origin = ["staging", "acme/uat", "acme/develop", "develop"]
        self.git.ahead["demo-backend"] = {"acme/develop": 3, "develop": 5}      # the environments would be nearer
        self.assertEqual(self.base("feature/x", origin), [
            "demo-backend: on feature/x (work), base acme/develop, nearest; to confirm, could also be acme/uat, develop",
            "  other shared branches: staging, acme/uat, develop"])
        self.assertNotIn("staging", self.git.counted)

    def test_a_hotfix_may_come_from_production(self):
        self.git.ahead["demo-backend"] = {"production": 1, "develop": 3}
        self.assertEqual(self.base("hotfix/x", ["develop", "production"])[0], "demo-backend: on hotfix/x (work), "
                         "base develop, nearest; to confirm, could also be production")
        self.assertEqual(self.base("feature/x", ["develop", "production"])[0],
                         "demo-backend: on feature/x (work), base develop, nearest")

    def test_a_default_branch_named_like_an_environment_is_still_a_candidate(self):
        self.git.heads["demo-backend"] = "integration"
        self.assertEqual(self.base("feature/x", ["integration"])[0],
                         "demo-backend: on feature/x (work), base integration, nearest")

    def test_a_base_recorded_in_git_config_comes_first_and_nothing_is_counted(self):
        self.distances(develop=0, acme=2)
        self.git.recorded["demo-backend"] = {"feature/x": "acme/develop"}
        self.assertEqual(self.base("feature/x", self.ORIGIN), [
            "demo-backend: on feature/x (work), base acme/develop, recorded",
            "  other shared branches: develop, globex/develop"])
        self.assertEqual(self.git.counted, [])
        self.git.recorded["demo-backend"] = {"feature/x": "feature/below"}
        self.assertEqual(self.base("feature/x", self.ORIGIN + ["feature/below"])[0],
                         "demo-backend: on feature/x (work), base feature/below, recorded", "any branch of origin")

    def test_a_recorded_base_origin_no_longer_has_or_the_branch_itself_is_ignored(self):
        self.distances(develop=1, acme=2, globex=2)
        for recorded in ("acme/gone", "feature/x", ""):
            self.git.recorded["demo-backend"] = {"feature/x": recorded}
            self.assertEqual(self.base("feature/x", self.ORIGIN + ["feature/x"])[0],
                             "demo-backend: on feature/x (work), base develop, nearest; to confirm, could also be "
                             "acme/develop, globex/develop", recorded)

    def test_a_shared_branch_is_its_own_base_whatever_is_recorded_and_nothing_is_counted(self):
        self.git.recorded["demo-backend"] = {"acme/develop": "develop"}
        self.assertEqual(self.base("acme/develop", self.ORIGIN)[0],
                         "demo-backend: on acme/develop (shared), base acme/develop")
        self.assertEqual(self.git.counted, [])

    def test_without_a_shared_branch_on_origin_the_base_is_what_it_was(self):
        self.assertEqual(self.base("feature/x", [])[0], "demo-backend: on feature/x (work), base develop, nearest",
                         "the clone's own develop")
        self.git = FakeGit(backend(branches=[]))
        self.assertEqual(self.base("feature/x", [])[0], "demo-backend: on feature/x (work), no base found")

    def test_a_detached_head_has_no_base(self):
        self.assertEqual(self.base(), ["demo-backend: not on a branch", "  other shared branches: develop"])
        self.assertEqual(self.git.counted, [])

    def test_all_lists_every_other_shared_branch(self):
        others = [f"release/{i}" for i in range(12, 0, -1)]
        lines = self.base("develop", ["develop", "feature/x", "a;b/develop", "acme/uat", *others], "--all")
        self.assertEqual(lines[1], "  other shared branches: acme/uat, release/12, release/11, release/10, release/9, "
                                   "release/8, release/7, release/6, release/5, release/4, release/3, release/2, "
                                   "release/1")

    def test_one_block_per_repository(self):
        self.git = FakeGit(backend(), frontend())
        self.git.on = {"demo-backend": "develop", "demo-frontend": "develop"}
        lines = self.base()
        self.assertEqual(lines[0], "demo-backend: on develop (shared), base develop")
        self.assertIn("demo-frontend: on develop (shared), base develop", lines)

    def test_a_repository_without_origin_still_says_where_it_is(self):
        self.git = FakeGit(S.Repo(backend().path.with_name("scratch"), None, [], []))
        for branch, kind in (("main", "shared"), ("feature/x", "work"), ("sprint30/x", "unclear")):
            self.git.on["scratch"] = branch
            self.assertEqual(self.base(), [f"scratch: on {branch} ({kind}), no origin"])
        del self.git.on["scratch"]
        self.assertEqual(self.base(), ["scratch: not on a branch, no origin"])
        self.assertEqual(self.git.counted, [])

    def test_a_folder_without_a_repository_is_an_error(self):
        self.git = FakeGit()
        code, out = self.run_main("base", "elsewhere")
        self.assertEqual((code, out), (3, "error: elsewhere: no git repository here or in its sub-folders\n"))

    def test_a_branch_name_cannot_break_the_lines(self):
        self.assertEqual(self.base("acme\u2028x/develop", ["rel\u202eease/release1", "develop"]), [
            "demo-backend: on acme x/develop (shared), no base found", "  other shared branches: develop"])

    def test_a_usual_repository_asks_nothing_whatever_its_default_branch(self):
        for default in ("main", "develop", None):
            self.git.heads["demo-backend"] = default
            self.assertEqual(self.base("feature/x", ["develop", "main"])[0],
                             "demo-backend: on feature/x (work), base develop, nearest", default)

    def test_a_hotfix_may_come_from_the_released_code_so_that_is_confirmed(self):
        self.assertEqual(self.base("hotfix/x", ["develop", "main"])[0],
                         "demo-backend: on hotfix/x (work), base develop, nearest; to confirm, could also be main")
        self.git.ahead["demo-backend"] = {"main": 1, "develop": 2}
        self.assertEqual(self.base("hotfix/x", ["develop", "main"])[0],
                         "demo-backend: on hotfix/x (work), base main, nearest")

    def test_a_hotfix_names_the_released_code_before_the_nearer_lines(self):
        self.git.ahead["demo-backend"] = {"develop": 1, "a/develop": 2, "b/develop": 3, "c/develop": 4, "main": 5}
        self.assertEqual(self.base("hotfix/x", ["develop", "a/develop", "b/develop", "c/develop", "main"])[0],
                         "demo-backend: on hotfix/x (work), base develop, nearest; to confirm, could also be "
                         "main, a/develop, b/develop")

    def test_a_line_named_like_an_environment_is_not_chosen_but_is_named_when_it_is_as_near(self):
        for ahead in ({"acme/prod": 1, "develop": 3}, {"acme/prod": 1, "develop": 1}):
            self.git.ahead["demo-backend"] = ahead
            self.assertEqual(self.base("feature/x", ["develop", "acme/prod"])[0], "demo-backend: on feature/x (work), "
                             "base develop, nearest; to confirm, could also be acme/prod", ahead)
        self.git.ahead["demo-backend"] = {"acme/prod": 4, "develop": 1}
        self.assertEqual(self.base("feature/x", ["develop", "acme/prod"])[0],
                         "demo-backend: on feature/x (work), base develop, nearest")

    def test_a_branch_whose_name_does_not_tell_is_named_only_when_it_is_nearer(self):
        self.git.ahead["demo-backend"] = {"clients/acme": 1, "develop": 3}
        self.assertEqual(self.base("feature/x", ["develop", "clients/acme"])[0], "demo-backend: on feature/x (work), "
                         "base develop, nearest; to confirm, could also be clients/acme")
        self.git.ahead["demo-backend"] = {"clients/acme": 3, "develop": 3}
        self.assertEqual(self.base("feature/x", ["develop", "clients/acme"])[0],
                         "demo-backend: on feature/x (work), base develop, nearest")

    def test_the_branch_itself_on_origin_is_not_its_own_alternative(self):
        self.git.ahead["demo-backend"] = {"clients/acme": 0, "develop": 3}
        self.assertEqual(self.base("clients/acme", ["develop", "clients/acme"])[0],
                         "demo-backend: on clients/acme (unclear), base develop, nearest")

    def test_a_hotfix_already_merged_into_the_nearest_line_still_names_production(self):
        self.git.ahead["demo-backend"] = {"acme/prod": 2, "develop": 1}
        self.assertEqual(self.base("hotfix/x", ["develop", "acme/prod"])[0], "demo-backend: on hotfix/x (work), "
                         "base develop, nearest; to confirm, could also be acme/prod")

    def test_a_shared_line_is_named_before_branches_whose_name_does_not_tell(self):
        self.git.ahead["demo-backend"] = {"a-fix": 1, "b-fix": 1, "c-fix": 1, "acme/prod": 2, "develop": 3}
        self.assertEqual(self.base("feature/x", ["a-fix", "b-fix", "c-fix", "develop", "acme/prod"])[0],
                         "demo-backend: on feature/x (work), base develop, nearest; to confirm, could also be "
                         "acme/prod, a-fix, b-fix")

    UNSAFE = ("$(x)/develop", "-x/develop", "a x/develop", "a\u202eb/develop", "a&b/release1", "x|y/main",
              "`x`/develop")

    def test_a_name_a_shell_could_read_is_never_a_candidate_nor_listed(self):
        self.git.ahead["demo-backend"] = {"develop": 3, "acme/develop": 2}      # the others would be nearer
        self.assertEqual(self.base("feature/x", [*self.UNSAFE, "acme/develop", "develop"]), [
            "demo-backend: on feature/x (work), base acme/develop, nearest; to confirm, could also be develop",
            "  other shared branches: develop"])
        self.assertCountEqual(self.git.counted, ["acme/develop", "develop"])

    def test_every_character_a_usual_name_needs_is_kept(self):
        for name in ("Acme+2/me@x_y.z-1/develop", "soci\u00e9t\u00e9/develop"):
            self.assertEqual(self.base("feature/x", [name])[0],
                             f"demo-backend: on feature/x (work), base {name}, nearest")

    def test_names_git_reads_as_something_else_or_never_accepts_are_not_safe(self):
        for name in ("HEAD", "@", "a..b/develop", "a//develop", "/develop", "develop/", ".acme/develop",
                     "acme/.develop", "acme.lock/develop", "acme/develop.lock", "acme./develop", "develop.", "", None):
            self.assertFalse(flow.safe_name(name), name)
        for name in ("acme/develop", "release/release1.0.4", "head", "a@b/develop", "v1.2/x.locked", "a.b-c_d+e/dev"):
            self.assertTrue(flow.safe_name(name), name)

    def test_a_recorded_base_a_shell_could_read_is_ignored(self):
        for name in ("acme/develop;x", "$(x)/develop"):
            self.git.recorded["demo-backend"] = {"feature/x": name}
            self.assertEqual(self.base("feature/x", [name, "develop"]),
                             ["demo-backend: on feature/x (work), base develop, nearest"], name)

    def test_on_a_shared_branch_with_such_a_name_no_base_is_given(self):
        self.assertEqual(self.base("$(x)/develop", ["$(x)/develop", "develop"]), [
            "demo-backend: on $(x)/develop (shared), no base found", "  other shared branches: develop"])
        self.git.heads["demo-backend"] = "acme/develop;x"      # shared as the default branch
        self.assertEqual(self.base("acme/develop;x", [])[0], "demo-backend: on acme/develop;x (shared), no base found")

    def test_todays_fallback_with_such_a_name_is_no_base_either(self):
        self.git = FakeGit(backend(branches=[]))
        self.git.heads["demo-backend"] = "a;b"
        self.assertEqual(self.base("feature/x", ["a;b"]), ["demo-backend: on feature/x (work), no base found"])


WORK = "feature/DEMO-12-add-the-export-button"
ENCODED = "feature%2FDEMO-12-add-the-export-button"


class PullRequestLink(FlowCase):
    def setUp(self):
        super().setUp()
        self.ticket()
        self.git.on = {"demo-backend": WORK, "demo-frontend": "develop"}
        self.git.heads = {"demo-backend": "develop"}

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
        self.git = FakeGit(backend(branches=["main", "trunk", "old"]))
        self.git.on["demo-backend"] = WORK
        self.assertEqual(self.lines("pr", "link")[0], f"demo-backend: {WORK} -> main")
        self.git.heads["demo-backend"] = "trunk"
        self.assertEqual(self.lines("pr", "link")[0], f"demo-backend: {WORK} -> trunk")

    def test_base_overrides_and_an_unknown_base_asks_for_it(self):
        self.git.origin["demo-backend"] = ["develop", "release/2"]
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

    def test_the_destination_is_the_base_of_the_branch(self):
        self.git.origin["demo-backend"] = ["develop", "acme/develop"]
        self.git.ahead["demo-backend"] = {"develop": 4, "acme/develop": 1}
        lines = self.lines("pr", "link")
        self.assertEqual(lines[:3], [f"demo-backend: {WORK} -> acme/develop",
                                     "  base: to confirm, could also be develop",
                                     "  ticket: DEMO-12 Demo-App: Add the export button"])
        self.assertIn("source=" + ENCODED + "&dest=acme%2Fdevelop&t=1", lines[4])
        self.git.recorded["demo-backend"] = {WORK: "develop"}
        self.git.origin["demo-backend"].append("release/2")
        self.assertEqual(self.lines("pr", "link")[:2], [f"demo-backend: {WORK} -> develop",
                                                        "  ticket: DEMO-12 Demo-App: Add the export button"])
        self.git.counted.clear()
        self.assertEqual(self.lines("pr", "link", "--base", "release/2")[:2],
                         [f"demo-backend: {WORK} -> release/2", "  ticket: DEMO-12 Demo-App: Add the export button"])
        self.assertEqual(self.git.counted, [])

    def test_a_base_origin_does_not_have_is_refused(self):
        self.git.on["demo-frontend"] = WORK
        self.git.origin = {"demo-backend": ["develop", "release/2"], "demo-frontend": ["develop"]}
        for name, repo in (("release/2", "demo-frontend"), ("origin/develop", "demo-backend")):
            self.assertEqual(self.run_main("pr", "link", "--base", name), (2, (
                f"REFUSED, nothing written:\n  {repo}: origin has no branch {name} as last fetched; "
                "run git fetch origin there, or pass another --base\n")))
        self.assertEqual(self.fake.writes, [])
        self.git.on["demo-frontend"] = "develop"      # not on a work branch: its origin is not asked for the base
        self.assertEqual(self.lines("pr", "link", "--base", "release/2")[0], f"demo-backend: {WORK} -> release/2")

    def test_bases_that_fit_equally_are_named_and_none_is_chosen(self):
        self.git.origin["demo-backend"] = ["acme/develop", "develop", "globex/develop"]
        self.git.ahead["demo-backend"] = {"develop": 3}
        self.assertEqual(self.lines("pr", "link"), [
            f"demo-backend: on {WORK}, but no base branch is found; pass --base NAME "
            "(acme/develop, globex/develop fit equally)"])
        self.assertEqual(self.fake.calls, [])

    def test_a_shared_branch_is_never_a_source_and_never_in_a_push_command(self):
        for source in ("acme/develop", "ACME/develop", "acme/Billing_release5", "acme/release/release1.0.4",
                       "sprint28/Acme/develop", "release/poc-acme", "dev", "trunk", "acme/integration",
                       "release/1.0-RC-1", "release/V2-1"):
            self.git = FakeGit(backend(branches=["develop", "feature/x"]))
            self.git.heads["demo-backend"] = "acme/integration"
            self.git.on["demo-backend"] = source
            for extra in ([], ["--base", "develop"], ["--base", "feature/x"]):
                self.assertEqual(self.lines("pr", "link", *extra), [
                    f"demo-backend: on {source}, not a work branch",
                    "nothing to open: no repository is on a work branch"], (source, extra))
        self.assertEqual(self.fake.calls, [])

    def test_the_default_branch_and_todays_base_stay_protected_whatever_their_name_says(self):
        self.git = FakeGit(backend(branches=["develop"]))
        self.git.heads["demo-backend"] = "DEMO-1-main"
        self.git.on["demo-backend"] = "DEMO-1-main"
        self.assertEqual(self.lines("pr", "link")[0], "demo-backend: on DEMO-1-main, not a work branch")

    def test_an_unclear_branch_is_still_a_source(self):
        self.git.on["demo-backend"] = "sprint30/local/new-engine"
        lines = self.lines("pr", "link")
        self.assertEqual(lines[0], "demo-backend: sprint30/local/new-engine -> develop")
        self.assertEqual(lines[-1], "  pushed: no (run: git push -u origin sprint30/local/new-engine)")

    def test_a_name_a_shell_could_read_is_never_the_destination(self):
        self.git.origin["demo-backend"] = ["$(x)/develop", "acme/develop;x", "acme/develop", "globex/develop",
                                           "develop"]
        self.git.ahead["demo-backend"] = {"develop": 5, "acme/develop": 2, "globex/develop": 2}
        self.git.recorded["demo-backend"] = {WORK: "acme/develop;x"}
        self.assertEqual(self.lines("pr", "link"), [
            f"demo-backend: on {WORK}, but no base branch is found; pass --base NAME "
            "(acme/develop, globex/develop fit equally)"])
        for name in ("$(x)/develop", "acme/develop;x", "-x", "a b"):
            with self.assertRaises(SystemExit) as stop, mock.patch("sys.stderr"):
                self.run_main("pr", "link", f"--base={name}")
            self.assertEqual(stop.exception.code, 1, name)

    def test_a_shared_branch_with_such_a_name_is_still_never_a_source(self):
        self.git.on["demo-backend"] = "$(x)/develop"
        self.assertEqual(self.lines("pr", "link"), ["demo-backend: on $(x)/develop, not a work branch",
                                                    "nothing to open: no repository is on a work branch"])
        self.assertEqual(self.fake.calls, [])

    def test_a_branch_without_a_key_asks_for_the_ticket(self):
        self.git.on["demo-backend"] = "feature/add-the-export-button"
        lines = self.lines("pr", "link")
        self.assertIn("  ticket: no reachable ticket key in the branch name; pass --ticket KEY", lines)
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
        (self.home / "repos.json").unlink()
        self.git = FakeGit(backend(subjects=["wip"]))
        self.git.on["demo-backend"] = WORK
        self.assertIn("  title: no commit template stored or found in the history; run: "
                      "adria repo set --repo demo-backend --commit TEMPLATE", self.lines("pr", "link"))

    def test_another_host_has_no_known_link(self):
        remote = "git.example.test/acme/demo-backend"
        self.git = FakeGit(S.Repo(backend().path, remote, [], ["develop"]))
        self.git.on["demo-backend"] = WORK
        lines = self.lines("pr", "link")
        self.assertEqual(lines[0], f"demo-backend: {WORK} -> develop")
        self.assertIn("  open: no pull request link is known for git.example.test", lines)


if __name__ == "__main__":
    unittest.main()
