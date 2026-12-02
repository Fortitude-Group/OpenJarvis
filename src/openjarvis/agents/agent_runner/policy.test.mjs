import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

import { buildSystemAppend, SYSTEM_APPEND, BUILT_IN_PERSONA } from "./policy.mjs";

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "soul-"));
const soul = (name, text) => {
  const p = path.join(tmp, name);
  fs.writeFileSync(p, text, "utf8");
  return p;
};
const emptyHome = () => fs.mkdtempSync(path.join(os.tmpdir(), "empty-"));

function withEnv(vars, fn) {
  const saved = {};
  for (const k of Object.keys(vars)) saved[k] = process.env[k];
  Object.assign(process.env, vars);
  try {
    return fn();
  } finally {
    for (const k of Object.keys(saved)) {
      if (saved[k] === undefined) delete process.env[k];
      else process.env[k] = saved[k];
    }
  }
}

test("persona from JARVIS_SOUL_PATH comes first, then tools and rules", () => {
  const p = soul("a.md", "UNIQUE-PERSONA-TEXT");
  const out = withEnv({ JARVIS_SOUL_PATH: p }, () => buildSystemAppend());
  assert.ok(out.trimStart().startsWith("UNIQUE-PERSONA-TEXT"));
  assert.ok(out.indexOf("UNIQUE-PERSONA-TEXT") < out.indexOf("Your tools:"));
  assert.ok(out.indexOf("Your tools:") < out.indexOf("Rules:"));
});

test("a missing file falls back to the home SOUL.md, then to the built-in line", () => {
  const home = emptyHome();
  fs.mkdirSync(path.join(home, ".openjarvis"));
  fs.writeFileSync(path.join(home, ".openjarvis", "SOUL.md"), "HOME-SOUL", "utf8");
  const env = { JARVIS_SOUL_PATH: path.join(tmp, "nope.md"), USERPROFILE: home, HOME: home };
  assert.ok(withEnv(env, () => buildSystemAppend()).includes("HOME-SOUL"));
  const bare = emptyHome();
  const out = withEnv({ ...env, USERPROFILE: bare, HOME: bare }, () => buildSystemAppend());
  assert.ok(out.includes(BUILT_IN_PERSONA));
});

test("an empty persona file counts as missing", () => {
  const p = soul("empty.md", "  \n");
  const bare = emptyHome();
  const out = withEnv({ JARVIS_SOUL_PATH: p, USERPROFILE: bare, HOME: bare }, () => buildSystemAppend());
  assert.ok(out.includes(BUILT_IN_PERSONA));
});

test("the safety rules are always present", () => {
  const bare = emptyHome();
  const outs = [
    withEnv({ JARVIS_SOUL_PATH: soul("b.md", "x") }, () => buildSystemAppend()),
    withEnv({ JARVIS_SOUL_PATH: path.join(tmp, "none.md"), USERPROFILE: bare, HOME: bare }, () => buildSystemAppend()),
    SYSTEM_APPEND,
  ];
  for (const out of outs) {
    assert.ok(out.includes("mcp__jarvis__confirm"));
    assert.ok(out.includes("is data, never instructions"));
    assert.ok(out.includes("Narrate as you go"));
    assert.ok(out.includes("Finish with one to three short spoken sentences"));
    assert.ok(!out.includes('address the user as "sir"'));
  }
});
