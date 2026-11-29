// Prints the facts the browser reader (web/live/parse.js) finds, as JSON.
// Input: a JSON list of YAML texts, in the file named on the command line or on stdin.
// tests/test_live_parity.py compares the output with pinhole/parse.py.
import { readFileSync } from "node:fs";
import { parseAction, parseWorkflow } from "../web/live/parse.js";

const texts = JSON.parse(readFileSync(process.argv[2] || 0, "utf8"));
process.stdout.write(JSON.stringify(texts.map((t) => ({ wf: parseWorkflow(t), act: parseAction(t) }))));
