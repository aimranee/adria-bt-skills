#!/usr/bin/env node
// Installs or updates the adria-bt plugin through Claude Code's own plugin commands.
// No dependency: Node's standard library only. It changes nothing but Claude Code's plugin configuration.
"use strict";
const { spawnSync } = require("child_process");
const path = require("path");

// The names come from the plugin's own manifests, so they are written in one place.
const manifest = (name) => require(path.join(__dirname, "..", ".claude-plugin", name));
const MARKETPLACE = manifest("marketplace.json").name;
const SOURCE = manifest("plugin.json").repository.replace(/^https:\/\/github\.com\//, "");
const PLUGIN = `${manifest("plugin.json").name}@${MARKETPLACE}`;
const USAGE = `usage: npx github:${SOURCE} [--dry-run] [--source PATH_OR_REPO]

Installs the adria-bt plugin into Claude Code, or updates it when it is already there.
  --dry-run   print the commands without running them
  --source    install from another copy of the repository (a local path or owner/repo)`;

// Windows resolves `claude` and `python` through the shell (they are often .cmd shims).
const shell = process.platform === "win32";
const quote = (arg) => (/\s/.test(arg) ? `"${arg}"` : arg);
// On Windows the command line goes through cmd.exe, where quoting does not stop & | < > ^ % ! or a quote
// from being acted on. A source is a path, owner/repo or a URL: none of those needs such a character.
const SAFE_SOURCE = /^[A-Za-z0-9_.:\/\\@~+ -]+$/;

function run(command, args, capture) {
  const line = shell ? [command, ...args].map(quote).join(" ") : command;
  const result = spawnSync(line, shell ? [] : args, { shell, encoding: "utf8", stdio: capture ? "pipe" : "inherit" });
  return { ok: !result.error && result.status === 0, out: `${result.stdout || ""}${result.stderr || ""}` };
}

function parse(argv) {
  const options = { dryRun: false, source: SOURCE };
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === "--dry-run") options.dryRun = true;
    else if (argv[i] === "--source" && argv[i + 1]) {
      options.source = argv[(i += 1)];
      if (!SAFE_SOURCE.test(options.source) || options.source.startsWith("-")) options.badSource = true;
    }
    else if (argv[i] === "-h" || argv[i] === "--help") options.help = true;
    else options.unknown = argv[i];
  }
  return options;
}

function python() {
  for (const name of ["python3", "python"]) {
    const found = run(name, ["-c", "import sys; print(sys.version_info >= (3, 9))"], true);
    if (found.ok) return found.out.includes("True");
  }
  return false;
}

// The plan is decided from what Claude Code reports, so a second run updates instead of failing.
function plan(source, marketplaces, plugins) {
  const steps = [];
  const known = new RegExp(`^\\s*\\S?\\s*${MARKETPLACE}\\s*$`, "m").test(marketplaces);
  steps.push(known ? ["plugin", "marketplace", "update", MARKETPLACE] : ["plugin", "marketplace", "add", source]);
  steps.push(plugins.includes(PLUGIN) ? ["plugin", "update", PLUGIN] : ["plugin", "install", PLUGIN]);
  return steps;
}

function main(argv) {
  const options = parse(argv);
  if (options.help) return console.log(USAGE), 0;
  if (options.unknown) return console.error(`error: unknown argument ${options.unknown}\n${USAGE}`), 1;
  if (options.badSource) {
    console.error("error: --source takes a folder, owner/repo or a URL, made of letters, digits and / \\ : . _ - @ ~ + only.\nNothing was run.");
    return 1;
  }

  if (!run("claude", ["--version"], true).ok) {
    console.error("error: Claude Code is not installed, or `claude` is not on the PATH.\n" +
      "Install it first (https://code.claude.com/docs/en/setup), then run this again.");
    return 1;
  }
  const steps = plan(options.source,
    run("claude", ["plugin", "marketplace", "list"], true).out, run("claude", ["plugin", "list"], true).out);

  for (const step of steps) {
    console.log(`${options.dryRun ? "would run" : "running"}: claude ${step.map(quote).join(" ")}`);
    if (!options.dryRun && !run("claude", step, false).ok) {
      console.error(`error: that command failed; nothing after it was run.\n` +
        `If the repository is private, check that this machine can read it: git ls-remote https://github.com/${SOURCE}`);
      return 1;
    }
  }
  if (options.dryRun) return console.log("dry run: nothing was changed"), 0;

  if (!python()) console.log("\nwarning: Python 3.9 or later was not found. The plugin's commands need it: install Python, then carry on.");
  console.log("\nadria-bt skills is installed. Next:\n" +
    "  1. Open Claude Code in the folder that holds your product's repositories (restart it if it is open).\n" +
    "  2. Type /adria-bt:setup\n" +
    "Lost at any point? Type /adria-bt:ask-aimrane");
  return 0;
}

if (require.main === module) process.exit(main(process.argv.slice(2)));
module.exports = { plan, parse };
