# C-- for VS Code

- Colors for `.cmm` files.
- Errors are underlined while you type, before you save.
- **Run C-- File**: the play button at the top right of a `.cmm` file. It saves the file, then builds and runs it
  in a terminal.

It needs Python 3.13 or newer, and the C-- project on this computer. Run also needs a C++ compiler.

## Settings

| Setting | Use |
| :--- | :--- |
| `cmm.projectPath` | The C-- project folder. Only needed when your `.cmm` files are outside it and its `bin` folder is not on PATH. |
| `cmm.pythonPath` | The Python program, if `python` (Windows) or `python3` (elsewhere) is not the right one. |

If errors do not appear, look at **Output > C--**.

## Working on the extension

- `npm test` runs the tests that do not need VS Code. `test/vscode.test.js` explains how to run the others.
- Package: `npx @vscode/vsce package --skip-license --allow-missing-repository`
- Install: `code --install-extension cmm-language-0.1.0.vsix`
