// Run with: npm test (in editors/vscode)

const assert = require("node:assert");
const path = require("node:path");
const { test } = require("node:test");
const { findCli, toColumns } = require("../lib");

const project = path.resolve(__dirname, "../../..");
const cli = path.join(project, "src", "cli.py");
const elsewhere = path.join(path.parse(project).root, "nowhere");

test("the compiler is found from the folders, the setting and PATH", () => {
  assert.equal(findCli("", [elsewhere, path.join(project, "examples")], ""), cli);
  assert.equal(findCli(project, [elsewhere], ""), cli);
  assert.equal(findCli("", [], path.join(project, "bin")), cli);
  assert.equal(findCli("", [elsewhere], ""), null);
  assert.equal(findCli(elsewhere, [project], ""), null);
});

test("columns after an emoji are converted", () => {
  assert.deepEqual(toColumns({ column: 7, end_column: 12 }, "print(count)"), { start: 6, end: 11 });
  assert.deepEqual(toColumns({ column: 12, end_column: 13 }, 'print("😀", x)'), { start: 12, end: 13 });
  assert.deepEqual(toColumns({ column: 9, end_column: 10 }, "if ready"), { start: 8, end: 8 });
});
