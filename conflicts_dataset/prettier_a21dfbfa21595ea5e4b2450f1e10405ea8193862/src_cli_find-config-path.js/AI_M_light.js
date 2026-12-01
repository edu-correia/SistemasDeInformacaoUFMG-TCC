import path from "node:path";
import prettier from "../index.js";
const { printToScreen } = require("./utils.js");

async function logResolvedConfigPathOrDie(context) {
  const file = context.argv.findConfigPath;
  const configFile = await prettier.resolveConfigFile(file);
  if (configFile) {
    printToScreen(path.relative(process.cwd(), configFile));
  } else {
    throw new Error(`Can not find configure file for "${file}"`);
  }
}

export default logResolvedConfigPathOrDie;