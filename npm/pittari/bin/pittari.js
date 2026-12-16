#!/usr/bin/env node
"use strict";

// The CLI is a program built for one kind of computer. npm installs the build that matches this one
// as an optional package, and this file runs it. Nothing is downloaded when the command runs.

const { spawnSync } = require("node:child_process");

/** The builds that exist. Each is its own package, @pittari/cli-<name>. */
const BUILDS = ["darwin-arm64", "darwin-x64", "linux-arm64", "linux-x64", "win32-x64"];

/** Linux builds need glibc. Alpine and other musl systems have none. */
function musl(report = process.report) {
  if (process.platform !== "linux") return false;
  try {
    return !report.getReport().header.glibcVersionRuntime;
  } catch {
    return false;
  }
}

/** Where this computer's build is, or what to tell the person when there is none. */
function find({ platform = process.platform, arch = process.arch, isMusl = musl(), resolve = require.resolve } = {}) {
  const name = `${platform}-${arch}`;
  if (!BUILDS.includes(name) || isMusl) {
    return { error: `Pittari has no build for this computer yet (${name}${isMusl ? ", musl" : ""}).` };
  }
  const pkg = `@pittari/cli-${name}`;
  try {
    return { path: resolve(`${pkg}/bin/pittari${platform === "win32" ? ".exe" : ""}`) };
  } catch {
    return {
      error: `Pittari's build for this computer (${pkg}) isn't installed.\nInstall again without --omit=optional or --no-optional:\n\n  npm install -g pittari`,
    };
  }
}

function main() {
  const found = find();
  if (found.error) {
    console.error(found.error);
    return 1;
  }
  const done = spawnSync(found.path, process.argv.slice(2), { stdio: "inherit", windowsHide: true });
  if (done.error) {
    console.error(`Pittari couldn't start: ${done.error.message}`);
    return 1;
  }
  if (done.signal) {
    // End the way the CLI did, so a shell sees Ctrl-C as Ctrl-C.
    process.kill(process.pid, done.signal);
    return 1;
  }
  return done.status ?? 1;
}

if (require.main === module) process.exitCode = main();

module.exports = { BUILDS, find };
