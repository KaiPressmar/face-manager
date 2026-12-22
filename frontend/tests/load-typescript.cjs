// Run small, pure TypeScript modules with the project's installed compiler.
const fs = require("node:fs");
const path = require("node:path");
const Module = require("node:module");
const ts = require("../node_modules/typescript");

function compile(loaded, filename, transform = (source) => source) {
  const compiled = ts.transpileModule(transform(fs.readFileSync(filename, "utf8")), {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      jsx: ts.JsxEmit.ReactJSX,
      esModuleInterop: true,
    },
    fileName: filename,
  });
  loaded._compile(compiled.outputText, filename);
}

module.exports = function loadTypeScript(relativePath, transform) {
  const filename = path.resolve(__dirname, "..", relativePath);
  const loaded = new Module(filename, module);
  loaded.filename = filename;
  loaded.paths = Module._nodeModulePaths(path.dirname(filename));
  const extensions = [".ts", ".tsx"];
  const original = extensions.map((extension) => Module._extensions[extension]);
  try {
    for (const extension of extensions) Module._extensions[extension] = compile;
    compile(loaded, filename, transform);
  } finally {
    extensions.forEach((extension, index) => {
      if (original[index]) Module._extensions[extension] = original[index];
      else delete Module._extensions[extension];
    });
  }
  return loaded.exports;
};
