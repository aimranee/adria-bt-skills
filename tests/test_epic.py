"""`adria epic list`: the epics the user may mean, from their recent tickets and the folder's git history. Reads only."""
import json
import unittest

from adria_bt import config

from .fake_git import FakeGit, backend
from .test_commands_setup import CommandCase


class EpicCase(CommandCase):
    """DEMO-9 to DEMO-13 are the user's, under DEMO-1, and the folder's history names all five."""

    def epic(self, key, summary, **fields):
        self.fake.add_ticket(key, summary, kind="Epic", level=1, project=key.split("-")[0], **fields)

    def under(self, epic, *keys, prefix="Shop", **fields):
        for key in keys:
            self.fake.add_ticket(key, f"{prefix}: {key}", parent=epic, project=key.split("-")[0], **fields)

    def listed(self, *argv):
        code, out = self.run_main("epic", "list", *argv, "--json")
        self.assertEqual(code, 0, out)
        return json.loads(out)


class EpicList(EpicCase):
    def test_one_epic_with_its_counts_and_prefixes(self):
        self.assertEqual(self.listed(), [{"key": "DEMO-1", "summary": "Demo-App epic", "project": "DEMO", "mine": 5,
                                          "here": 5, "prefixes": [{"text": "Demo-App", "tickets": 5}]}])
        self.assertEqual(self.fake.writes, [])
        self.assertFalse(self.home.exists(), "a read stores nothing")

    def test_the_epic_of_this_folder_comes_first_then_the_one_i_work_on_most(self):
        self.epic("DEMO-2", "Second")
        self.epic("OTHER-1", "Elsewhere")
        self.under("DEMO-2", "DEMO-20", "DEMO-21", "DEMO-22", "DEMO-23", "DEMO-24", "DEMO-25")
        self.under("OTHER-1", "OTHER-20")
        found = self.listed()
        self.assertEqual([(e["key"], e["project"], e["here"], e["mine"]) for e in found],
                         [("DEMO-1", "DEMO", 5, 5), ("DEMO-2", "DEMO", 0, 6), ("OTHER-1", "OTHER", 0, 1)])

    def test_one_epic_may_hold_two_prefixes(self):
        self.under("DEMO-1", "DEMO-20", prefix="Admin")
        [epic] = self.listed()
        self.assertEqual(epic["prefixes"], [{"text": "Demo-App", "tickets": 5}, {"text": "Admin", "tickets": 1}])

    def test_someone_elses_ticket_in_the_history_counts_here_and_not_as_mine(self):
        self.epic("DEMO-2", "Theirs")
        self.under("DEMO-2", "DEMO-40", "DEMO-41", assignee="acc-other")
        self.git = FakeGit(backend(subjects=["DEMO-40: a", "DEMO-41: b", "DEMO-999: gone", "UTF-8: c"]))
        found = self.listed()
        self.assertEqual([(e["key"], e["here"], e["mine"]) for e in found], [("DEMO-2", 2, 0), ("DEMO-1", 0, 5)])

    def test_prefixes_come_from_the_history_when_i_have_no_ticket_in_the_epic(self):
        self.epic("DEMO-2", "Theirs")
        self.under("DEMO-2", "DEMO-40", assignee="acc-other")
        self.git = FakeGit(backend(subjects=["DEMO-40: a"]))
        theirs = self.listed()[0]
        self.assertEqual((theirs["key"], theirs["mine"], theirs["prefixes"]),
                         ("DEMO-2", 0, [{"text": "Shop", "tickets": 1}]))

    def test_an_epic_in_the_done_category_is_left_out(self):
        self.fake.issues["DEMO-1"]["fields"]["status"]["name"] = "Done"
        self.assertEqual(self.listed(), [])

    def test_a_prefix_holding_a_hidden_character_is_not_offered(self):
        for i in range(9, 14):
            self.fake.issues[f"DEMO-{i}"]["fields"]["summary"] = f"Demo\u202eApp: t{i}"
        self.assertEqual(self.listed()[0]["prefixes"], [])

    def test_text_that_only_looks_like_a_key_is_never_searched(self):
        self.git = FakeGit(backend(subjects=["UTF-8: handle accents", "DEMO-12: Say when it locked"]))
        self.listed()
        searched = " ".join(body["jql"] for _, path, body in self.fake.calls if path == "/rest/api/3/search/jql")
        self.assertIn("DEMO-12", searched)
        self.assertNotIn("UTF-8", searched)

    def test_tickets_without_an_epic_name_none(self):
        self.fake.add_ticket("DEMO-30", "Loose: one")
        self.assertEqual([e["key"] for e in self.listed()], ["DEMO-1"])

    def test_outside_a_repository_only_my_tickets_count(self):
        self.git = FakeGit()
        self.assertEqual([(e["key"], e["here"], e["mine"]) for e in self.listed()], [("DEMO-1", 0, 5)])

    def test_at_most_a_hundred_of_my_tickets_are_read(self):
        self.git = FakeGit()
        for i in range(200, 320):
            self.fake.add_ticket(f"DEMO-{i}", f"Demo-App: t{i}", parent="DEMO-1")
        [epic] = self.listed()
        self.assertEqual(epic["mine"], 98, "100 tickets, two of which have no epic")

    def test_text_output_is_one_line_per_epic(self):
        self.fake.issues["DEMO-1"]["fields"]["summary"] = "Demo\u2028App epic"
        self.assertEqual(self.run_main("epic", "list"),
                         (0, "DEMO-1  Demo App epic  [DEMO]  here 5, mine 5  prefixes: Demo-App (5)\n"))
        self.fake.issues = {}
        self.git = FakeGit()
        code, out = self.run_main("epic", "list")
        self.assertEqual((code, out), (0, "no epic found in your recent tickets or this folder's history; "
                                          "list a project's open epics with: adria epic list --project KEY\n"))


class NothingCreatedThere(EpicCase):
    """An epic is offered to create tickets under, so none is offered where none can be created."""

    def setUp(self):
        super().setUp()
        self.epic("OTHER-1", "Elsewhere")
        self.under("OTHER-1", "OTHER-20")

    def keys(self, *argv):
        return sorted(e["key"] for e in self.listed(*argv))

    def test_without_a_project_its_epics_are_left_out(self):
        self.assertEqual(self.keys(), ["DEMO-1", "OTHER-1"])
        for attribute, value in (("cannot_create", {"OTHER"}), ("project_types", {"OTHER": "service_desk"})):
            setattr(self.fake, attribute, value)
            self.assertEqual(self.keys(), ["DEMO-1"], attribute)
            setattr(self.fake, attribute, type(value)())
        config.write_json(self.home / "projects" / "OTHER.json", {"key": "OTHER", "create": "never"})
        self.assertEqual(self.keys(), ["DEMO-1"])

    def test_with_that_project_it_is_refused_with_the_reason(self):
        self.fake.project_types = {"OTHER": "service_desk"}
        code, out = self.run_main("epic", "list", "--project", "OTHER")
        self.assertEqual(code, 2, out)
        self.assertTrue(out.startswith("REFUSED, nothing written:\n  project OTHER is a service desk"), out)
        self.assertEqual(self.fake.writes, [])


class OneProject(EpicCase):
    def test_only_that_project_then_its_other_open_epics(self):
        self.epic("DEMO-2", "Nobody's yet")
        self.epic("DEMO-3", "Finished", status="Done")
        self.epic("OTHER-1", "Elsewhere")
        self.under("OTHER-1", "OTHER-20")
        found = self.listed("--project", "DEMO")
        self.assertEqual([(e["key"], e["here"], e["mine"]) for e in found], [("DEMO-1", 5, 5), ("DEMO-2", 0, 0)])
        self.assertEqual(found[1]["prefixes"], [], "no ticket of mine or of this folder: nothing to take a prefix from")
        self.assertEqual(self.fake.writes, [])

    def test_a_project_that_cannot_be_seen_is_an_error(self):
        code, out = self.run_main("epic", "list", "--project", "NOPE")
        self.assertEqual((code, out), (3, "error: project NOPE: no such project, or you cannot see it\n"))


if __name__ == "__main__":
    unittest.main()
