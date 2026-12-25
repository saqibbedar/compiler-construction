// Tests the extension inside a real VS Code window with a temporary profile. From editors/vscode:
//   code --wait --user-data-dir <temp folder> --disable-extensions --disable-workspace-trust
//        --extensionDevelopmentPath=<this folder's parent> --extensionTestsPath=<this file>
// The result is written to the file named by CMM_TEST_RESULT.

const assert = require("node:assert");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const vscode = require("vscode");

const project = path.resolve(__dirname, "../../..");

async function until(what, ready) {
  for (let i = 0; i < 150; i++) {
    const result = ready();
    if (result) return result;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error(`timed out waiting for ${what}`);
}

const problems = (document) => vscode.languages.getDiagnostics(document.uri);
const summary = (document) => problems(document).map((p) => [p.range.start.line, p.range.start.character, p.range.end.character, p.message]);

const tests = {
  async "errors appear, follow typing without saving, and clear"() {
    const document = await vscode.workspace.openTextDocument(path.join(project, "tests/errors/types.cmm"));
    assert.equal(document.languageId, "cmm");
    const editor = await vscode.window.showTextDocument(document);
    await until("the first errors", () => problems(document).length === 4);
    assert.deepEqual(summary(document)[2], [7, 6, 11, "'count' is not defined"]);
    assert.equal(problems(document)[0].source, "C-- semantic");

    const all = new vscode.Range(0, 0, document.lineCount, 0);
    await editor.edit((edit) => edit.replace(all, 'print("😀", nope)\n'));
    await until("the new error", () => problems(document).length === 1);
    assert.deepEqual(summary(document), [[0, 12, 16, "'nope' is not defined"]]);

    await editor.edit((edit) => edit.replace(new vscode.Range(0, 0, document.lineCount, 0), "print(1)\n"));
    await until("no errors", () => problems(document).length === 0);
    await vscode.commands.executeCommand("workbench.action.revertAndCloseActiveEditor");
  },

  async "quick typing ends with the errors of the last text"() {
    const document = await vscode.workspace.openTextDocument({ language: "cmm", content: "" });
    const editor = await vscode.window.showTextDocument(document);
    for (const text of ["x", " = ", "1\n", "print(", "y", "y)", "\n"]) {
      await editor.edit((edit) => edit.insert(document.lineAt(document.lineCount - 1).range.end, text));
      await new Promise((resolve) => setTimeout(resolve, 200));
    }
    await until("the error", () => summary(document).some((p) => p[3] === "'yy' is not defined"));
    assert.equal(problems(document).length, 1);
    await vscode.commands.executeCommand("workbench.action.revertAndCloseActiveEditor");
  },

  async "Run saves the file, builds it and lets you type input"() {
    const folder = fs.mkdtempSync(path.join(os.tmpdir(), "cmm it's a test "));
    const file = path.join(folder, "my app.cmm");
    fs.writeFileSync(file, "\n");
    const document = await vscode.workspace.openTextDocument(file);
    const editor = await vscode.window.showTextDocument(document);
    // only ends after reading exactly this text, so non-English input is tested too
    await editor.edit((edit) => edit.insert(new vscode.Position(0, 0), 'while input("? ") != "سلام é":\n    print("again")\n'));
    await vscode.commands.executeCommand("cmm.run");
    assert.equal(document.isDirty, false);
    const cache = path.join(folder, "__cmmcache__");
    await until("the program", () => fs.existsSync(cache) && fs.readdirSync(cache).some((name) => /\.(exe|out)$/.test(name)));
    const terminal = vscode.window.terminals.find((t) => t.name === "Run my app.cmm");
    const pause = () => new Promise((resolve) => setTimeout(resolve, 1500));
    await pause();
    terminal.sendText("wrong");
    await pause();
    terminal.sendText("سلام é");
    await pause();
    assert.equal(terminal.exitStatus, undefined, "the terminal closed before the result could be read");
    terminal.sendText(""); // Enter at 'Press Enter to close'
    await until("the terminal to close", () => terminal.exitStatus);
    assert.equal(terminal.exitStatus.code, 0);
    await vscode.commands.executeCommand("workbench.action.closeAllEditors");
    fs.rmSync(folder, { recursive: true, force: true });
  },

  async "Enter after a colon indents"() {
    const document = await vscode.workspace.openTextDocument({ language: "cmm", content: "if true:" });
    const editor = await vscode.window.showTextDocument(document);
    editor.selection = new vscode.Selection(0, 8, 0, 8);
    await vscode.commands.executeCommand("type", { text: "\n" });
    await vscode.commands.executeCommand("type", { text: "x" });
    assert.match(document.getText(), /^if true:\r?\n    x$/);
    await vscode.commands.executeCommand("workbench.action.revertAndCloseActiveEditor");
  },
};

exports.run = async () => {
  const report = (line) => {
    console.log(line);
    if (process.env.CMM_TEST_RESULT) fs.appendFileSync(process.env.CMM_TEST_RESULT, line + "\n");
  };
  report("started");
  // files outside the C-- project need the setting
  await vscode.workspace.getConfiguration("cmm").update("projectPath", project, vscode.ConfigurationTarget.Global);
  let failed = 0;
  for (const [name, test] of Object.entries(tests)) {
    try {
      await test();
      report(`ok      ${name}`);
    } catch (error) {
      failed++;
      report(`FAILED  ${name}\n${error.stack}`);
    }
  }
  if (failed) throw new Error(`${failed} test(s) failed`);
};
