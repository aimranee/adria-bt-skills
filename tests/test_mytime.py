import unittest
from pathlib import Path
from unittest import mock

from adria_bt import config
from adria_bt.jira import Refused
from adria_bt.mytime import MyTime, MyTimeError

from .fake_mytime import CONSTANTS, TOKEN_PATH, FakeMyTime

TEAMS = [{"teamId": 1, "nom": "Team A", "responsable": "acc-lead", "membres": ["acc-me", "acc-x"],
          "projects": ["DEMO"]}]


class ReadOnlyClient(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMyTime()
        self.fake.functions["getTeams"] = TEAMS
        self.mytime = MyTime(self.fake.client(), CONSTANTS)

    def test_teams_come_back_as_the_app_returns_them(self):
        self.assertEqual(self.mytime.teams(), TEAMS)
        self.assertEqual(self.fake.invoked, [("getTeams", {})])

    def test_the_context_token_is_fetched_once(self):
        self.mytime.teams()
        self.mytime.teams()
        self.assertEqual([p for _, p, _ in self.fake.calls].count(TOKEN_PATH), 1)

    def test_only_the_functions_the_cli_uses_are_allowed_and_the_rest_is_refused_before_anything_is_sent(self):
        for key in ("is", "issueInvoice", "getAndDeleteAll", "get/../deleteTeam", "GetTeams", "getTeams ", "getTeam",
                    "isTeamLead", "getUserImputations", "saveImputation", "deleteTeam", "submitTimesheet", "", "Get",
                    "setTeam", "createEntry", 123, None, b"getTeams", ["getTeams"], 1.5):
            with self.assertRaises(Refused, msg=repr(key)):
                self.mytime.call(key, {})
        self.assertEqual(self.fake.calls, [], "a refused call must not even fetch the token")

    def test_the_allowlist_is_exactly_getTeams(self):
        self.assertEqual(set(MyTime.READ_FUNCTIONS), {"getTeams"})

    def test_an_app_error_is_reported_with_the_function_name(self):
        with mock.patch.object(MyTime, "READ_FUNCTIONS", frozenset({"getNothing"})), \
                self.assertRaises(MyTimeError) as ctx:
            self.mytime.call("getNothing", {})
        self.assertIn("getNothing", str(ctx.exception))

    def test_the_managers_group_comes_from_the_constants(self):
        self.assertEqual(self.mytime.managers_group, "demo-managers")


class SiteConstants(unittest.TestCase):
    def test_site_json_holds_every_mytime_constant(self):
        mytime = config.site()["mytime"]
        for key in ("cloudId", "environmentId", "appId", "workspaceId", "moduleKey", "managersGroup"):
            self.assertTrue(mytime.get(key), key)

    def test_the_constants_appear_nowhere_else_in_the_repository(self):
        values = [v for k, v in config.site()["mytime"].items() if k != "managersGroup"] + \
                 [config.site()["mytime"]["managersGroup"]]
        for path in config.ROOT.rglob("*"):
            relative = path.relative_to(config.ROOT)
            if (not path.is_file() or path.suffix in (".pyc", ".zip") or relative.parts[0] in (".git", ".scratch")
                    or relative == Path("config/site.json")):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for value in values:
                self.assertNotIn(value, text, f"{value} found in {relative}")
