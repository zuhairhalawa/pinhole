// Prints the load rows the browser builds (web/live/rows.js) for {repo, actions, read_at} on stdin.
import { readFileSync } from "node:fs";
import { rowsFor } from "../web/live/rows.js";

const { repo, actions, read_at } = JSON.parse(readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(rowsFor(repo, actions, read_at)));
