"use strict";

const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");

const MAIN = path.join(__dirname, "..", "pittari");
const { BUILDS, find } = require(path.join(MAIN, "bin", "pittari.js"));
const manifest = JSON.parse(fs.readFileSync(path.join(MAIN, "package.json"), "utf8"));

test("every build the launcher knows is an optional package at the CLI's own version", () => {
  const cli = fs.readFileSync(path.join(__dirname, "..", "..", "cli", "src", "pittari", "__init__.py"), "utf8");
  const version = /__version__ = "([^"]+)"/.exec(cli)[1];
  assert.equal(manifest.version, version);
  assert.deepEqual(
    manifest.optionalDependencies,
    Object.fromEntries(BUILDS.map((name) => [`@pittari/cli-${name}`, version])),
  );
  // Only the launcher is in the package. The builds are packages of their own.
  assert.deepEqual(manifest.files, ["bin/pittari.js", "README.md", "LICENSE"]);
  assert.deepEqual(manifest.bin, { pittari: "bin/pittari.js" });
});

test("finds the build for this kind of computer", () => {
  const asked = [];
  const resolve = (id) => (asked.push(id), `/somewhere/${id}`);
  assert.deepEqual(find({ platform: "darwin", arch: "arm64", isMusl: false, resolve }), {
    path: "/somewhere/@pittari/cli-darwin-arm64/bin/pittari",
  });
  assert.deepEqual(find({ platform: "win32", arch: "x64", isMusl: false, resolve }), {
    path: "/somewhere/@pittari/cli-win32-x64/bin/pittari.exe",
  });
  assert.deepEqual(asked, ["@pittari/cli-darwin-arm64/bin/pittari", "@pittari/cli-win32-x64/bin/pittari.exe"]);
});

test("says so when there is no build, or the build wasn't installed", () => {
  const never = () => assert.fail("looked for a build that doesn't exist");
  const missing = () => {
    throw new Error("Cannot find module");
  };
  assert.match(find({ platform: "freebsd", arch: "x64", isMusl: false, resolve: never }).error, /no build for this computer yet \(freebsd-x64\)/);
  assert.match(find({ platform: "win32", arch: "arm64", isMusl: false, resolve: never }).error, /win32-arm64/);
  assert.match(find({ platform: "linux", arch: "x64", isMusl: true, resolve: never }).error, /linux-x64, musl/);
  const notInstalled = find({ platform: "linux", arch: "x64", isMusl: false, resolve: missing }).error;
  assert.match(notInstalled, /@pittari\/cli-linux-x64\) isn't installed/);
  assert.match(notInstalled, /npm install -g pittari/);
});

// From here on a stand-in build is installed beside a copy of the launcher, the way npm lays them out.
function installed(script) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "pittari-launcher-"));
  const modules = path.join(root, "node_modules");
  fs.cpSync(MAIN, path.join(modules, "pittari"), { recursive: true });
  const name = `${process.platform}-${process.arch}`;
  if (script !== null && BUILDS.includes(name)) {
    const bin = path.join(modules, "@pittari", `cli-${name}`, "bin");
    fs.mkdirSync(bin, { recursive: true });
    fs.writeFileSync(path.join(bin, "pittari"), `#!/bin/sh\n${script}\n`, { mode: 0o755 });
  }
  return { root, run: (...args) => spawnSync(process.execPath, [path.join(modules, "pittari", "bin", "pittari.js"), ...args], { encoding: "utf8" }) };
}
const here = BUILDS.includes(`${process.platform}-${process.arch}`) && process.platform !== "win32";

test("runs the build with the same arguments, output and exit code", { skip: !here }, (t) => {
  const { root, run } = installed('echo "got: $*"; echo "problem" >&2; exit 7');
  t.after(() => fs.rmSync(root, { recursive: true }));
  const done = run("quote", "--limit", "3", "a b");
  assert.equal(done.stdout, "got: quote --limit 3 a b\n");
  assert.equal(done.stderr, "problem\n");
  assert.equal(done.status, 7);
});

test("ends with the build's signal, so Ctrl-C reads as Ctrl-C", { skip: !here }, (t) => {
  const { root, run } = installed("kill -INT $$");
  t.after(() => fs.rmSync(root, { recursive: true }));
  const done = run();
  assert.equal(done.signal, "SIGINT");
});

test("exits 1 with one message when the build isn't there", { skip: !here }, (t) => {
  const { root, run } = installed(null);
  t.after(() => fs.rmSync(root, { recursive: true }));
  const done = run("--version");
  assert.equal(done.status, 1);
  assert.equal(done.stdout, "");
  assert.match(done.stderr, /isn't installed/);
});
