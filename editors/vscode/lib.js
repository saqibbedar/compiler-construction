// The parts of the extension that do not need VS Code, so they can be tested with plain Node

const fs = require("fs");
const path = require("path");

const CLI = path.join("src", "cli.py");
const MARKER = path.join("src", "lexer", "lexer.py"); // tells the C-- project from others with a src/cli.py

function isProject(folder) {
  return fs.existsSync(path.join(folder, CLI)) && fs.existsSync(path.join(folder, MARKER));
}

/** The path of the C-- compiler's cli.py, or null. Looks in the given folders and the ones around them. */
function findCli(setting, folders, searchPath = process.env.PATH || "") {
  if (setting) return isProject(setting) ? path.join(setting, CLI) : null;

  for (const start of folders) {
    for (let folder = start; ; folder = path.dirname(folder)) {
      if (isProject(folder)) return path.join(folder, CLI);
      if (folder === path.dirname(folder)) break;
    }
  }
  // the 'cmm' launcher is in the bin folder of the project
  for (const folder of searchPath.split(path.delimiter)) {
    const project = path.dirname(folder);
    if (path.isAbsolute(folder) && path.basename(folder) === "bin" && isProject(project)) return path.join(project, CLI);
  }
  return null;
}

/** C-- counts characters; VS Code counts UTF-16 units, where an emoji takes two. Both results start at 0. */
function toColumns(diagnostic, lineText) {
  const characters = Array.from(lineText);
  const units = (column) => characters.slice(0, column - 1).join("").length;
  return { start: units(diagnostic.column), end: units(diagnostic.end_column) };
}

module.exports = { findCli, toColumns };
