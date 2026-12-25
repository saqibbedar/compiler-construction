// C-- for VS Code: errors while typing, and a Run button. Colors come from syntaxes/cmm.tmLanguage.json.

const { spawn } = require("child_process");
const path = require("path");
const vscode = require("vscode");
const { findCli, toColumns } = require("./lib");

const TYPING_PAUSE = 300; // milliseconds without typing before the code is checked
const CHECK_LIMIT = 15000; // milliseconds after which a check is given up

let problems; // the red underlines
let log;
let warned = false;
const waiting = new Map(); // document address -> timer until its next check
const running = new Map(); // document address -> the check in progress

function activate(context) {
  problems = vscode.languages.createDiagnosticCollection("cmm");
  log = vscode.window.createOutputChannel("C--");
  context.subscriptions.push(
    { dispose: () => vscode.workspace.textDocuments.forEach(forget) }, // first, while 'problems' still exists
    problems,
    log,
    vscode.commands.registerCommand("cmm.run", runFile),
    vscode.workspace.onDidOpenTextDocument((document) => scheduleCheck(document, 0)),
    vscode.workspace.onDidChangeTextDocument((event) => scheduleCheck(event.document, TYPING_PAUSE)),
    vscode.workspace.onDidCloseTextDocument(forget),
    vscode.workspace.onDidGrantWorkspaceTrust(checkAll),
    vscode.workspace.onDidChangeConfiguration((event) => {
      if (event.affectsConfiguration("cmm")) {
        warned = false;
        checkAll();
      }
    }),
  );
  checkAll();
}

function checkAll() {
  vscode.workspace.textDocuments.forEach((document) => scheduleCheck(document, 0));
}

/** The program and first argument that start the C-- compiler, or null after telling the user. */
function compiler(document) {
  const settings = vscode.workspace.getConfiguration("cmm");
  // a new file that was never saved has no folder of its own
  const folders = document.uri.scheme === "file" ? [path.dirname(document.uri.fsPath)] : [];
  folders.push(...(vscode.workspace.workspaceFolders ?? []).map((folder) => folder.uri.fsPath));
  const cli = findCli(settings.get("projectPath"), folders);
  if (cli) return { python: settings.get("pythonPath") || (process.platform === "win32" ? "python" : "python3"), cli };
  warnOnce("The C-- compiler was not found. Set 'cmm.projectPath' to the C-- project folder.");
  return null;
}

async function warnOnce(message) {
  log.appendLine(message);
  if (warned) return;
  warned = true;
  if (await vscode.window.showWarningMessage(message, "Open Settings")) {
    vscode.commands.executeCommand("workbench.action.openSettings", "cmm.");
  }
}

// ------------------------------------------------------------------- errors

function canCheck(document) {
  return document.languageId === "cmm" && ["file", "untitled"].includes(document.uri.scheme) && vscode.workspace.isTrusted;
}

function scheduleCheck(document, delay) {
  if (!canCheck(document)) return;
  const key = document.uri.toString();
  clearTimeout(waiting.get(key));
  waiting.set(key, setTimeout(() => {
    waiting.delete(key);
    check(document);
  }, delay));
}

function forget(document) {
  const key = document.uri.toString();
  clearTimeout(waiting.get(key));
  waiting.delete(key);
  running.get(key)?.kill();
  running.delete(key);
  problems.delete(document.uri);
}

function check(document) {
  const found = compiler(document);
  if (!found) return;
  const key = document.uri.toString();
  const version = document.version;
  running.get(key)?.kill(); // its answer would be about older text

  // the text goes through stdin, so changes that are not saved are checked too
  const child = spawn(found.python, [found.cli, "check", "--json", "--stdin", path.basename(document.uri.fsPath)], {
    timeout: CHECK_LIMIT,
    windowsHide: true,
  });
  running.set(key, child);
  const output = [];
  const errors = [];
  child.stdout.on("data", (data) => output.push(data));
  child.stderr.on("data", (data) => errors.push(data));
  child.stdin.on("error", () => {}); // the program ended early; 'close' or 'error' reports it
  child.on("error", (error) => warnOnce(`Cannot start '${found.python}' to check C-- code: ${error.message}`));
  child.on("close", () => {
    if (running.get(key) !== child) return; // replaced by a newer check, or the file was closed
    running.delete(key);
    if (document.isClosed || document.version !== version) return;
    let result;
    try {
      result = JSON.parse(Buffer.concat(output).toString("utf8"));
    } catch {
      log.appendLine(`Checking ${document.fileName} failed:\n${Buffer.concat(errors).toString("utf8")}`);
      return;
    }
    problems.set(document.uri, result.diagnostics.map((problem) => toDiagnostic(document, problem)));
  });
  child.stdin.end(document.getText(), "utf8");
}

function toDiagnostic(document, problem) {
  const line = Math.min(problem.line, document.lineCount) - 1;
  const { start, end } = toColumns(problem, document.lineAt(line).text);
  const diagnostic = new vscode.Diagnostic(
    new vscode.Range(line, start, line, end), problem.message, vscode.DiagnosticSeverity.Error,
  );
  diagnostic.source = `C-- ${problem.stage}`;
  return diagnostic;
}

// ---------------------------------------------------------------------- run

async function runFile() {
  const document = vscode.window.activeTextEditor?.document;
  if (!document || document.languageId !== "cmm") {
    vscode.window.showInformationMessage("Open a .cmm file to run it.");
    return;
  }
  if (!vscode.workspace.isTrusted) {
    vscode.window.showWarningMessage("Trust this folder to run C-- programs from it.");
    return;
  }
  if (document.uri.scheme !== "file") {
    vscode.window.showInformationMessage("Save the file first, then run it.");
    return;
  }
  if (document.isDirty && !(await document.save())) return;
  warned = false; // the user asked for something, so say why if it cannot work
  const found = compiler(document);
  if (!found) return;

  const file = document.uri.fsPath;
  const name = `Run ${path.basename(file)}`;
  vscode.window.terminals.filter((terminal) => terminal.name === name).forEach((terminal) => terminal.dispose());
  // The terminal starts the compiler itself, without a shell, so spaces and quotes in the path need no care.
  // (A VS Code task would do the same, but the first one does nothing in a window without a folder.)
  vscode.window.createTerminal({
    name, shellPath: found.python, shellArgs: [found.cli, "run", "--pause", file], cwd: path.dirname(file),
    iconPath: new vscode.ThemeIcon("play"),
  }).show();
}

module.exports = { activate };
